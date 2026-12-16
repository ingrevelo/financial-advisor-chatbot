"""
Milestone 4 — embed chunks and upsert them into the vector store (Postgres + pgvector).

Takes the chunks produced by `preprocess.py`, generates an embedding for each one
(OpenAI `text-embedding-3-small` by default) and stores text + vector + metadata
in the `rag.chunks` table. Embedding calls are batched and retried with
exponential backoff on rate limits (RPM/TPM) and transient errors.

Re-running is safe: each document (`source_file`) replaces its previous rows
in one transaction, so re-indexing a file after a new extraction or chunking
leaves exactly its new chunks, with no leftovers. Every chunk also has a
deterministic id built from (source_file, page, chunk_index).

After indexing, it writes `data/companies.json` (override with
`--companies-out`): the catalog of every company in the table, which the API
serves at GET /companies.

Input: one or more JSONL files, one chunk per line. Required keys: `text`,
`source_file`. Known optional keys: `page`, `chunk_index`, `company`,
`ticker`, `year`. Any other key is kept in the `metadata` JSONB column, so the
chunking output can grow without a schema change.

    {"text": "...", "source_file": "NASDAQ_NTAP_2022.pdf", "page": 35,
     "chunk_index": 2, "company": "NetApp, Inc.", "ticker": "NTAP", "year": 2022}

Usage:

    pip install -r scripts/requirements-index.txt
    python scripts/index_documents.py data/chunks/*.jsonl
    python scripts/index_documents.py data/chunks/ntap.jsonl --batch-size 50

Configuration (environment or repo-root `.env`): DATABASE_URL, OPENAI_API_KEY,
OPENAI_EMBEDDING_MODEL, OPENAI_EMBEDDING_DIMENSIONS.

Owner: Indexing & Vector DB role (rol 4).
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import logging
import os
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, List, Optional, Sequence

logger = logging.getLogger("index_documents")

SCHEMA = "rag"
TABLE = f"{SCHEMA}.chunks"
DEFAULT_MODEL = "text-embedding-3-small"
DEFAULT_DIMENSIONS = 1536
DEFAULT_BATCH_SIZE = 100
# Catalog of indexed companies, read by the API's GET /companies (issue #40).
# data/ is the folder docker-compose mounts into the ingestion container.
DEFAULT_COMPANIES_PATH = Path(__file__).resolve().parents[1] / "data" / "companies.json"

# Columns with a fixed place in the table. Every other input key goes to `metadata`.
KNOWN_FIELDS = ("text", "source_file", "page", "chunk_index", "company", "ticker", "year")

# Takes a batch of texts, returns one vector per text in the same order.
Embedder = Callable[[Sequence[str]], List[List[float]]]


# ---------------------------------------------------------------------------
# Chunk model
# ---------------------------------------------------------------------------


@dataclass
class Chunk:
    """One piece of a document, ready to be embedded and stored."""

    text: str
    source_file: str
    page: Optional[int] = None
    chunk_index: int = 0
    company: Optional[str] = None
    ticker: Optional[str] = None
    year: Optional[int] = None
    metadata: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict) -> "Chunk":
        """Build a chunk from one input record; unknown keys land in `metadata`."""
        text = data.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("chunk needs a non-empty 'text'")
        source_file = data.get("source_file")
        if not isinstance(source_file, str) or not source_file.strip():
            raise ValueError("chunk needs a non-empty 'source_file'")

        extra = {k: v for k, v in data.items() if k not in KNOWN_FIELDS and k != "metadata"}
        nested = data.get("metadata") or {}
        if not isinstance(nested, dict):
            raise ValueError("'metadata' must be an object")

        return cls(
            text=text,
            source_file=source_file,
            page=_optional_int(data.get("page"), "page"),
            chunk_index=_optional_int(data.get("chunk_index"), "chunk_index") or 0,
            company=data.get("company"),
            ticker=data.get("ticker"),
            year=_optional_int(data.get("year"), "year"),
            metadata={**nested, **extra},
        )

    @property
    def id(self) -> str:
        """Deterministic id: the same chunk always maps to the same row."""
        key = f"{self.source_file}|{self.page}|{self.chunk_index}"
        return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _optional_int(value: Any, name: str) -> Optional[int]:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"'{name}' must be an integer, got {value!r}")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"'{name}' must be an integer, got {value!r}") from None


def read_chunks(paths: Iterable[Path]) -> Iterator[Chunk]:
    """Yield chunks from JSONL files. Bad lines are logged and skipped."""
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            for line_no, line in enumerate(fh, start=1):
                if not line.strip():
                    continue
                try:
                    yield Chunk.from_dict(json.loads(line))
                except (json.JSONDecodeError, ValueError) as exc:
                    logger.warning("%s:%d skipped: %s", path, line_no, exc)


def batched(items: Iterable[Any], size: int) -> Iterator[list]:
    """Split an iterable into lists of at most `size` items."""
    if size < 1:
        raise ValueError("batch size must be >= 1")
    batch: list = []
    for item in items:
        batch.append(item)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch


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
            id           TEXT PRIMARY KEY,
            content      TEXT NOT NULL,
            embedding    vector({int(dimensions)}) NOT NULL,
            source_file  TEXT NOT NULL,
            page         INTEGER,
            chunk_index  INTEGER NOT NULL DEFAULT 0,
            company      TEXT,
            ticker       TEXT,
            year         INTEGER,
            metadata     JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            indexed_at   TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        # Cosine distance (`<=>`) is the right metric for OpenAI embeddings.
        f"CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON {TABLE} USING hnsw (embedding vector_cosine_ops)",
        # Lets the retriever filter by company/year before the vector search.
        f"CREATE INDEX IF NOT EXISTS chunks_ticker_year ON {TABLE} (ticker, year)",
        # Re-indexing a document deletes its previous rows by source_file.
        f"CREATE INDEX IF NOT EXISTS chunks_source_file ON {TABLE} (source_file)",
    ]


UPSERT_SQL = f"""
INSERT INTO {TABLE}
    (id, content, embedding, source_file, page, chunk_index, company, ticker, year, metadata)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (id) DO UPDATE SET
    content     = EXCLUDED.content,
    embedding   = EXCLUDED.embedding,
    company     = EXCLUDED.company,
    ticker      = EXCLUDED.ticker,
    year        = EXCLUDED.year,
    metadata    = EXCLUDED.metadata,
    indexed_at  = now()
"""


DELETE_DOCUMENT_SQL = f"DELETE FROM {TABLE} WHERE source_file = %s"


def ensure_schema(conn: Any, dimensions: int) -> None:
    """Create the extension, schema, table and indexes if they don't exist."""
    with conn.cursor() as cur:
        for statement in schema_sql(dimensions):
            cur.execute(statement)
    conn.commit()


def upsert_rows(chunks: Sequence[Chunk], embeddings: Sequence[Sequence[float]]) -> List[tuple]:
    """Parameter tuples for UPSERT_SQL, one per chunk."""
    if len(chunks) != len(embeddings):
        raise ValueError(f"got {len(embeddings)} embeddings for {len(chunks)} chunks")
    from psycopg.types.json import Jsonb

    return [
        (
            c.id,
            c.text,
            _to_vector(e),
            c.source_file,
            c.page,
            c.chunk_index,
            c.company,
            c.ticker,
            c.year,
            Jsonb(c.metadata),
        )
        for c, e in zip(chunks, embeddings)
    ]


def _to_vector(embedding: Sequence[float]) -> Any:
    from pgvector import Vector

    return Vector(list(embedding))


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


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def replace_document(
    conn: Any,
    source_file: str,
    chunks: Sequence[Chunk],
    embeddings: Sequence[Sequence[float]],
    *,
    delete_old: bool = True,
) -> int:
    """Store one document's chunks in a single transaction. Returns rows written.

    With `delete_old`, the document's previous rows are deleted first, so chunks
    left over from an earlier extraction or chunking (a different number of chunks,
    or different ids) do not stay in the table. If anything fails, the transaction
    is rolled back and the document keeps its previous rows.
    """
    rows = upsert_rows(chunks, embeddings)
    try:
        with conn.cursor() as cur:
            if delete_old:
                cur.execute(DELETE_DOCUMENT_SQL, (source_file,))
            cur.executemany(UPSERT_SQL, rows)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return len(rows)


def index_chunks(
    chunks: Iterable[Chunk],
    conn: Any,
    embed: Embedder,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> int:
    """Embed and store chunks document by document. Returns the number of chunks written.

    Chunks are grouped by `source_file` (consecutive chunks of the same file form
    one document). Each document is embedded in batches of `batch_size` and then
    replaces that file's rows in one transaction: re-indexing a file leaves exactly
    its new chunks. A crash loses at most the document being written, which keeps
    its previous rows.

    If a file shows up again later in the input (not right after its other chunks),
    its new chunks are added without deleting, so the earlier part is not lost.
    """
    total = 0
    replaced: set = set()
    for source_file, group in itertools.groupby(chunks, key=lambda c: c.source_file):
        doc = list(group)
        embeddings: List[List[float]] = []
        for batch in batched(doc, batch_size):
            embeddings.extend(embed([c.text for c in batch]))

        first_time = source_file not in replaced
        if not first_time:
            logger.warning("%s appears again later in the input: adding its chunks without deleting", source_file)
        total += replace_document(conn, source_file, doc, embeddings, delete_old=first_time)
        replaced.add(source_file)
        logger.info("indexed %s: %d chunks (%d in total)", source_file, len(doc), total)
    return total


# ---------------------------------------------------------------------------
# Company catalog (companies.json)
# ---------------------------------------------------------------------------

# One row per ticker over the whole table, not just this run: indexing is
# incremental, so the catalog must list everything already stored.
# min(company) keeps the name deterministic if chunks spell it differently.
COMPANIES_SQL = f"""
SELECT ticker,
       min(company) AS company,
       array_agg(DISTINCT year ORDER BY year) FILTER (WHERE year IS NOT NULL) AS years
FROM {TABLE}
WHERE ticker IS NOT NULL AND ticker <> ''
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


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Embed chunks and store them in Postgres/pgvector.")
    parser.add_argument("inputs", nargs="+", type=Path, help="JSONL files with one chunk per line")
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

        load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    except ImportError:
        pass

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL is not set")
    if not os.environ.get("OPENAI_API_KEY"):
        parser.error("OPENAI_API_KEY is not set")
    model = os.environ.get("OPENAI_EMBEDDING_MODEL", DEFAULT_MODEL)
    dimensions = int(os.environ.get("OPENAI_EMBEDDING_DIMENSIONS", DEFAULT_DIMENSIONS))

    missing = [p for p in args.inputs if not p.is_file()]
    if missing:
        parser.error(f"input not found: {', '.join(map(str, missing))}")

    with connect(database_url) as conn:
        ensure_schema(conn, dimensions)
        total = index_chunks(read_chunks(args.inputs), conn, openai_embedder(model, dimensions), args.batch_size)
        n_companies = export_companies(conn, args.companies_out)

    logger.info("done: %d chunks indexed into %s (%s, %d dims)", total, TABLE, model, dimensions)
    logger.info("wrote %d companies to %s", n_companies, args.companies_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
