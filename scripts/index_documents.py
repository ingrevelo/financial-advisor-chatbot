"""
Milestone 4 — embed chunks and upsert them into the vector store (Postgres + pgvector).

Takes the chunks produced by `preprocess.py`, generates an embedding for each one
(OpenAI `text-embedding-3-small` by default) and stores text + vector + metadata
in the `rag.chunks` table. Embedding calls are batched and retried with
exponential backoff on rate limits (RPM/TPM) and transient errors.

Re-running is safe: every chunk has a deterministic id built from
(source_file, page, chunk_index), so indexing the same chunk again updates
its row instead of duplicating it.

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


def upsert_chunks(conn: Any, chunks: Sequence[Chunk], embeddings: Sequence[Sequence[float]]) -> int:
    """Insert or update a batch of chunks in one transaction. Returns rows written."""
    rows = upsert_rows(chunks, embeddings)
    with conn.cursor() as cur:
        cur.executemany(UPSERT_SQL, rows)
    conn.commit()
    return len(rows)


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


def index_chunks(
    chunks: Iterable[Chunk],
    conn: Any,
    embed: Embedder,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> int:
    """Embed and store chunks batch by batch. Returns the number of chunks written.

    Each batch is committed on its own, so a crash loses at most one batch and
    a re-run picks up where it left off (already-stored chunks are overwritten).
    """
    total = 0
    for batch in batched(chunks, batch_size):
        embeddings = embed([c.text for c in batch])
        total += upsert_chunks(conn, batch, embeddings)
        logger.info("indexed %d chunks (batch of %d)", total, len(batch))
    return total


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Embed chunks and store them in Postgres/pgvector.")
    parser.add_argument("inputs", nargs="+", type=Path, help="JSONL files with one chunk per line")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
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

    logger.info("done: %d chunks indexed into %s (%s, %d dims)", total, TABLE, model, dimensions)
    return 0


if __name__ == "__main__":
    sys.exit(main())
