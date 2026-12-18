"""
Tests for the hybrid retriever (api/app/retriever.py) against a real Postgres
with pgvector. They check the SQL itself, which the fakes of test_retriever.py
cannot. OpenAI is not used: the chunks get hand-made 3-dimension vectors.

They run only when TEST_DATABASE_URL is set. They DROP rag.chunks, so point it
at a throwaway database, never at a real one:

    docker run -d --name fact-retriever-test -p 5434:5432 -e POSTGRES_PASSWORD=postgres pgvector/pgvector:0.8.1-pg17
    TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5434/postgres pytest api/tests/test_retriever_pg.py
"""

import asyncio
import math
import os
import sys
from pathlib import Path

import pytest
from app.rag import RetrievalFilters
from app.retriever import TABLE, HybridRetriever, _FULL_TEXT, _MATCHES_WORDS, _where

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

TEST_DB = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_DB, reason="set TEST_DATABASE_URL to run against a real pgvector")

DIMS = 3
NTAP = dict(company="NetApp, Inc.", ticker="NTAP", year=2022, source_file="NASDAQ_NTAP_2022.pdf")
MSFT = dict(company="Microsoft Corp.", ticker="MSFT", year=2021, source_file="NASDAQ_MSFT_2021.pdf")

# (chunk_id, text, vector, metadata, page, statement_type). The question vector
# is [1, 0, 0], so the first number is roughly the cosine similarity.
CHUNKS = [
    ("ntap_rev", "Net revenues were $6.3 billion in fiscal 2022.", [1.0, 0.0, 0.0], NTAP, 30, None),
    ("ntap_risk", "Competition may reduce demand for our products.", [0.0, 1.0, 0.0], NTAP, 12, None),
    ("ntap_table", "Consolidated Statements of Operations\nNet revenues: 6,318 (2022)",
     [0.6, 0.8, 0.0], NTAP, 55, "income_statement"),
    ("ntap_assets", "Consolidated Balance Sheets\nTotal assets: 9,989 (2022)",
     [0.7, 0.7, 0.14], NTAP, 54, "balance_sheet"),
    ("msft_rev", "Revenue was $168.1 billion, up 18%.", [0.99, 0.0, 0.14], MSFT, 40, None),
]
QUESTION_VECTOR = [1.0, 0.0, 0.0]


class FixedEmbedder:
    async def embed(self, question):
        return QUESTION_VECTOR


@pytest.fixture(scope="module")
def db():
    import index_documents as ix

    with ix.connect(TEST_DB) as conn:
        with conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {ix.TABLE}")
        conn.commit()
        ix.ensure_schema(conn, DIMS)
        chunks = [
            {"chunk_id": cid, "text": text, "page": page, "is_table": stype is not None,
             "is_ocr": False, **meta, **({"statement_type": stype} if stype else {})}
            for cid, text, _, meta, page, stype in CHUNKS
        ]
        ix.upsert_chunks(chunks, [vector for _, _, vector, _, _, _ in CHUNKS], conn=conn)
        yield conn


def run(coro):
    # psycopg's async mode cannot use Windows' default ProactorEventLoop.
    loop = asyncio.SelectorEventLoop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def retrieve(question, filters=RetrievalFilters(), top_k=5, table_boost=False):
    from psycopg_pool import AsyncConnectionPool

    async def go():
        pool = AsyncConnectionPool(TEST_DB, open=False, timeout=10)
        await pool.open()
        retriever = HybridRetriever(pool, FixedEmbedder(), top_k=top_k, rrf_k=20, table_boost=table_boost)
        try:
            return await retriever.retrieve(question, filters)
        finally:
            await retriever.aclose()

    return run(go())


def ids(chunks):
    by_content = {text: cid for cid, text, *_ in CHUNKS}
    return [by_content[c.content] for c in chunks]


def test_returns_chunks_with_metadata_and_cosine_score(db):
    [first] = retrieve("What were NetApp's net revenues?", RetrievalFilters(ticker="NTAP"), top_k=1)
    assert ids([first]) == ["ntap_rev"]
    assert (first.company, first.ticker, first.year, first.page, first.source_file) == (
        "NetApp, Inc.", "NTAP", 2022, 30, "NASDAQ_NTAP_2022.pdf"
    )
    assert first.score == pytest.approx(1.0)


def test_filters_by_ticker_and_year(db):
    chunks = retrieve("revenue", RetrievalFilters(ticker="MSFT", year=2021))
    assert ids(chunks) == ["msft_rev"]
    assert retrieve("revenue", RetrievalFilters(ticker="MSFT", year=2022)) == []


def test_without_filters_searches_every_company(db):
    assert set(ids(retrieve("revenue"))) == {cid for cid, *_ in CHUNKS}


def test_score_is_the_cosine_similarity(db):
    chunks = retrieve("anything", RetrievalFilters(ticker="NTAP"))
    expected = {cid: _cosine(vector, QUESTION_VECTOR) for cid, _, vector, *_ in CHUNKS}
    for cid, chunk in zip(ids(chunks), chunks):
        assert chunk.score == pytest.approx(expected[cid], abs=1e-6)


def test_full_text_matches_any_word_and_skips_chunks_without_them(db):
    # "debt" is in no chunk: with AND nothing would match. With OR, the chunks
    # with "revenues" match, and the ones without any word are left out.
    where, params = _where(RetrievalFilters(ticker="NTAP"), _MATCHES_WORDS)
    query = _FULL_TEXT.format(table=TABLE, where=where)
    rows = db.execute(query, params | {"question": "net revenues and debt", "limit": 50}).fetchall()
    assert {chunk_id for chunk_id, _ in rows} == {"ntap_rev", "ntap_table"}
    assert dict(rows)["ntap_table"] == "income_statement"


def test_table_boost_moves_the_income_statement_up(db):
    question = "What were NetApp's net revenues in 2022?"
    filters = RetrievalFilters(ticker="NTAP")
    without = ids(retrieve(question, filters))
    with_boost = ids(retrieve(question, filters, table_boost=True))
    assert without.index("ntap_table") > 0
    assert with_boost[0] == "ntap_table"
    # The balance sheet table is not what the question asks for: never boosted.
    assert with_boost.index("ntap_assets") >= without.index("ntap_assets")


def _cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))
