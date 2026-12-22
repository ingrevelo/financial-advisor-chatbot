"""
Tests for the hybrid retriever (api/app/retriever.py). Postgres and OpenAI are
faked: no database or API key needed. The SQL itself is checked against a real
database by hand (docs/indexing.md).

    pip install -r api/requirements.txt pytest
    pytest api/tests/test_retriever.py
"""

import asyncio
from contextlib import asynccontextmanager

import psycopg
import pytest
from app.rag import RagError, RetrievalFilters, RetrievedChunk
from app.retriever import CANDIDATES, HybridRetriever

VECTOR = [0.5, -0.25]
QUESTION = "What were NetApp's revenues in 2022?"


def row(chunk_id, score=0.8, page=3):
    return (chunk_id, f"text of {chunk_id}", "NetApp, Inc.", "NTAP", 2022, "NTAP_2022.pdf", page, score)


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows

    async def fetchall(self):
        return self.rows


class FakeConnection:
    """Answers each query by its kind: dense, full text or fetch.

    `dense` and `full_text` hold chunk ids, or `(chunk_id, statement_type)` pairs
    for tables.
    """

    def __init__(self, dense, full_text, rows, error=None):
        self.answers = {"dense": _candidates(dense), "full_text": _candidates(full_text), "fetch": rows}
        self.error = error
        self.queries = []  # (kind, sql text, params)
        self.in_transaction = False

    @asynccontextmanager
    async def transaction(self):
        self.in_transaction = True
        yield
        self.in_transaction = False

    async def execute(self, query, params=None):
        text = query if isinstance(query, str) else query.as_string(None)
        kind = _kind(text)
        self.queries.append((kind, text, params))
        if self.error is not None and kind != "set":
            raise self.error
        return FakeCursor(self.answers.get(kind, []))


def _candidates(entries):
    return [entry if isinstance(entry, tuple) else (entry, None) for entry in entries]


def _kind(text):
    if text.startswith("SET LOCAL"):
        return "set"
    if "ANY(" in text:
        return "fetch"
    if "content_tsv" in text:
        return "full_text"
    return "dense"


class FakePool:
    def __init__(self, conn):
        self.conn = conn
        self.closed = False

    async def close(self):
        self.closed = True

    @asynccontextmanager
    async def connection(self):
        yield self.conn


class FakeEmbedder:
    def __init__(self, error=None):
        self.error = error
        self.questions = []

    async def embed(self, question):
        self.questions.append(question)
        if self.error is not None:
            raise self.error
        return VECTOR


def retrieve(
    conn,
    filters=RetrievalFilters(),
    top_k=5,
    rrf_k=20,
    embedder=None,
    table_boost=False,
    dense_weight=1.0,
    keywords=None,
):
    retriever = HybridRetriever(
        FakePool(conn),
        embedder or FakeEmbedder(),
        top_k=top_k,
        rrf_k=rrf_k,
        table_boost=table_boost,
        dense_weight=dense_weight,
    )
    return asyncio.run(retriever.retrieve(QUESTION, filters, keywords=keywords))


def queries_of(conn, kind):
    return [(text, params) for k, text, params in conn.queries if k == kind]


def test_returns_retrieved_chunks_with_the_cosine_score():
    conn = FakeConnection(dense=["a"], full_text=["a"], rows=[row("a", score=0.91, page=24)])
    assert retrieve(conn) == [
        RetrievedChunk(
            content="text of a",
            company="NetApp, Inc.",
            ticker="NTAP",
            year=2022,
            source_file="NTAP_2022.pdf",
            page=24,
            score=0.91,
        )
    ]


def test_orders_by_fusion_not_by_cosine_score():
    # "b" is second in dense and first in full text, so RRF puts it first,
    # even though "a" has the higher cosine score.
    conn = FakeConnection(
        dense=["a", "b"], full_text=["b", "c"], rows=[row("c", 0.5), row("a", 0.9), row("b", 0.7)]
    )
    assert [c.content for c in retrieve(conn)] == ["text of b", "text of a", "text of c"]


def test_returns_at_most_top_k_and_fetches_only_those():
    conn = FakeConnection(dense=["a", "b", "c"], full_text=[], rows=[row("a"), row("b")])
    chunks = retrieve(conn, top_k=2)
    assert len(chunks) == 2
    [(_, params)] = queries_of(conn, "fetch")
    assert params["ids"] == ["a", "b"]


def test_chunk_found_only_by_full_text_is_returned():
    conn = FakeConnection(dense=[], full_text=["t"], rows=[row("t", 0.3)])
    assert [c.score for c in retrieve(conn)] == [0.3]


def test_no_matches_returns_empty_without_fetching():
    conn = FakeConnection(dense=[], full_text=[], rows=[])
    assert retrieve(conn) == []
    assert queries_of(conn, "fetch") == []


def test_skips_a_chunk_missing_from_the_fetch():
    conn = FakeConnection(dense=["a", "gone"], full_text=[], rows=[row("a")])
    assert [c.content for c in retrieve(conn)] == ["text of a"]


def test_rrf_k_changes_the_order():
    # "a" is 1st in dense only; "b" is 4th in both. With a small k the first
    # position weighs more: 1/(1+1) > 2/(1+4), so "a" wins. With k=60,
    # 1/61 < 2/64, so "b" wins.
    dense, full_text = ["a", "x", "y", "b"], ["z", "w", "v", "b"]
    rows = [row(i) for i in ["a", "b", "x", "y", "z", "w", "v"]]
    small = retrieve(FakeConnection(dense, full_text, rows), rrf_k=1)
    large = retrieve(FakeConnection(dense, full_text, rows), rrf_k=60)
    assert small[0].content == "text of a"
    assert large[0].content == "text of b"


def test_both_searches_ask_for_candidates_and_embed_the_question_once():
    conn = FakeConnection(dense=["a"], full_text=[], rows=[row("a")])
    embedder = FakeEmbedder()
    retrieve(conn, embedder=embedder)
    assert embedder.questions == [QUESTION]
    for kind in ("dense", "full_text"):
        [(_, params)] = queries_of(conn, kind)
        assert params["limit"] == CANDIDATES
    [(_, params)] = queries_of(conn, "full_text")
    assert params["question"] == QUESTION


def test_vector_is_sent_as_pgvector_text():
    conn = FakeConnection(dense=["a"], full_text=[], rows=[row("a")])
    retrieve(conn)
    for kind in ("dense", "fetch"):
        [(text, params)] = queries_of(conn, kind)
        assert params["vector"] == "[0.5,-0.25]"
        assert "%(vector)s::vector" in text


def test_iterative_scan_is_set_first_inside_a_transaction():
    conn = FakeConnection(dense=[], full_text=[], rows=[])
    retrieve(conn)
    kind, text, _ = conn.queries[0]
    assert kind == "set"
    assert text == "SET LOCAL hnsw.iterative_scan = relaxed_order"


def test_full_text_search_joins_words_with_or():
    conn = FakeConnection(dense=[], full_text=[], rows=[])
    retrieve(conn)
    [(text, _)] = queries_of(conn, "full_text")
    assert "plainto_tsquery('english', %(question)s)::text, '&', '|')::tsquery" in text


@pytest.mark.parametrize(
    "filters, conditions, expected",
    [
        (RetrievalFilters(), "", {}),
        (RetrievalFilters(ticker="NTAP"), "ticker = %(ticker)s", {"ticker": "NTAP"}),
        (RetrievalFilters(year=2022), "year = %(year)s", {"year": 2022}),
        (
            RetrievalFilters(ticker="NTAP", year=2022),
            "ticker = %(ticker)s AND year = %(year)s",
            {"ticker": "NTAP", "year": 2022},
        ),
    ],
)
def test_filters_apply_to_both_searches(filters, conditions, expected):
    conn = FakeConnection(dense=[], full_text=[], rows=[])
    retrieve(conn, filters=filters)

    [(dense_text, dense_params)] = queries_of(conn, "dense")
    if conditions:
        assert f"WHERE {conditions} ORDER BY" in dense_text
    else:
        assert "WHERE" not in dense_text

    [(full_text, full_params)] = queries_of(conn, "full_text")
    words = "WHERE content_tsv @@ q.query"
    assert (f"{words} AND {conditions} ORDER BY" if conditions else f"{words} ORDER BY") in full_text

    for params in (dense_params, full_params):
        for key, value in expected.items():
            assert params[key] == value
        assert ("ticker" in params) == ("ticker" in expected)
        assert ("year" in params) == ("year" in expected)


def test_database_error_becomes_retrieval_error():
    conn = FakeConnection(dense=[], full_text=[], rows=[], error=psycopg.OperationalError("connection lost"))
    with pytest.raises(RagError) as info:
        retrieve(conn)
    assert info.value.code == "retrieval_error"
    assert "connection lost" not in info.value.message


def test_embedding_error_passes_through_without_querying():
    conn = FakeConnection(dense=[], full_text=[], rows=[])
    error = RagError("upstream_timeout", "took too long")
    with pytest.raises(RagError) as info:
        retrieve(conn, embedder=FakeEmbedder(error=error))
    assert info.value is error
    assert conn.queries == []


# QUESTION asks for revenues, so it is classified as income_statement. With
# k=20 the table is 3rd (1/23 = 0.043); +0.03 puts it above "text" (1/21 = 0.048).
# The balance sheet table is not boosted and stays last.
BOOST_CASE = dict(
    dense=["text", "risk", ("table", "income_statement"), ("balance", "balance_sheet")],
    full_text=[],
    rows=[row("text"), row("risk"), row("table"), row("balance")],
)


def test_table_boost_moves_the_matching_table_up():
    chunks = retrieve(FakeConnection(**BOOST_CASE), table_boost=True)
    assert [c.content for c in chunks] == ["text of table", "text of text", "text of risk", "text of balance"]


def test_table_boost_off_keeps_the_fused_order():
    chunks = retrieve(FakeConnection(**BOOST_CASE))
    assert [c.content for c in chunks] == ["text of text", "text of risk", "text of table", "text of balance"]


def test_searches_read_the_statement_type():
    conn = FakeConnection(dense=[], full_text=[], rows=[])
    retrieve(conn)
    for kind in ("dense", "full_text"):
        [(text, _)] = queries_of(conn, kind)
        assert "SELECT chunk_id, statement_type " in text


def test_aclose_closes_the_pool():
    pool = FakePool(FakeConnection(dense=[], full_text=[], rows=[]))
    retriever = HybridRetriever(pool, FakeEmbedder(), top_k=5, rrf_k=20)
    asyncio.run(retriever.aclose())
    assert pool.closed


class FakeAsyncConnectionPool:
    """Stands in for psycopg_pool.AsyncConnectionPool: records how it was built."""

    instances = []

    def __init__(self, conninfo, **kwargs):
        self.conninfo = conninfo
        self.kwargs = kwargs
        self.opened = False
        FakeAsyncConnectionPool.instances.append(self)

    async def open(self):
        self.opened = True


def test_build_retriever_reads_the_settings(monkeypatch):
    from app import pipeline
    from app.settings import Settings

    monkeypatch.setattr(pipeline, "AsyncConnectionPool", FakeAsyncConnectionPool)
    settings = Settings(
        _env_file=None,
        database_url="postgresql://user:pass@db:5432/fact",
        openai_api_key="sk-test",
        openai_embedding_model="text-embedding-3-small",
        openai_embedding_dimensions=1536,
        top_k=7,
        rrf_k=30,
        table_boost_enabled=True,
    )
    retriever = asyncio.run(pipeline.build_retriever(settings))

    pool = FakeAsyncConnectionPool.instances[-1]
    assert pool.conninfo == "postgresql://user:pass@db:5432/fact"
    assert pool.kwargs == {"open": False, "timeout": pipeline.POOL_TIMEOUT_S}
    assert pool.opened
    assert isinstance(retriever, HybridRetriever)
    assert (retriever._top_k, retriever._rrf_k, retriever._table_boost) == (7, 30, True)
    assert retriever._embedder._model == "text-embedding-3-small"
    assert retriever._embedder._dimensions == 1536


def test_dense_weight_favours_the_dense_ranking():
    # Equal weights: "b" (1st in full text) ties "x" (1st in dense) and beats "a" (2nd in dense).
    # With the dense list weighing 3 times as much, "a" overtakes "b".
    dense, full_text = ["x", "a"], ["b", "y"]
    rows = [row(i) for i in ["x", "a", "b", "y"]]

    equal = retrieve(FakeConnection(dense, full_text, rows), top_k=3)
    heavy = retrieve(FakeConnection(dense, full_text, rows), top_k=3, dense_weight=3.0)

    assert [c.content for c in equal] == ["text of x", "text of b", "text of a"]
    assert [c.content for c in heavy] == ["text of x", "text of a", "text of b"]


def test_keywords_replace_the_question_in_the_full_text_search_only():
    conn = FakeConnection(dense=["a"], full_text=[], rows=[row("a")])
    embedder = FakeEmbedder()

    retrieve(conn, embedder=embedder, keywords="employees total")

    assert embedder.questions == [QUESTION]
    [(_, params)] = queries_of(conn, "full_text")
    assert params["question"] == "employees total"


@pytest.mark.parametrize("keywords", [None, "", "   "])
def test_without_usable_keywords_the_full_text_search_uses_the_question(keywords):
    conn = FakeConnection(dense=["a"], full_text=[], rows=[row("a")])

    retrieve(conn, keywords=keywords)

    [(_, params)] = queries_of(conn, "full_text")
    assert params["question"] == QUESTION
