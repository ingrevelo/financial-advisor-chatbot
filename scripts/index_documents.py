"""
Phase 4 (ING-5) — embed the chunks and store them in Postgres + pgvector.

Reads the chunks in `data/chunks/*.jsonl` (contract: scripts/chunk_schema.py and
docs/FACT-Chunk-Schema.md), embeds each one with OpenAI (`text-embedding-3-small`,
1536 dims by default), with a line naming its company and year in front, and stores text + vector + metadata in the `rag.chunks`
table, for the retriever (ING-6) to search by similarity and filter by company/year.

How it works:
  - Every chunk is validated with chunk_schema.validate_chunk before anything is
    embedded: one bad chunk stops the run without spending on OpenAI.
  - Embedding calls go in batches and retry with exponential backoff on rate limits
    (RPM/TPM) and transient errors.
  - The table is written document by document (`source_file`): each document's
    previous rows are deleted and its new chunks inserted in one transaction, so
    re-indexing after a new extraction or chunking leaves no leftover chunks. The
    key of each row is `chunk_id`.
  - The table has a generated `tsvector` column with a GIN index, so the retriever
    can run BM25-style full-text search next to the vector search (hybrid + RRF).
  - After indexing, it writes `data/companies.json` (override with --companies-out):
    the catalog of every company in the table, served by the API at GET /companies.

Usage:

    pip install -r scripts/requirements-index.txt
    python scripts/index_documents.py                       # reads data/chunks/
    python scripts/index_documents.py --chunks otra/carpeta --batch-size 64

Configuration (environment or repo-root `.env`): DATABASE_URL, OPENAI_API_KEY,
OPENAI_EMBEDDING_MODEL, OPENAI_EMBEDDING_DIMENSIONS.

openai, psycopg and pgvector are imported lazily inside the functions, so the
module imports with the standard library only (CI collects it without them).

Owner: rol 4 (indexado).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

from chunk_schema import validate_chunk

logger = logging.getLogger("index_documents")

REPO_ROOT = Path(__file__).resolve().parents[1]
CHUNKS_DIR = REPO_ROOT / "data" / "chunks"
# Catalog of indexed companies, read by the API's GET /companies (issue #40).
# data/ is the folder docker-compose mounts into the ingestion container.
DEFAULT_COMPANIES_PATH = REPO_ROOT / "data" / "companies.json"

SCHEMA = "rag"
TABLE = f"{SCHEMA}.chunks"
EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_DIMENSIONS = 1536
# OpenAI rejects a request over 300,000 tokens. A table chunk can reach 1,500 words, so 128 of
# them in one call can pass the limit; 32 never did with the 203 reports of the corpus.
DEFAULT_BATCH_SIZE = 32

# Takes a batch of texts, returns one vector per text in the same order.
Embedder = Callable[[Sequence[str]], List[List[float]]]


# ---------------------------------------------------------------------------
# Loading and validation
# ---------------------------------------------------------------------------


def load_chunks(chunks_dir: Path = CHUNKS_DIR) -> List[Dict[str, Any]]:
    """Load and validate the chunks of every .jsonl file in `chunks_dir`.

    Each chunk is checked with chunk_schema.validate_chunk. Raises ValueError,
    naming the file and line, on the first invalid line or on a `chunk_id` that
    appears twice (two chunks with one id would overwrite each other).
    """
    chunks: List[Dict[str, Any]] = []
    seen: Dict[str, str] = {}
    for path in sorted(Path(chunks_dir).glob("*.jsonl")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            where = f"{path.name}:{n}"
            try:
                chunk = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{where} is not valid JSON: {exc}") from None
            errors = validate_chunk(chunk)
            if errors:
                raise ValueError(f"{where} invalid chunk: {errors}")
            if chunk["chunk_id"] in seen:
                raise ValueError(f"{where} repeats chunk_id {chunk['chunk_id']!r} (first seen at {seen[chunk['chunk_id']]})")
            seen[chunk["chunk_id"]] = where
            # Postgres rejects NUL in a TEXT column; chunk files made before the extraction
            # dropped it (NTAP 2022) would stop the whole run.
            chunks.append({**chunk, "text": chunk["text"].replace("\x00", "")})
    return chunks


def group_by_document(chunks: Iterable[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Chunks grouped by `source_file`, keeping the input order."""
    documents: Dict[str, List[Dict[str, Any]]] = {}
    for chunk in chunks:
        documents.setdefault(chunk["source_file"], []).append(chunk)
    return documents


def batched(items: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    """Split a sequence into slices of at most `size` items."""
    if size < 1:
        raise ValueError("batch size must be >= 1")
    for start in range(0, len(items), size):
        yield items[start:start + size]


# ---------------------------------------------------------------------------
# Embeddings
# ---------------------------------------------------------------------------


def with_retries(
    fn: Callable[[], Any],
    *,
    is_retryable: Callable[[Exception], bool],
    max_attempts: int = 6,
    base_delay: float = 1.0,
    max_delay: float = 60.0,
    sleep: Callable[[float], None] = time.sleep,
) -> Any:
    """Call `fn`, retrying retryable errors with exponential backoff + jitter."""
    for attempt in range(1, max_attempts + 1):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 — filtered by is_retryable
            if attempt == max_attempts or not is_retryable(exc):
                raise
            delay = min(max_delay, base_delay * 2 ** (attempt - 1))
            delay += random.uniform(0, delay / 2)
            logger.warning("attempt %d failed (%s), retrying in %.1fs", attempt, exc, delay)
            sleep(delay)
    raise AssertionError("unreachable")


def _openai_retryable(exc: Exception) -> bool:
    import openai

    return isinstance(
        exc,
        (openai.RateLimitError, openai.APITimeoutError, openai.APIConnectionError, openai.InternalServerError),
    )


def openai_embedder(model: str, dimensions: int, api_key: Optional[str] = None) -> Embedder:
    """Embedder backed by the OpenAI embeddings API, with retries."""
    from openai import OpenAI

    # The SDK has its own retries; turn them off so ours (longer backoff) apply.
    client = OpenAI(api_key=api_key, max_retries=0)

    def embed(texts: Sequence[str]) -> List[List[float]]:
        response = with_retries(
            lambda: client.embeddings.create(model=model, input=list(texts), dimensions=dimensions),
            is_retryable=_openai_retryable,
        )
        # The API may return items out of order; `index` is authoritative.
        return [item.embedding for item in sorted(response.data, key=lambda d: d.index)]

    return embed


def default_dimensions() -> int:
    """Embedding size from OPENAI_EMBEDDING_DIMENSIONS, 1536 when unset (as in api settings)."""
    return int(os.getenv("OPENAI_EMBEDDING_DIMENSIONS") or DEFAULT_DIMENSIONS)


def embedding_text(chunk: Dict[str, Any]) -> str:
    """What gets embedded: the chunk under a line naming its company and year.

    A page of a 10-K rarely repeats either, so without the line the vectors of two
    reports look alike (docs/chunking-embedding-eval.md). The table stores `text`
    as it is.
    """
    return f"{chunk['company']} ({chunk['ticker']}), fiscal year {chunk['year']}\n{chunk['text']}"


def embed_chunks(
    chunks: List[Dict[str, Any]],
    model: str = EMBEDDING_MODEL,
    dims: Optional[int] = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    *,
    embed: Optional[Embedder] = None,
) -> List[List[float]]:
    """Embed each chunk (see `embedding_text`), in batches of `batch_size`, with backoff.

    Returns one vector per chunk, in order. `dims=None` reads
    OPENAI_EMBEDDING_DIMENSIONS (1536 by default); 512 truncates (Matryoshka).
    `embed` replaces the OpenAI client (tests, or one client reused across calls).
    """
    if embed is None:
        embed = openai_embedder(model, dims or default_dimensions())
    vectors: List[List[float]] = []
    for batch in batched(chunks, batch_size):
        vectors.extend(embed([embedding_text(c) for c in batch]))
    if len(vectors) != len(chunks):
        raise ValueError(f"got {len(vectors)} embeddings for {len(chunks)} chunks")
    return vectors


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------


def schema_sql(dimensions: int) -> List[str]:
    """DDL for the vector table. Idempotent: safe to run on every start."""
    return [
        "CREATE EXTENSION IF NOT EXISTS vector",
        f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}",
        f"""
        CREATE TABLE IF NOT EXISTS {TABLE} (
            chunk_id       TEXT PRIMARY KEY,
            content        TEXT NOT NULL,
            embedding      vector({int(dimensions)}) NOT NULL,
            content_tsv    tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
            source_file    TEXT NOT NULL,
            page           INTEGER NOT NULL,
            company        TEXT NOT NULL,
            ticker         TEXT NOT NULL,
            year           INTEGER NOT NULL,
            is_table       BOOLEAN NOT NULL,
            is_ocr         BOOLEAN NOT NULL,
            section        TEXT,
            statement_type TEXT,
            indexed_at     TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        # Cosine distance (`<=>`) is the right metric for OpenAI embeddings.
        f"CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON {TABLE} USING hnsw (embedding vector_cosine_ops)",
        # Full-text (BM25-style) half of the hybrid search.
        f"CREATE INDEX IF NOT EXISTS chunks_content_tsv ON {TABLE} USING gin (content_tsv)",
        # Fetches one document's chunks fast (exact search inside a 10-K).
        f"CREATE INDEX IF NOT EXISTS chunks_ticker_year ON {TABLE} (ticker, year)",
        # Re-indexing a document deletes its previous rows by source_file.
        f"CREATE INDEX IF NOT EXISTS chunks_source_file ON {TABLE} (source_file)",
    ]


# Shape of the embedding column if the table exists, NULL otherwise.
EXISTING_EMBEDDING_SQL = f"""
SELECT format_type(a.atttypid, a.atttypmod)
FROM pg_attribute a
WHERE a.attrelid = to_regclass('{TABLE}') AND a.attname = 'embedding'
"""

EXISTING_HAS_CHUNK_ID_SQL = f"""
SELECT count(*) FROM pg_attribute
WHERE attrelid = to_regclass('{TABLE}') AND attname = 'chunk_id'
"""

UPSERT_SQL = f"""
INSERT INTO {TABLE}
    (chunk_id, content, embedding, source_file, page, company, ticker, year,
     is_table, is_ocr, section, statement_type)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (chunk_id) DO UPDATE SET
    content        = EXCLUDED.content,
    embedding      = EXCLUDED.embedding,
    source_file    = EXCLUDED.source_file,
    page           = EXCLUDED.page,
    company        = EXCLUDED.company,
    ticker         = EXCLUDED.ticker,
    year           = EXCLUDED.year,
    is_table       = EXCLUDED.is_table,
    is_ocr         = EXCLUDED.is_ocr,
    section        = EXCLUDED.section,
    statement_type = EXCLUDED.statement_type,
    indexed_at     = now()
"""

DELETE_DOCUMENT_SQL = f"DELETE FROM {TABLE} WHERE source_file = %s"


def ensure_schema(conn: Any, dimensions: int) -> None:
    """Create the extension, schema, table and indexes if they don't exist.

    Raises RuntimeError if the table already exists with another shape: vectors
    of another size, or a table from an earlier version of this script. In both
    cases the table has to be dropped and everything re-indexed.
    """
    with conn.cursor() as cur:
        cur.execute(EXISTING_EMBEDDING_SQL)
        row = cur.fetchone()
        existing = row[0] if row else None
        if existing is not None:
            if existing != f"vector({int(dimensions)})":
                raise RuntimeError(
                    f"{TABLE}.embedding is {existing} but the configured size is {dimensions}: "
                    f"drop the table (DROP TABLE {TABLE}) and re-index everything."
                )
            cur.execute(EXISTING_HAS_CHUNK_ID_SQL)
            if not cur.fetchone()[0]:
                raise RuntimeError(
                    f"{TABLE} was created by an earlier version of this script (no chunk_id column): "
                    f"drop it (DROP TABLE {TABLE}) and re-index."
                )
        for statement in schema_sql(dimensions):
            cur.execute(statement)
    conn.commit()


def _to_vector(embedding: Sequence[float]) -> Any:
    from pgvector import Vector

    return Vector(list(embedding))


def upsert_rows(chunks: Sequence[Dict[str, Any]], embeddings: Sequence[Sequence[float]]) -> List[tuple]:
    """Parameter tuples for UPSERT_SQL, one per chunk."""
    if len(chunks) != len(embeddings):
        raise ValueError(f"got {len(embeddings)} embeddings for {len(chunks)} chunks")
    return [
        (
            c["chunk_id"],
            c["text"],
            _to_vector(e),
            c["source_file"],
            c["page"],
            c["company"],
            c["ticker"],
            c["year"],
            c["is_table"],
            c["is_ocr"],
            c.get("section"),
            c.get("statement_type"),
        )
        for c, e in zip(chunks, embeddings)
    ]


def connect(database_url: str) -> Any:
    import psycopg
    from pgvector.psycopg import register_vector

    conn = psycopg.connect(database_url)
    # The vector type only exists after CREATE EXTENSION, so create it first.
    with conn.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
    conn.commit()
    register_vector(conn)
    return conn


def replace_document(
    conn: Any,
    source_file: str,
    chunks: Sequence[Dict[str, Any]],
    embeddings: Sequence[Sequence[float]],
) -> int:
    """Replace one document's rows with `chunks`, in one transaction. Returns rows written.

    Deletes the document's previous rows first, so chunks left over from an earlier
    extraction or chunking do not stay in the table. If anything fails, the
    transaction is rolled back and the document keeps its previous rows.
    """
    rows = upsert_rows(chunks, embeddings)
    try:
        with conn.cursor() as cur:
            cur.execute(DELETE_DOCUMENT_SQL, (source_file,))
            cur.executemany(UPSERT_SQL, rows)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return len(rows)


def upsert_chunks(
    chunks: List[Dict[str, Any]],
    embeddings: List[List[float]],
    conn_url: Optional[str] = None,
    *,
    conn: Any = None,
) -> int:
    """Store chunks with their embeddings in pgvector. Returns rows written.

    Works per document: for every `source_file` in `chunks`, its previous rows are
    replaced by the given ones in one transaction. So `chunks` must hold every chunk
    of each document it touches. Re-running with the same chunks leaves the same
    table (the key is `chunk_id`).

    Uses `conn` if given; otherwise connects to `conn_url` (DATABASE_URL by default)
    and creates the table and indexes if they don't exist.
    """
    if len(chunks) != len(embeddings):
        raise ValueError(f"got {len(embeddings)} embeddings for {len(chunks)} chunks")
    if not chunks:
        return 0
    vector_of = {c["chunk_id"]: e for c, e in zip(chunks, embeddings)}

    def write(target: Any) -> int:
        total = 0
        for source_file, doc in group_by_document(chunks).items():
            total += replace_document(target, source_file, doc, [vector_of[c["chunk_id"]] for c in doc])
        return total

    if conn is not None:
        return write(conn)
    with connect(_database_url(conn_url)) as own:
        ensure_schema(own, len(embeddings[0]))
        return write(own)


def _database_url(explicit: Optional[str]) -> str:
    url = explicit or os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set (environment or .env).")
    return url


# ---------------------------------------------------------------------------
# Company catalog (companies.json)
# ---------------------------------------------------------------------------

# One row per ticker over the whole table, not just this run: indexing is
# incremental, so the catalog must list everything already stored.
# min(company) keeps the name deterministic if chunks spell it differently.
COMPANIES_SQL = f"""
SELECT ticker,
       min(company) AS company,
       array_agg(DISTINCT year ORDER BY year) AS years
FROM {TABLE}
GROUP BY ticker
ORDER BY ticker
"""


def build_companies(rows: Iterable[Sequence[Any]]) -> List[dict]:
    """Turn (ticker, company, years) rows into the companies.json entries."""
    return [
        {"ticker": ticker, "company": company, "years": [int(y) for y in (years or [])]}
        for ticker, company, years in rows
    ]


def fetch_companies(conn: Any) -> List[dict]:
    """Companies currently indexed in the vector table."""
    with conn.cursor() as cur:
        cur.execute(COMPANIES_SQL)
        return build_companies(cur.fetchall())


def write_companies(companies: Sequence[dict], path: Path) -> None:
    """Write the catalog atomically, so a reader never sees a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(list(companies), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def export_companies(conn: Any, path: Path) -> int:
    """Write companies.json from the table. Returns the number of companies."""
    companies = fetch_companies(conn)
    write_companies(companies, path)
    return len(companies)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def index_corpus(
    chunks_dir: Path = CHUNKS_DIR,
    dims: Optional[int] = None,
    *,
    database_url: Optional[str] = None,
    model: Optional[str] = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    companies_out: Optional[Path] = DEFAULT_COMPANIES_PATH,
    embed: Optional[Embedder] = None,
    conn: Any = None,
) -> int:
    """Run load_chunks -> embed_chunks -> upsert_chunks over the whole corpus.

    Validates every chunk first, then embeds and writes one document at a time, so
    memory holds one document's vectors and a crash loses at most that document
    (which keeps its previous rows). Ends by writing companies.json, unless
    `companies_out` is None. Returns the number of chunks written.
    """
    chunks = load_chunks(chunks_dir)
    if not chunks:
        logger.warning("no chunks found in %s: nothing to index", chunks_dir)
        return 0
    documents = group_by_document(chunks)
    logger.info("%d valid chunks in %d documents", len(chunks), len(documents))

    dims = dims or default_dimensions()
    model = model or os.getenv("OPENAI_EMBEDDING_MODEL") or EMBEDDING_MODEL
    embed = embed or openai_embedder(model, dims)

    def run(target: Any) -> int:
        ensure_schema(target, dims)
        total = 0
        for source_file, doc in documents.items():
            vectors = embed_chunks(doc, model, dims, batch_size, embed=embed)
            total += replace_document(target, source_file, doc, vectors)
            logger.info("indexed %s: %d chunks (%d in total)", source_file, len(doc), total)
        if companies_out is not None:
            n = export_companies(target, companies_out)
            logger.info("wrote %d companies to %s", n, companies_out)
        return total

    if conn is not None:
        return run(conn)
    with connect(_database_url(database_url)) as own:
        return run(own)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ING-5: embed the chunks and store them in Postgres/pgvector.")
    parser.add_argument("--chunks", type=Path, default=CHUNKS_DIR, help="folder with the chunk .jsonl files")
    parser.add_argument("--dims", type=int, default=None, help="embedding size (default: OPENAI_EMBEDDING_DIMENSIONS or 1536)")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument(
        "--companies-out",
        type=Path,
        default=DEFAULT_COMPANIES_PATH,
        help=f"where to write the catalog of indexed companies (default: {DEFAULT_COMPANIES_PATH})",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env")
    except ImportError:
        pass

    if not (os.getenv("OPENAI_API_KEY") or "").strip().startswith("sk-"):
        logger.error("OPENAI_API_KEY is not set to a real key (environment or .env).")
        return 2
    try:
        total = index_corpus(args.chunks, args.dims, batch_size=args.batch_size, companies_out=args.companies_out)
    except (ValueError, RuntimeError) as exc:
        logger.error("%s", exc)
        return 1
    logger.info("done: %d chunks indexed into %s", total, TABLE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
