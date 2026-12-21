"""
LLM-as-judge for Part-5 of the mentor feedback: automate the manual "chunk right /
answer wrong" classification.

For every generated answer (parte3/out/generation_detail.json) it asks a judge model
whether the candidate answer actually answers the question, using the validated gold
answer as the reference, and returns one of:
    correct | partially_correct | incorrect | over_refusal
plus a one-line rationale. Verdicts are cached on disk, so re-runs are free.

It then cross-tabs the verdicts with retrieval_hit@5 and with the strict scorer, so we
can see how much of the strict "49% wrong given the right chunk" was a scorer artefact.

Only public 10-K-derived text (question, gold answer, generated answer) is sent to the
judge. No secrets. Usage:
    python llm_judge.py            # judge all 61, writing out/judge_eval.json
    python llm_judge.py 1          # smoke test: judge only the first question
"""
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
GEN_DETAIL = HERE / "generation_detail.json"
EVAL_DIR = REPO / "tests" / "eval"
# Written under out/ so a new run does not overwrite the committed results.
CACHE_DIR = HERE / "out" / "cache"
OUT_DETAIL = HERE / "out" / "judge_detail.json"
OUT_EVAL = HERE / "out" / "judge_eval.json"

JUDGE_MODELS = ["gpt-6-sol", "gpt-6.1-terra"]  # prefer a stronger judge than the answerer
VERDICTS = ["correct", "partially_correct", "incorrect", "over_refusal"]
SCORE = {"correct": 1.0, "partially_correct": 0.5, "incorrect": 0.0, "over_refusal": 0.0}

SYSTEM = (
    "You are a strict but fair grader of answers about a company's 10-K annual report. "
    "You are given the QUESTION, a verified REFERENCE answer (ground truth), and a "
    "CANDIDATE answer produced by a RAG system. Decide how well the CANDIDATE answers "
    "the QUESTION, judged against the REFERENCE.\n\n"
    "Return STRICT JSON: {\"verdict\": <one of "
    "correct|partially_correct|incorrect|over_refusal>, \"rationale\": <<=25 words>}.\n\n"
    "Rules:\n"
    "- correct: the candidate conveys the facts/figures the question asks for, consistent "
    "with the reference. Omitting figures the question did NOT ask for is still correct. "
    "Small rounding or wording differences are fine.\n"
    "- partially_correct: answers part of the question but misses a material part it asked "
    "for, or gets one requested figure wrong while the rest is right.\n"
    "- incorrect: states wrong facts/figures, or answers something other than what was asked.\n"
    "- over_refusal: the candidate declines, says it cannot find / cannot determine / is not "
    "in the context, even though the reference shows the question IS answerable. This is the "
    "key failure mode to catch.\n"
    "Judge only against the reference and the question; do not invent requirements."
)


def gold_by_id():
    out = {}
    for fn in EVAL_DIR.glob("*_20*_questions.json"):
        bank = json.loads(fn.read_text(encoding="utf-8"))
        for q in bank["questions"]:
            out[q["id"]] = q
    return out


def judge_one(client, model, rec, ref):
    ref_text = ref if isinstance(ref, str) else json.dumps(ref)
    user = (
        f"QUESTION:\n{rec['question']}\n\n"
        f"REFERENCE (ground truth):\n{ref_text}\n\n"
        f"CANDIDATE answer to grade:\n{rec['answer']}"
    )
    key = hashlib.sha1(
        (model + "\n" + SYSTEM + "\n" + user).encode("utf-8")
    ).hexdigest()[:16]
    cache = CACHE_DIR / model / f"{rec['id']}_{key}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8")), True

    resp = client.chat.completions.create(
        model=model,
        temperature=0,
        reasoning_effort="none",  # gpt-6 models reject temperature otherwise
        response_format={"type": "json_object"},
        messages=[{"role": "system", "content": SYSTEM},
                  {"role": "user", "content": user}],
    )
    raw = resp.choices[0].message.content
    data = json.loads(raw)
    verdict = data.get("verdict", "").strip().lower()
    if verdict not in VERDICTS:
        verdict = "incorrect"
    result = {"verdict": verdict, "rationale": data.get("rationale", "")[:200]}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result, False


def pick_model(client):
    """Return the first JUDGE_MODELS entry the key can actually call."""
    for m in JUDGE_MODELS:
        try:
            client.chat.completions.create(
                model=m, temperature=0, reasoning_effort="none", max_completion_tokens=16,
                messages=[{"role": "user", "content": "ping"}],
            )
            return m
        except Exception as e:  # model not available for this key
            print(f"  judge model {m} unavailable: {type(e).__name__}: {str(e)[:80]}")
    raise SystemExit("No judge model available.")


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    load_dotenv(REPO / ".env")
    if not os.getenv("OPENAI_API_KEY"):
        raise SystemExit("OPENAI_API_KEY not found in repo .env")
    client = OpenAI()

    model = pick_model(client)
    print(f"judge model: {model}")

    records = json.loads(GEN_DETAIL.read_text(encoding="utf-8"))
    gold = gold_by_id()
    if limit:
        records = records[:limit]

    detail, cached = [], 0
    for rec in records:
        g = gold.get(rec["id"], {})
        ref = g.get("expected_answer", "")
        res, hit_cache = judge_one(client, model, rec, ref)
        cached += hit_cache
        detail.append({
            "id": rec["id"], "ticker": rec["ticker"],
            "numeric_q": rec.get("numeric_q"),
            "retrieval_hit@5": rec.get("retrieval_hit@5"),
            "strict_correct": rec.get("answer_correct"),
            "gen_answer_type": rec.get("answer_type"),
            "judge_verdict": res["verdict"],
            "judge_rationale": res["rationale"],
        })
        print(f"  {rec['id']:16s} hit={rec.get('retrieval_hit@5')} "
              f"strict={str(rec.get('answer_correct')):5s} -> {res['verdict']}")

    OUT_DETAIL.parent.mkdir(parents=True, exist_ok=True)
    OUT_DETAIL.write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\ncached hits: {cached}/{len(records)}  -> {OUT_DETAIL}")

    if limit:
        return

    # ---- aggregates ----
    def dist(rows):
        return dict(Counter(r["judge_verdict"] for r in rows))

    hit = [r for r in detail if r["retrieval_hit@5"] == 1]
    numeric_hit = [r for r in hit if r["numeric_q"]]
    strict_wrong_but_hit = [r for r in hit if not r["strict_correct"]]

    def acc(rows):
        return round(sum(SCORE[r["judge_verdict"]] for r in rows) / len(rows), 3) if rows else None

    agg = {
        "judge_model": model,
        "n_questions": len(detail),
        "verdict_distribution_all": dist(detail),
        "n_retrieval_hit@5": len(hit),
        "verdict_given_hit": dist(hit),
        "answer_accuracy_given_hit_judge": acc(hit),
        "strict_accuracy_given_hit": round(
            sum(1 for r in hit if r["strict_correct"]) / len(hit), 3) if hit else None,
        "numeric_hit": {
            "n": len(numeric_hit),
            "verdict_distribution": dist(numeric_hit),
            "judge_accuracy": acc(numeric_hit),
        },
        "strict_wrong_but_retrieval_hit": {
            "n": len(strict_wrong_but_hit),
            "judge_recovers_as_correct_or_partial": sum(
                1 for r in strict_wrong_but_hit
                if r["judge_verdict"] in ("correct", "partially_correct")),
            "judge_confirms_wrong": sum(
                1 for r in strict_wrong_but_hit
                if r["judge_verdict"] in ("incorrect", "over_refusal")),
            "over_refusals": [r["id"] for r in strict_wrong_but_hit
                              if r["judge_verdict"] == "over_refusal"],
            "incorrect": [r["id"] for r in strict_wrong_but_hit
                          if r["judge_verdict"] == "incorrect"],
        },
        "over_refusals_all": [r["id"] for r in detail if r["judge_verdict"] == "over_refusal"],
    }
    OUT_EVAL.write_text(json.dumps(agg, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(agg, ensure_ascii=False, indent=2))
    print(f"\n-> {OUT_EVAL}")


if __name__ == "__main__":
    main()
