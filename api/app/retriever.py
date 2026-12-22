"""
Hybrid retriever over `rag.chunks` (ING-6).

For one question it runs two searches in Postgres and fuses them with RRF:

- dense: cosine distance between the question's embedding and `embedding`
  (HNSW index);
- full text: `content_tsv` against the question's words, joined with OR so a
  chunk does not need every word to match (the PoC used BM25, which works the
  same way).

Each search returns up to CANDIDATES chunk ids. `reciprocal_rank_fusion` merges
them, the dense list weighing `dense_weight` times as much as the full-text one
(the words of a question are a noisier signal than its meaning: docs/rag-retriever.md),
and the best `top_k` are read back with their content. `score` is the
cosine similarity of every returned chunk, also the ones only the full-text
search found, as docs/rag-contract.md defines it. RRF decides the order.

With `table_boost` on, a question about one financial statement adds
TABLE_BOOST to that statement's tables after fusion (app.rag.table_boost).

Filters by `ticker` and `year` apply to both searches. With a filter, Postgres
may use the HNSW index, take about 40 candidates from the whole table and only
then filter, returning fewer chunks than asked. `hnsw.iterative_scan` makes it
keep scanning until it has enough (docs/indexing.md).

Database failures become `RagError("retrieval_error")`; the error text goes to
the log only. Embedding failures come from `QueryEmbedder` with their own codes.

Owner: RAG pipeline role.
"""

import logging
from collections.abc import Sequence
from typing import Any, Protocol

import psycopg
from psycopg import sql

from app.rag import RagError, RetrievalFilters, RetrievedChunk
from app.rag.fusion import reciprocal_rank_fusion
from app.rag.table_boost import boost_tables, classify_question

logger = logging.getLogger(__name__)

TABLE = sql.Identifier("rag", "chunks")

# Chunk ids each search returns before fusion. 50 covers top_k=5 and leaves
# room for the table boost to move chunks up.
CANDIDATES = 50

# pgvector >= 0.8: keep scanning the HNSW index until LIMIT rows pass the filter.
_ITERATIVE_SCAN = "SET LOCAL hnsw.iterative_scan = relaxed_order"

_DENSE = sql.SQL(
    "SELECT chunk_id, statement_type FROM {table} {where} "
    "ORDER BY embedding <=> %(vector)s::vector LIMIT %(limit)s"
)

# plainto_tsquery joins the words with AND (&). Its text form, with & replaced
# by OR (|), is cast back to tsquery: the lexemes are already stemmed and quoted.
# Its WHERE always has `content_tsv @@ q.query` (_MATCHES_WORDS): chunks with
# none of the words are left out instead of ranked last.
_FULL_TEXT = sql.SQL(
    "WITH q AS (SELECT replace(plainto_tsquery('english', %(question)s)::text, '&', '|')::tsquery AS query) "
    "SELECT chunk_id, statement_type FROM {table}, q {where} "
    "ORDER BY ts_rank(content_tsv, q.query) DESC, chunk_id LIMIT %(limit)s"
)

_MATCHES_WORDS = sql.SQL("content_tsv @@ q.query")

_FETCH = sql.SQL(
    "SELECT chunk_id, content, company, ticker, year, source_file, page, "
    "1 - (embedding <=> %(vector)s::vector) AS score "
    "FROM {table} WHERE chunk_id = ANY(%(ids)s)"
)


class Embedder(Protocol):
    async def embed(self, question: str) -> list[float]: ...


class ConnectionPool(Protocol):
    """What the retriever needs from `psycopg_pool.AsyncConnectionPool`."""

    def connection(self) -> Any: ...

    async def close(self) -> None: ...


class HybridRetriever:
    """Finds the `top_k` chunks of `rag.chunks` that best answer a question.

    The pool and the embedder are passed in, so the app builds them at startup
    and tests pass fakes. `table_boost` comes from TABLE_BOOST_ENABLED.
    """

    def __init__(
        self,
        pool: ConnectionPool,
        embedder: Embedder,
        top_k: int,
        rrf_k: int,
        table_boost: bool = False,
        dense_weight: float = 1.0,
    ) -> None:
        self._pool = pool
        self._embedder = embedder
        self._top_k = top_k
        self._rrf_k = rrf_k
        self._table_boost = table_boost
        self._dense_weight = dense_weight

    async def retrieve(
        self, question: str, filters: RetrievalFilters, keywords: str | None = None
    ) -> list[RetrievedChunk]:
        """Return up to `top_k` chunks, best first. Empty if nothing matches.

        The dense search embeds `question`. The full-text search uses `keywords` when given
        and not blank (the question without the company and the year, which are filters
        already), and `question` otherwise.

        Raises:
            RagError: "retrieval_error" if the database fails; the embedder's
                codes if embedding the question fails.
        """
        vector = _vector_literal(await self._embedder.embed(question))
        where, params = _where(filters)
        full_text_where, _ = _where(filters, _MATCHES_WORDS)
        words = (keywords or "").strip() or question
        params |= {"vector": vector, "question": words, "limit": CANDIDATES}

        try:
            async with self._pool.connection() as conn, conn.transaction():
                await conn.execute(_ITERATIVE_SCAN)
                dense = await _candidates(conn, _DENSE.format(table=TABLE, where=where), params)
                full_text = await _candidates(
                    conn, _FULL_TEXT.format(table=TABLE, where=full_text_where), params
                )

                fused = reciprocal_rank_fusion(
                    [[chunk_id for chunk_id, _ in dense], [chunk_id for chunk_id, _ in full_text]],
                    k=self._rrf_k,
                    weights=[self._dense_weight, 1.0],
                )
                route = classify_question(question) if self._table_boost else None
                if route is not None:
                    fused = boost_tables(fused, dict(dense + full_text), route)
                top_ids = [chunk_id for chunk_id, _ in fused[: self._top_k]]
                if not top_ids:
                    return []
                cursor = await conn.execute(
                    _FETCH.format(table=TABLE), {"vector": vector, "ids": top_ids}
                )
                rows = await cursor.fetchall()
        except psycopg.Error as exc:
            logger.error("Retrieval query failed: %s", exc)
            raise RagError(
                "retrieval_error",
                "The reports could not be searched right now. Ask again in a few minutes.",
            ) from exc

        by_id = {row[0]: _to_chunk(row) for row in rows}
        # A chunk deleted between the queries is skipped.
        return [by_id[chunk_id] for chunk_id in top_ids if chunk_id in by_id]

    async def aclose(self) -> None:
        """Close the pool's connections, at application shutdown."""
        await self._pool.close()


def _where(
    filters: RetrievalFilters, *extra: sql.Composable
) -> tuple[sql.Composable, dict[str, Any]]:
    """The WHERE clause for `extra` and the filters that are set, and its parameters."""
    conditions: list[sql.Composable] = list(extra)
    params: dict[str, Any] = {}
    if filters.ticker is not None:
        conditions.append(sql.SQL("ticker = %(ticker)s"))
        params["ticker"] = filters.ticker
    if filters.year is not None:
        conditions.append(sql.SQL("year = %(year)s"))
        params["year"] = filters.year
    if not conditions:
        return sql.SQL(""), params
    return sql.SQL("WHERE ") + sql.SQL(" AND ").join(conditions), params


def _vector_literal(vector: Sequence[float]) -> str:
    """pgvector's text form, cast with `::vector`, so no type adapter is needed."""
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


async def _candidates(
    conn: Any, query: sql.Composable, params: dict[str, Any]
) -> list[tuple[str, str | None]]:
    """`(chunk_id, statement_type)` rows of one search, best first."""
    cursor = await conn.execute(query, params)
    return [(row[0], row[1]) for row in await cursor.fetchall()]


def _to_chunk(row: Sequence[Any]) -> RetrievedChunk:
    _, content, company, ticker, year, source_file, page, score = row
    return RetrievedChunk(
        content=content,
        company=company,
        ticker=ticker,
        year=year,
        source_file=source_file,
        page=page,
        score=float(score),
    )
