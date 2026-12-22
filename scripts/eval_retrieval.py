"""
Compare chunking strategies and embedding models on the gold questions (ING-4, issue #92).

For each combination it chunks the reports with the ingestion scripts, indexes
them in pgvector and sends every question to the API's HybridRetriever, so the
numbers are for the search that ships. It reports recall@5/@8, precision@5 and
numeric@5 with the definitions of docs/poc-parte3/block_d_mentor.py.

It DROPS rag.chunks in the database you give it. Use a throwaway one:

    docker run -d --rm --name eval-db -p 127.0.0.1:5435:5432 -e POSTGRES_PASSWORD=postgres pgvector/pgvector:0.8.1-pg17
    pip install -r api/requirements.txt -r scripts/requirements-eval.txt
    python scripts/eval_retrieval.py --pdfs data/sample --database-url postgresql://postgres:postgres@127.0.0.1:5435/postgres

A model named "openai:<name>" uses the OpenAI API and needs OPENAI_API_KEY.
"""

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "api")]

import extract_text  # noqa: E402
import preprocess  # noqa: E402

QUESTIONS = ROOT / "tests" / "eval" / "all_questions.json"
QUESTIONS_ES = ROOT / "tests" / "eval" / "questions_es.json"

COMPANIES = {
    "AAPL": "Apple Inc.",
    "CSCO": "Cisco Systems, Inc.",
    "ADBE": "Adobe Inc.",
    "INTC": "Intel Corporation",
    "MSFT": "Microsoft Corporation",
    "NTAP": "NetApp, Inc.",
    "NVDA": "NVIDIA Corporation",
    "PEGA": "Pegasystems Inc.",
    "QCOM": "QUALCOMM Incorporated",
}

MODELS = [
    "BAAI/bge-small-en-v1.5",
    "BAAI/bge-m3",
    "Qwen/Qwen3-Embedding-0.6B",
    "microsoft/harrier-oss-v1-0.6b",
]
# Instruction the model card asks for on queries, when the model does not ship it.
QUERY_PREFIX = {
    "BAAI/bge-small-en-v1.5": "Represent this sentence for searching relevant passages: ",
}

# name -> (kind, argument). "fixed": (words, overlap). "semantic": breakpoint percentile.
CHUNKINGS = {
    "fixed-300": ("fixed", (300, 50)),
    "fixed-500": ("fixed", (500, 50)),  # what scripts/preprocess.py does today
    "fixed-800": ("fixed", (800, 100)),
    "semantic-p80": ("semantic", 80),
    "semantic-p95": ("semantic", 95),
}
SEMANTIC_MIN_WORDS = 50
SEMANTIC_MAX_WORDS = 500

TOP_K = (5, 8)
RRF_K = 20

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'])|\n{2,}")


# ---- Scoring ----------------------------------------------------------------


def numbers(text):
    """Every number written in `text`, without sign or thousands separators."""
    return [float(n.replace(",", "")) for n in _NUMBER.findall(text)]


def has_figure(figure, found):
    """True if the gold figure is among `found`, also written in thousands or billions."""
    target, tolerance = abs(figure["value"]), figure.get("tolerance", 0)
    scales = (1,) if figure.get("unit") == "percent" else (1, 1e3, 1e-3)
    return any(abs(n * s - target) <= tolerance + 1e-6 for n in found for s in scales)


def score(pages_and_texts, evidence, figures, k):
    """(hit, precision, figures found) for the top `k` of one question."""
    top = pages_and_texts[:k]
    touching = sum(page in evidence for page, _ in top)
    found = numbers("\n".join(text for _, text in top))
    return int(touching > 0), touching / k, sum(has_figure(f, found) for f in figures)


# ---- Chunking ---------------------------------------------------------------


def sentences(text):
    return [s.strip() for s in _SENTENCE_END.split(text) if s and s.strip()]


def semantic_pieces(text, embed, percentile, min_words=SEMANTIC_MIN_WORDS, max_words=SEMANTIC_MAX_WORDS):
    """Split `text` where the meaning changes most between neighbouring sentences.

    Each sentence is embedded with its two neighbours. A cut goes where the
    cosine distance to the next group is above the page's `percentile`.
    Pieces under `min_words` are joined to the next one.
    """
    import numpy as np

    parts = sentences(text)
    if len(parts) < 3:
        return preprocess.split_words(text, max_words, 0)
    groups = [" ".join(parts[max(0, i - 1) : i + 2]) for i in range(len(parts))]
    vectors = embed(groups)
    distances = 1 - (vectors[:-1] * vectors[1:]).sum(axis=1)
    threshold = np.percentile(distances, percentile)

    pieces, current = [], []
    for i, part in enumerate(parts):
        current.append(part)
        last = i == len(parts) - 1
        cut = not last and distances[i] > threshold and len(" ".join(current).split()) >= min_words
        if cut or last:
            pieces.extend(preprocess.split_words(" ".join(current), max_words, 0))
            current = []
    return pieces


def chunk(document, chunking, embed):
    """The chunks of one cleaned document. Table pages are the same in every strategy.

    Chunks never cross a page, so each one keeps an exact page to cite.
    """
    kind, argument = CHUNKINGS[chunking]
    if kind == "fixed":
        return preprocess.chunk_document(document, *argument)
    result, seen = [], {}
    for whole in preprocess.chunk_document(document, 10**9, 0):
        texts = [whole["text"]] if whole["is_table"] else semantic_pieces(whole["text"], embed, argument)
        for text in texts:
            n = seen[whole["page"]] = seen.get(whole["page"], 0) + 1
            chunk_id = f"{whole['ticker'].lower()}_{whole['year']}_p{whole['page']}_c{n:02d}"
            result.append({**whole, "chunk_id": chunk_id, "text": text})
    return result


# ---- Models -----------------------------------------------------------------


class LocalModel:
    """A sentence-transformers model on the GPU, or the CPU if there is none."""

    def __init__(self, name):
        import torch
        from sentence_transformers import SentenceTransformer

        gpu = torch.cuda.is_available()
        self.model = SentenceTransformer(
            name, device="cuda" if gpu else "cpu", model_kwargs={"dtype": "float16" if gpu else "float32"}
        )
        self.model.max_seq_length = min(2048, self.model.max_seq_length)  # 6 GB of GPU memory
        self.query_prefix = QUERY_PREFIX.get(name)
        # Some models ship an empty "query" prompt and the instruction under another name.
        self.query_prompt = next(
            (p for p in ("web_search_query", "query") if self.model.prompts.get(p)), None
        )

    def documents(self, texts):
        return self.model.encode(list(texts), batch_size=16, normalize_embeddings=True).astype("float32")

    def queries(self, texts):
        if self.query_prefix:
            return self.documents([self.query_prefix + t for t in texts])
        return self.model.encode(
            list(texts), prompt_name=self.query_prompt, batch_size=16, normalize_embeddings=True
        ).astype("float32")


class OpenAIModel:
    def __init__(self, name):
        import index_documents

        self._embed = index_documents.openai_embedder(name, 1536)

    def documents(self, texts):
        import numpy as np

        vectors = []
        for start in range(0, len(texts), 100):
            vectors.extend(self._embed(list(texts[start : start + 100])))
        return np.array(vectors, dtype="float32")

    queries = documents


class Precomputed:
    """Gives HybridRetriever the question vectors that were computed up front."""

    def __init__(self, vectors):
        self.vectors = vectors

    async def embed(self, question):
        return self.vectors[question]


# ---- Data -------------------------------------------------------------------


def load_documents(pdfs):
    """Extract and clean every report in `pdfs` that has gold questions."""
    documents = []
    for pdf in sorted(Path(pdfs).glob("*.pdf")):
        ticker, _ = extract_text.parse_filename(pdf.name)
        if ticker not in COMPANIES:
            continue
        document = preprocess.clean_document(extract_text.extract_document(pdf, COMPANIES[ticker], tables=True))
        for page in document["pages"]:
            page["text"] = page["text"].replace("\x00", "")  # Postgres rejects NUL
        documents.append(document)
    if not documents:
        sys.exit(f"No report with gold questions in {pdfs}")
    return documents


def load_questions(documents):
    """The grounded questions about the loaded reports, with their scorable figures."""
    by_file = {d["source_file"]: d for d in documents}
    spanish = json.loads(QUESTIONS_ES.read_text(encoding="utf-8"))
    questions = []
    for group in json.loads(QUESTIONS.read_text(encoding="utf-8")):
        document = by_file.get(group["doc"])
        if document is None:
            continue
        everything = numbers("\n".join(p["text"] for p in document["pages"]))
        for q in group["questions"]:
            if q.get("answer_type") != "grounded" or not q.get("evidence_pages"):
                continue
            figures = [
                f
                for f in q.get("key_figures", [])
                if not re.search("derived|calculated", f.get("label", ""), re.I) and has_figure(f, everything)
            ]
            questions.append({
                "id": q["id"], "en": q["question"], "es": spanish[q["id"]],
                "ticker": document["ticker"], "year": int(document["year"]),
                "evidence": set(q["evidence_pages"]), "figures": figures,
            })
    return questions


def pages_match(documents, questions):
    """(questions with a key figure on an evidence page, questions with figures).

    A low count means the PDF is not the one the gold pages were taken from.
    """
    text = {(d["ticker"], p["page"]): p["text"] for d in documents for p in d["pages"]}
    with_figures = [q for q in questions if q["figures"]]
    matching = sum(
        any(
            has_figure(f, numbers("\n".join(text.get((q["ticker"], page), "") for page in q["evidence"])))
            for f in q["figures"]
        )
        for q in with_figures
    )
    return matching, len(with_figures)


# ---- Run --------------------------------------------------------------------


def summarize(rows, questions):
    """Average the per-question (hit@5, precision@5, figures@5, hit@8) rows."""
    figures = sum(len(q["figures"]) for q in questions)
    return {
        "recall@5": round(sum(r[0] for r in rows) / len(rows), 3),
        "recall@8": round(sum(r[3] for r in rows) / len(rows), 3),
        "precision@5": round(sum(r[1] for r in rows) / len(rows), 3),
        "numeric@5": round(sum(r[2] for r in rows) / figures, 3) if figures else None,
    }


def row(pages_and_texts, question):
    hit, precision, found = score(pages_and_texts, question["evidence"], question["figures"], TOP_K[0])
    hit_8 = score(pages_and_texts, question["evidence"], [], TOP_K[1])[0]
    return hit, precision, found, hit_8


async def search(database_url, chunks, vectors, questions, query_vectors):
    """Run every question through the dense-only search and the HybridRetriever."""
    import index_documents
    import numpy as np
    from psycopg_pool import AsyncConnectionPool

    from app.rag import RetrievalFilters
    from app.retriever import HybridRetriever

    with index_documents.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {index_documents.TABLE}")
        conn.commit()
        index_documents.ensure_schema(conn, vectors.shape[1])
        index_documents.upsert_chunks(chunks, list(vectors), conn=conn)

    pool = AsyncConnectionPool(database_url, open=False)
    await pool.open()
    lookup = {q[lang]: query_vectors[lang][i].tolist() for lang in query_vectors for i, q in enumerate(questions)}
    retriever = HybridRetriever(pool, Precomputed(lookup), top_k=max(TOP_K), rrf_k=RRF_K)
    tickers = np.array([c["ticker"] for c in chunks])
    results = {}
    try:
        for lang in query_vectors:
            for scope in ("all-companies", "one-company"):
                dense_rows, hybrid_rows = [], []
                for i, q in enumerate(questions):
                    filtered = scope == "one-company"
                    similarity = vectors @ query_vectors[lang][i]
                    if filtered:
                        similarity = np.where(tickers == q["ticker"], similarity, -np.inf)
                    best = np.argsort(-similarity)[: max(TOP_K)]
                    wanted = (q["ticker"], q["year"])
                    dense_rows.append(_matched([(chunks[j], chunks[j]["text"]) for j in best], wanted, q))
                    filters = RetrievalFilters(*wanted) if filtered else RetrievalFilters()
                    found = await retriever.retrieve(q[lang], filters)
                    hybrid_rows.append(_matched([(c, c.content) for c in found], wanted, q))
                results[f"{lang}/{scope}"] = {
                    "hybrid": summarize(hybrid_rows, questions),
                    "dense": summarize(dense_rows, questions),
                }
    finally:
        await retriever.aclose()
    return results


def _matched(found, wanted, question):
    """Score a result list. A page of another company's report is not evidence."""
    pages = []
    for c, text in found:
        ticker, page = (c["ticker"], c["page"]) if isinstance(c, dict) else (c.ticker, c.page)
        pages.append((page if ticker == wanted[0] else None, text))
    return row(pages, question)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--pdfs", type=Path, required=True)
    parser.add_argument("--database-url", required=True, help="throwaway database: rag.chunks is dropped")
    parser.add_argument("--models", nargs="+", default=MODELS)
    parser.add_argument("--chunkings", nargs="+", default=list(CHUNKINGS), choices=list(CHUNKINGS))
    parser.add_argument("--out", type=Path, default=ROOT / "tests" / "eval" / "results" / "retrieval.json")
    args = parser.parse_args(argv)

    import index_documents

    documents = load_documents(args.pdfs)
    questions = load_questions(documents)
    matching, with_figures = pages_match(documents, questions)
    print(f"{len(documents)} reports, {len(questions)} questions; gold pages check {matching}/{with_figures}", flush=True)

    report = {
        "reports": [d["source_file"] for d in documents],
        "questions": len(questions),
        "gold_pages_check": f"{matching}/{with_figures}",
        "rrf_k": RRF_K,
        "runs": [],
    }
    # psycopg's async mode cannot use Windows' default ProactorEventLoop.
    loop = asyncio.SelectorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    for name in args.models:
        model = OpenAIModel(name.removeprefix("openai:")) if name.startswith("openai:") else LocalModel(name)
        query_vectors = {lang: model.queries([q[lang] for q in questions]) for lang in ("en", "es")}
        for chunking in args.chunkings:
            start = time.perf_counter()
            chunks = [c for d in documents for c in chunk(d, chunking, model.documents)]
            chunking_seconds = time.perf_counter() - start
            for with_header in (False, True):
                start = time.perf_counter()
                texts = [index_documents.embedding_text(c) if with_header else c["text"] for c in chunks]
                vectors = model.documents(texts)
                seconds = chunking_seconds + time.perf_counter() - start
                results = loop.run_until_complete(search(args.database_url, chunks, vectors, questions, query_vectors))
                run = {
                    "model": name, "chunking": chunking, "header": with_header, "chunks": len(chunks),
                    "dimensions": int(vectors.shape[1]), "seconds": round(seconds, 1), "results": results,
                }
                report["runs"].append(run)
                line = " ".join(f"{key}={value['hybrid']['recall@5']}" for key, value in results.items())
                print(f"{name} {chunking} header={with_header} n={len(chunks)} {seconds:.0f}s | {line}", flush=True)
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
        del model
    loop.close()


if __name__ == "__main__":
    main()
