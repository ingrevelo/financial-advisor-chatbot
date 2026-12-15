# -*- coding: utf-8 -*-
"""
Parte 3 -- Extended retrieval + answer evaluation (mentor feedback, 2026-12-14).

The mentor asked five things after the PoC review. Each maps to a concrete measure:

  (1) "Which parameter gives the best recall when combining the two orderings?"
      -> the RRF fusion constant k (dense order + BM25 order) and the routed
         statement-table boost. We SWEEP both and report recall@5 / recall@10.
  (2) "What if I take more chunks (top-10, not only top-5)?"
      -> recall / precision / numeric at k in {1..20}; headline table at @3/@5/@10.
  (3) "At what rank, on average, are the relevant chunks? Set top-k a bit above."
      -> distribution (mean/median/p75/p90/max) of the FIRST evidence-chunk rank
         in the fused order; recall@k saturates at that rank -> recommend top-k.
  (4) "Observe precision, not only recall and numeric."
      -> precision@k = fraction of the k retrieved chunks that touch an evidence
         page (context noise); reported alongside recall and numeric at every k.
  (5) "Even with the correct chunk, the answer can be wrong -- make it part of eval."
      -> we GENERATE the answer with the production prompt (gpt-4o-mini) over the
         retrieved context and score it against the gold figures, then cross-tab
         retrieval_hit x answer_correct. The production prompt FORBIDS calculation,
         so 'derived' figures (MSFT q4/q8/q9, CSCO q4) are reported separately as
         by-design declines, apart from genuine "chunk right / answer wrong" misses.

Method / honesty:
  * Same validated gold as Parte 2 (61 Q, 7 companies). recall = an evidence page
    among the top-k chunks' pages. numeric = retrievable key figures present in the
    retrieved text (scale-aware; 'derived' and not-in-doc figures excluded).
  * Embeddings text-embedding-3-small:1536d (cached to disk). Only public 10-K chunk
    text is sent to OpenAI. Secrets via dotenv; values never printed. English comments.
  * The generation prompt is IMPORTED from the real system (api/app/rag/prompt.py),
    so point (5) measures the behaviour of the actual assistant, not a proxy.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

import numpy as np
from dotenv import load_dotenv

# ----------------------------------------------------------------- paths
POC = Path(r"C:\Proyectos\AnyoneAI\fact-poc-resultados")
PARTE1_SCRIPTS = POC / "parte1" / "scripts"
PARTE2_SCRIPTS = POC / "parte2" / "scripts"
DRAFT = POC / "parte2" / "enrichment_draft"             # *_validated.json live here
REPO = Path(r"C:\Proyectos\AnyoneAI\financial-advisor-chatbot")
REPO_ENV = REPO / ".env"
REPO_API = REPO / "api"
EVAL_DIR = REPO / "tests" / "eval"                       # NTAP author gold
OUT = POC / "parte3" / "out"
CACHE = POC / "parte3" / "cache"
OUT.mkdir(parents=True, exist_ok=True)
CACHE.mkdir(parents=True, exist_ok=True)

# The PoC file layout drifted over time; resolve each input across known locations.
EXTRACT_DIRS = [POC / "parte1" / "out" / "extracted", POC / "parte2" / "out" / "extracted"]
PDF_DIRS = [POC / "parte1" / "data" / "pdfs", POC / "parte2" / "data" / "pdfs"]
OCR_DIRS = [POC / "parte2" / "enrichment_draft", POC / "parte1" / "out" / "extracted",
            POC / "parte2" / "out" / "extracted"]

# fact_lib FIRST from parte2 (it has the scale-aware scorer); the block_* modules
# (only in parte1) will `import fact_lib` and resolve to parte2's superset.
sys.path.insert(0, str(PARTE1_SCRIPTS))
sys.path.insert(0, str(PARTE2_SCRIPTS))
import fact_lib as fl  # noqa: E402
from block_c import clean_document  # noqa: E402
from block_d import _WORD, _l2, structural_chunks  # noqa: E402
from block_d_hybrid import BM25  # noqa: E402
from block_d_boost import statement_type  # noqa: E402
from block_d_route import classify_question, rrf_scores  # noqa: E402

# The REAL production system prompt (framework-free import; app.rag is stdlib-only).
sys.path.insert(0, str(REPO_API))
from app.rag.prompt import SYSTEM_PROMPT  # noqa: E402

# ----------------------------------------------------------------- config
TOP_KS = [3, 5, 10]                      # headline k values (point 2)
RECALL_CURVE_KS = [1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20]
RRF_K_GRID = [10, 20, 40, 60, 80, 100]   # fusion constant sweep (point 1)
BOOST_GRID = [0.0, 0.02, 0.03, 0.05]     # routed statement-table boost (point 1)
BASE_RRF_K = 60                          # the current default
GEN_K = 5                                # context size for generation (point 5)

COMPANIES = [
    {"tkr": "NTAP", "year": 2022, "company": "NetApp, Inc.",
     "gold": EVAL_DIR / "ntap_2022_questions.json", "src": "gold"},
    {"tkr": "AAPL", "year": 2022, "company": "Apple Inc.",
     "gold": DRAFT / "aapl_2022_validated.json", "src": "validated"},
    {"tkr": "MDRX", "year": 2021, "company": "Allscripts Healthcare Solutions, Inc.",
     "gold": DRAFT / "mdrx_2021_validated.json", "src": "validated"},
    {"tkr": "MSFT", "year": 2021, "company": "Microsoft Corporation",
     "gold": DRAFT / "msft_2021_validated.json", "src": "validated"},
    {"tkr": "CSCO", "year": 2020, "company": "Cisco Systems, Inc.",
     "gold": DRAFT / "csco_2020_validated.json", "src": "validated"},
    {"tkr": "FLWS", "year": 2021, "company": "1-800-FLOWERS.COM, Inc.",
     "gold": DRAFT / "flws_2021_validated.json", "src": "validated"},
    {"tkr": "PEGA", "year": 2020, "company": "Pegasystems Inc.",
     "gold": DRAFT / "pega_2020_validated.json", "src": "validated"},
]


def _find(dirs, name):
    for d in dirs:
        p = d / name
        if p.exists():
            return p
    return None


# ----------------------------------------------------------------- OpenAI
def _client():
    from openai import OpenAI
    return OpenAI()


def _embed(client, texts, model, dims):
    vecs = []
    for i in range(0, len(texts), 96):
        r = client.embeddings.create(model=model, input=texts[i:i + 96], dimensions=dims)
        vecs.extend(d.embedding for d in r.data)
    return _l2(vecs)


def embed_cached(client, tkr, kind, texts, model, dims):
    """Embed once and cache to disk, keyed by (ticker, kind, model, dims, count)."""
    tag = f"{tkr}_{kind}_{model.replace('/', '_')}_{dims}_{len(texts)}.npy"
    path = CACHE / tag
    if path.exists():
        return np.load(path)
    vecs = _embed(client, texts, model, dims)
    np.save(path, vecs)
    return vecs


# ----------------------------------------------------------------- build
def build_company_chunks(tkr, year):
    """Structural + table chunks for one 10-K, plus the full-doc number set.

    Returns (chunks, full_nums) or (None, None) when an input file is missing.
    """
    ex = _find(EXTRACT_DIRS, f"{tkr}_{year}.json")
    pdf = _find(PDF_DIRS, f"NASDAQ_{tkr}_{year}.pdf")
    if ex is None or pdf is None:
        return None, None
    data = json.loads(ex.read_text(encoding="utf-8"))
    cleaned, _ = clean_document(data["pages"])
    chunks, _ = structural_chunks(cleaned, str(pdf))
    for c in chunks:
        c["stmt"] = statement_type(c["text"]) if c.get("is_table") else None
    full_nums = fl.extract_numbers("\n".join(p["text"] for p in cleaned))
    if tkr == "FLWS":
        # FLWS pp.50-53 did not textualize natively; inject their OCR text as chunks
        # so q3's statement figures are in the corpus (post-OCR-fix), as in Parte 2.
        ocr = _find(OCR_DIRS, "FLWS_2021_statements_ocr.json")
        if ocr is not None:
            od = json.loads(ocr.read_text(encoding="utf-8"))
            for pg, txt in od["pages"].items():
                chunks.append({"text": txt, "pages": [int(pg)], "is_table": True,
                               "tokens": 0, "stmt": statement_type(txt)})
            full_nums = full_nums + fl.extract_numbers(
                "\n".join(od["pages"].values()))
    return chunks, full_nums


def load_questions(cfg, full_nums):
    """Gold questions with evidence pages and key figures flagged derived/present."""
    gold = json.loads(Path(cfg["gold"]).read_text(encoding="utf-8"))
    rows = []
    for q in gold["questions"]:
        ev = set(q.get("evidence_pages", []))
        if not ev:
            src = q.get("source") or {}
            if src.get("page"):
                ev = {src["page"]}
        if not ev:
            continue  # every scored question needs ground-truth evidence pages
        kfs = []
        for kf in q.get("key_figures", []):
            label = (kf.get("label", "") or "").lower()
            derived = ("derived" in label) or ("calculated" in label)
            present = fl.value_present(kf["value"], kf.get("tolerance", 0), full_nums,
                                       scale_aware=True)
            kfs.append({"label": kf.get("label", ""), "value": kf["value"],
                        "tolerance": kf.get("tolerance", 0),
                        "derived": derived, "present_in_doc": present})
        rows.append({"id": q.get("id") or f"{cfg['tkr'].lower()}_{len(rows) + 1}",
                     "ticker": cfg["tkr"], "question": q["question"],
                     "evidence": ev, "key_figures": kfs})
    return rows


# ----------------------------------------------------------------- fusion / metrics
def fused_order(dense_order, bm_order, chunks, route, k, boost):
    """RRF(k) fuse of the two orders, then add `boost` to route-matched tables."""
    s = rrf_scores(dense_order, bm_order, k=k)
    if boost > 0 and route:
        for idx in s:
            if chunks[idx].get("stmt") == route:
                s[idx] += boost
    return sorted(s, key=lambda i: -s[i])


def grounded_vkf(q):
    """Key figures the retriever/model COULD answer: present in the doc, not derived."""
    return [kf for kf in q["key_figures"] if kf["present_in_doc"] and not kf["derived"]]


def q_metrics(order, chunks, q, k):
    """(hit, precision, numeric_hit, numeric_den) for one question at cut-off k."""
    top = order[:k]
    ret_pages, ctx, touch = set(), [], 0
    for idx in top:
        pgs = set(p for p in chunks[idx]["pages"] if p is not None)
        ret_pages |= pgs
        ctx.append(chunks[idx]["text"])
        if pgs & q["evidence"]:
            touch += 1
    hit = int(bool(ret_pages & q["evidence"]))
    prec = touch / k
    ctx_nums = fl.extract_numbers("\n".join(ctx))
    vkf = grounded_vkf(q)
    nh = sum(fl.value_present(kf["value"], kf["tolerance"], ctx_nums, scale_aware=True)
             for kf in vkf)
    return hit, prec, nh, len(vkf)


def first_evidence_rank(order, chunks, evidence):
    """1-based rank of the earliest chunk whose pages touch an evidence page."""
    for rank, idx in enumerate(order, 1):
        if set(p for p in chunks[idx]["pages"] if p is not None) & evidence:
            return rank
    return None


# ----------------------------------------------------------------- generation (point 5)
_HEADER_RE = re.compile(
    r"^[\s*`#>]*answer[ _]+type[\s*`:]+(grounded|not[ _]+found|out[ _]+of[ _]+scope)[\s*`#>]*$",
    re.IGNORECASE)


def parse_reply(raw):
    """Split the production reply into (answer_type, body) by its header line."""
    text = (raw or "").strip()
    lines = text.splitlines()
    if lines:
        m = _HEADER_RE.match(lines[0].strip())
        if m:
            atype = re.sub(r"[ _]+", "_", m.group(1).lower())
            return atype, "\n".join(lines[1:]).strip()
    return "grounded", text  # no header -> provisional grounded (matches the real parser)


def generate_answer(client, gen_model, cfg, chunks, order, q):
    """Answer with the real prompt over the top-GEN_K context; score vs gold figures."""
    passages = []
    for n, idx in enumerate(order[:GEN_K], 1):
        c = chunks[idx]
        page = next((p for p in c["pages"] if p is not None), "n/a")
        header = (f"[{n}] {cfg['company']} ({cfg['tkr']}) | fiscal year {cfg['year']}"
                  f" | page {page} | NASDAQ_{cfg['tkr']}_{cfg['year']}.pdf")
        passages.append(f"{header}\n{c['text']}")
    user = (f"<context>\n" + "\n\n".join(passages)
            + f"\n</context>\n\n<question>\n{q['question']}\n</question>")
    raw = None
    for attempt in range(4):
        try:
            r = client.chat.completions.create(
                model=gen_model, temperature=0,
                messages=[{"role": "system", "content": SYSTEM_PROMPT},
                          {"role": "user", "content": user}])
            raw = r.choices[0].message.content
            break
        except Exception as e:  # noqa: BLE001 -- transient upstream errors: back off and retry
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))
    atype, body = parse_reply(raw)
    ans_nums = fl.extract_numbers(body)
    gk = grounded_vkf(q)
    derived = [kf for kf in q["key_figures"] if kf["derived"]]
    present = [kf for kf in gk
               if fl.value_present(kf["value"], kf["tolerance"], ans_nums, scale_aware=True)]
    derived_present = [kf for kf in derived
                       if fl.value_present(kf["value"], kf["tolerance"], ans_nums,
                                           scale_aware=True)]
    numeric_q = len(gk) > 0
    return {
        "id": q["id"], "ticker": cfg["tkr"], "question": q["question"],
        "answer_type": atype, "answer": body,
        "numeric_q": numeric_q,
        "n_grounded_kf": len(gk), "n_present_in_answer": len(present),
        "answer_correct": bool(numeric_q and len(present) == len(gk)),
        "n_derived_kf": len(derived), "n_derived_in_answer": len(derived_present),
    }


# ----------------------------------------------------------------- main
def main():
    load_dotenv(REPO_ENV)
    model = (os.getenv("OPENAI_EMBEDDING_MODEL") or "text-embedding-3-small").strip()
    dims = int(os.getenv("OPENAI_EMBEDDING_DIMENSIONS") or 1536)
    gen_model = (os.getenv("OPENAI_CHAT_MODEL") or "gpt-4o-mini").strip()
    if not (os.getenv("OPENAI_API_KEY") or "").strip().startswith("sk-"):
        sys.exit("Need a real OPENAI_API_KEY in the repo .env.")
    client = _client()

    # ---- build + embed per company (cached) --------------------------------
    comp, skipped = {}, []
    for cfg in COMPANIES:
        tkr = cfg["tkr"]
        chunks, full_nums = build_company_chunks(tkr, cfg["year"])
        if chunks is None:
            skipped.append(tkr)
            print(f"[skip] {tkr}: missing extracted/pdf input")
            continue
        qrows = load_questions(cfg, full_nums)
        cvecs = embed_cached(client, tkr, "chunks", [c["text"] for c in chunks], model, dims)
        qvecs = embed_cached(client, tkr, "queries", [q["question"] for q in qrows], model, dims)
        bm = BM25([_WORD.findall(c["text"].lower()) for c in chunks])
        for qi, q in enumerate(qrows):
            q["dense_order"] = list(np.argsort(-(cvecs @ qvecs[qi])))
            q["bm_order"] = list(np.argsort(-bm.scores(_WORD.findall(q["question"].lower()))))
            q["route"] = classify_question(q["question"])
        comp[tkr] = {"cfg": cfg, "chunks": chunks, "qrows": qrows, "n_chunks": len(chunks)}
        print(f"[ok] {tkr}: {len(chunks)} chunks, {len(qrows)} questions")

    all_q = [(tkr, q) for tkr, d in comp.items() for q in d["qrows"]]
    print(f"\nTotal: {len(all_q)} questions over {len(comp)} companies "
          f"(skipped: {skipped or 'none'})\n")

    def order_of(tkr, q, k, boost):
        return fused_order(q["dense_order"], q["bm_order"], comp[tkr]["chunks"],
                           q["route"], k, boost)

    # ---- point 1: RRF-k sweep (boost=0) and boost sweep (k=BASE_RRF_K) ------
    def overall_recall(k_rrf, boost, cut):
        hit = 0
        for tkr, q in all_q:
            order = order_of(tkr, q, k_rrf, boost)
            hit += q_metrics(order, comp[tkr]["chunks"], q, cut)[0]
        return round(hit / len(all_q), 3)

    rrf_sweep = [{"rrf_k": k, "recall@5": overall_recall(k, 0.0, 5),
                  "recall@10": overall_recall(k, 0.0, 10)} for k in RRF_K_GRID]

    def boost_row(boost):
        by_comp = {}
        hit5 = hit10 = 0
        for tkr, d in comp.items():
            ch5 = ch10 = 0
            for q in d["qrows"]:
                o = order_of(tkr, q, BASE_RRF_K, boost)
                ch5 += q_metrics(o, d["chunks"], q, 5)[0]
                ch10 += q_metrics(o, d["chunks"], q, 10)[0]
            by_comp[tkr] = round(ch5 / len(d["qrows"]), 3)
            hit5 += ch5
            hit10 += ch10
        return {"boost": boost, "recall@5": round(hit5 / len(all_q), 3),
                "recall@10": round(hit10 / len(all_q), 3), "by_company_recall@5": by_comp}

    boost_sweep = [boost_row(b) for b in BOOST_GRID]

    # best cell over the full grid (k x boost) for recall@5 and recall@10
    grid = []
    for k in RRF_K_GRID:
        for b in BOOST_GRID:
            grid.append({"rrf_k": k, "boost": b,
                         "recall@5": overall_recall(k, b, 5),
                         "recall@10": overall_recall(k, b, 10)})
    best5 = max(grid, key=lambda g: (g["recall@5"], g["recall@10"]))
    best10 = max(grid, key=lambda g: (g["recall@10"], g["recall@5"]))

    # ---- points 2 & 4: recall / precision / numeric at @k ------------------
    def at_k_table(boost):
        rows = {}
        for cut in TOP_KS:
            rh = pr = nh = nd = 0
            for tkr, q in all_q:
                o = order_of(tkr, q, BASE_RRF_K, boost)
                h, p, n, d = q_metrics(o, comp[tkr]["chunks"], q, cut)
                rh += h
                pr += p
                nh += n
                nd += d
            rows[f"@{cut}"] = {"recall": round(rh / len(all_q), 3),
                               "precision": round(pr / len(all_q), 3),
                               "numeric": round(nh / nd, 3) if nd else None,
                               "numeric_den": nd}
        return rows

    at_k_baseline = at_k_table(0.0)
    at_k_boost = at_k_table(0.03)

    # recall curve (baseline, boost=0) for the saturation picture
    recall_curve = {}
    for cut in RECALL_CURVE_KS:
        hit = sum(q_metrics(order_of(tkr, q, BASE_RRF_K, 0.0), comp[tkr]["chunks"], q, cut)[0]
                  for tkr, q in all_q)
        recall_curve[f"@{cut}"] = round(hit / len(all_q), 3)

    # ---- point 3: first-evidence-rank distribution (baseline) --------------
    ranks, not_found = [], []
    per_rank = []
    for tkr, q in all_q:
        o = order_of(tkr, q, BASE_RRF_K, 0.0)
        r = first_evidence_rank(o, comp[tkr]["chunks"], q["evidence"])
        per_rank.append({"id": q["id"], "rank": r})
        if r is None:
            not_found.append(q["id"])
        else:
            ranks.append(r)
    ranks_sorted = sorted(ranks)

    def pctl(p):
        if not ranks_sorted:
            return None
        i = min(len(ranks_sorted) - 1, int(round((p / 100) * (len(ranks_sorted) - 1))))
        return ranks_sorted[i]

    rank_stats = {
        "n_found": len(ranks), "n_not_found_anywhere": len(not_found),
        "not_found_ids": not_found,
        "mean": round(statistics.mean(ranks), 2) if ranks else None,
        "median": statistics.median(ranks) if ranks else None,
        "p75": pctl(75), "p90": pctl(90), "max": max(ranks) if ranks else None,
        "recommended_top_k": pctl(90),
    }

    # ---- point 5: generation + answer correctness --------------------------
    print("Generating answers (gpt-4o-mini) over baseline top-5 context ...")
    gen = []
    for i, (tkr, q) in enumerate(all_q, 1):
        o = order_of(tkr, q, BASE_RRF_K, 0.0)
        rec = generate_answer(client, gen_model, comp[tkr]["cfg"], comp[tkr]["chunks"], o, q)
        rec["retrieval_hit@5"] = q_metrics(o, comp[tkr]["chunks"], q, 5)[0]
        gen.append(rec)
        if i % 10 == 0:
            print(f"   {i}/{len(all_q)} ...")

    numeric = [g for g in gen if g["numeric_q"]]
    hit_numeric = [g for g in numeric if g["retrieval_hit@5"]]
    chunk_right_answer_wrong = [g for g in hit_numeric if not g["answer_correct"]]
    answer_correct_on_hit = [g for g in hit_numeric if g["answer_correct"]]
    derived_qs = [g for g in gen if g["n_derived_kf"] > 0]
    narrative = [g for g in gen if not g["numeric_q"] and g["n_derived_kf"] == 0]

    gen_summary = {
        "numeric_questions": len(numeric),
        "numeric_with_retrieval_hit@5": len(hit_numeric),
        "answer_correct_given_hit": len(answer_correct_on_hit),
        "chunk_right_answer_wrong": len(chunk_right_answer_wrong),
        "answer_accuracy_given_hit": (round(len(answer_correct_on_hit) / len(hit_numeric), 3)
                                      if hit_numeric else None),
        "derived_questions_total": len(derived_qs),
        "derived_value_appeared_in_answer": sum(1 for g in derived_qs
                                                if g["n_derived_in_answer"] > 0),
        "narrative_questions": len(narrative),
        "answer_type_counts": {t: sum(1 for g in gen if g["answer_type"] == t)
                               for t in ("grounded", "not_found", "out_of_scope")},
        "chunk_right_answer_wrong_cases": [
            {"id": g["id"], "ticker": g["ticker"], "question": g["question"],
             "answer_type": g["answer_type"],
             "grounded_kf": g["n_grounded_kf"], "present_in_answer": g["n_present_in_answer"],
             "answer": g["answer"][:600]}
            for g in chunk_right_answer_wrong],
    }

    out = {
        "eval_set": f"{len(all_q)} questions, {len(comp)} companies (validated gold)",
        "skipped_companies": skipped,
        "embedding_backend": f"openai:{model}:{dims}d",
        "chat_model": gen_model,
        "base_rrf_k": BASE_RRF_K, "gen_context_k": GEN_K,
        "chunks_per_company": {t: d["n_chunks"] for t, d in comp.items()},
        "point1_rrf_k_sweep": rrf_sweep,
        "point1_boost_sweep": boost_sweep,
        "point1_best_cell": {"recall@5": best5, "recall@10": best10},
        "point2_4_at_k_baseline": at_k_baseline,
        "point2_4_at_k_routed_boost_0.03": at_k_boost,
        "point2_recall_curve_baseline": recall_curve,
        "point3_first_evidence_rank": rank_stats,
        "point3_per_question_rank": per_rank,
        "point5_generation_summary": gen_summary,
    }
    (OUT / "mentor_eval.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    (OUT / "generation_detail.json").write_text(json.dumps(gen, indent=2), encoding="utf-8")

    # ---- console summary ---------------------------------------------------
    print("\n==================  MENTOR EVAL SUMMARY  ==================")
    print(f"set: {out['eval_set']}  |  emb {model}:{dims}d  |  gen {gen_model}")
    print("\n(1) RRF-k sweep (boost=0):")
    for r in rrf_sweep:
        print(f"    k={r['rrf_k']:>3}   recall@5={r['recall@5']}   recall@10={r['recall@10']}")
    print("    boost sweep (rrf_k=60):")
    for r in boost_sweep:
        print(f"    boost={r['boost']:<5} recall@5={r['recall@5']} recall@10={r['recall@10']}  {r['by_company_recall@5']}")
    print(f"    best@5: rrf_k={best5['rrf_k']} boost={best5['boost']} -> {best5['recall@5']}")
    print(f"    best@10: rrf_k={best10['rrf_k']} boost={best10['boost']} -> {best10['recall@10']}")
    print("\n(2&4) @k (baseline, rrf_k=60, boost=0):")
    for kk, v in at_k_baseline.items():
        print(f"    {kk}: recall={v['recall']}  precision={v['precision']}  numeric={v['numeric']} (den {v['numeric_den']})")
    print("    recall curve:", recall_curve)
    print("\n(3) first-evidence-rank:", rank_stats)
    print("\n(5) generation:")
    for kk, vv in gen_summary.items():
        if kk != "chunk_right_answer_wrong_cases":
            print(f"    {kk}: {vv}")
    print(f"    'chunk right / answer wrong' cases: {len(chunk_right_answer_wrong)}")
    for g in chunk_right_answer_wrong:
        print(f"      - {g['id']} [{g['answer_type']}] {g['question'][:70]}")
    print("\nWrote", OUT / "mentor_eval.json")
    print("Wrote", OUT / "generation_detail.json")


if __name__ == "__main__":
    main()
