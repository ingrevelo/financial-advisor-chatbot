"""
Tests for the indexing script (scripts/index_documents.py).

    pip install -r scripts/requirements-index.txt pytest
    pytest tests/test_index_documents.py

The unit tests need no OpenAI key and no database. The integration test at the
end runs only when TEST_DATABASE_URL points to a Postgres with pgvector, e.g.

    docker run -d -p 5433:5432 -e POSTGRES_PASSWORD=postgres pgvector/pgvector:pg16
    TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/postgres pytest tests/test_index_documents.py
"""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import index_documents as ix  # noqa: E402

RECORD = {
    "text": "Net revenues were $6.3 billion in fiscal 2022.",
    "source_file": "NASDAQ_NTAP_2022.pdf",
    "page": 35,
    "chunk_index": 2,
    "company": "NetApp, Inc.",
    "ticker": "NTAP",
    "year": 2022,
}


def make_chunk(i: int = 0, **overrides) -> ix.Chunk:
    return ix.Chunk.from_dict({**RECORD, "chunk_index": i, "text": f"chunk {i}", **overrides})


# ---- Chunk.from_dict -------------------------------------------------------


def test_from_dict_maps_known_fields():
    c = ix.Chunk.from_dict(RECORD)
    assert (c.text, c.source_file, c.page, c.chunk_index) == (RECORD["text"], "NASDAQ_NTAP_2022.pdf", 35, 2)
    assert (c.company, c.ticker, c.year) == ("NetApp, Inc.", "NTAP", 2022)
    assert c.metadata == {}


def test_from_dict_keeps_unknown_fields_in_metadata():
    c = ix.Chunk.from_dict({**RECORD, "section": "Item 7", "metadata": {"tokens": 480}})
    assert c.metadata == {"tokens": 480, "section": "Item 7"}


def test_from_dict_only_requires_text_and_source_file():
    c = ix.Chunk.from_dict({"text": "hello", "source_file": "a.pdf"})
    assert c.page is None and c.year is None and c.chunk_index == 0


def test_from_dict_casts_numeric_strings():
    c = ix.Chunk.from_dict({**RECORD, "page": "35", "year": "2022"})
    assert c.page == 35 and c.year == 2022


@pytest.mark.parametrize(
    "bad",
    [
        {"text": "", "source_file": "a.pdf"},
        {"text": "   ", "source_file": "a.pdf"},
        {"source_file": "a.pdf"},
        {"text": "hi"},
        {"text": "hi", "source_file": "a.pdf", "page": "abc"},
        {"text": "hi", "source_file": "a.pdf", "year": True},
        {"text": "hi", "source_file": "a.pdf", "metadata": "nope"},
    ],
)
def test_from_dict_rejects_invalid_records(bad):
    with pytest.raises(ValueError):
        ix.Chunk.from_dict(bad)


# ---- Chunk.id --------------------------------------------------------------


def test_id_is_deterministic_and_ignores_text():
    assert make_chunk(1).id == make_chunk(1, text="edited text").id


def test_id_differs_by_file_page_and_index():
    base = make_chunk(1)
    assert base.id != make_chunk(2).id
    assert base.id != make_chunk(1, page=36).id
    assert base.id != make_chunk(1, source_file="other.pdf").id


# ---- read_chunks / batched -------------------------------------------------


def test_read_chunks_skips_bad_lines(tmp_path, caplog):
    f = tmp_path / "chunks.jsonl"
    f.write_text(
        "\n".join([json.dumps(RECORD), "not json", "", json.dumps({"text": ""}), json.dumps(RECORD)]),
        encoding="utf-8",
    )
    chunks = list(ix.read_chunks([f]))
    assert len(chunks) == 2
    assert "skipped" in caplog.text


def test_batched_splits_and_keeps_remainder():
    assert list(ix.batched(range(5), 2)) == [[0, 1], [2, 3], [4]]
    assert list(ix.batched([], 3)) == []


def test_batched_rejects_zero():
    with pytest.raises(ValueError):
        list(ix.batched([1], 0))


# ---- with_retries ----------------------------------------------------------


class Flaky(Exception):
    pass


def test_with_retries_retries_then_succeeds():
    calls, sleeps = [], []

    def fn():
        calls.append(1)
        if len(calls) < 3:
            raise Flaky()
        return "ok"

    result = ix.with_retries(fn, is_retryable=lambda e: isinstance(e, Flaky), sleep=sleeps.append)
    assert result == "ok"
    assert len(calls) == 3 and len(sleeps) == 2
    assert sleeps[1] >= sleeps[0] * 1.3  # backoff grows (even with jitter)


def test_with_retries_gives_up_after_max_attempts():
    def fn():
        raise Flaky()

    with pytest.raises(Flaky):
        ix.with_retries(fn, is_retryable=lambda e: True, max_attempts=3, sleep=lambda s: None)


def test_with_retries_does_not_retry_other_errors():
    calls = []

    def fn():
        calls.append(1)
        raise KeyError()

    with pytest.raises(KeyError):
        ix.with_retries(fn, is_retryable=lambda e: isinstance(e, Flaky), sleep=lambda s: None)
    assert len(calls) == 1


# ---- index_chunks with a fake DB -------------------------------------------


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.executed.append(sql)
        self.conn.params.append(params)

    def executemany(self, sql, rows):
        if self.conn.fail_on_write:
            raise RuntimeError("write failed")
        self.conn.batches.append(list(rows))

    def fetchall(self):
        return self.conn.rows


class FakeConn:
    def __init__(self, rows=(), fail_on_write=False):
        self.executed, self.params, self.batches = [], [], []
        self.commits = self.rollbacks = 0
        self.rows = list(rows)
        self.fail_on_write = fail_on_write

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def deleted_files(self):
        return [p[0] for sql, p in zip(self.executed, self.params) if sql == ix.DELETE_DOCUMENT_SQL]


def fake_embedder(dims=3):
    calls = []

    def embed(texts):
        calls.append(list(texts))
        return [[float(len(t))] * dims for t in texts]

    embed.calls = calls
    return embed


def test_index_chunks_embeds_in_batches_and_writes_the_document_in_one_transaction():
    conn, embed = FakeConn(), fake_embedder()
    chunks = [make_chunk(i) for i in range(5)]

    total = ix.index_chunks(chunks, conn, embed, batch_size=2)

    assert total == 5
    assert [len(c) for c in embed.calls] == [2, 2, 1]
    # Delete the old rows, then write all five, then one commit.
    assert conn.deleted_files() == ["NASDAQ_NTAP_2022.pdf"]
    assert [len(b) for b in conn.batches] == [5]
    assert conn.commits == 1


def test_index_chunks_replaces_each_document_separately():
    conn, embed = FakeConn(), fake_embedder()
    chunks = [make_chunk(0), make_chunk(1), make_chunk(0, source_file="NASDAQ_MSFT_2021.pdf")]

    assert ix.index_chunks(chunks, conn, embed, batch_size=10) == 3

    # A batch of embeddings never mixes two documents.
    assert [len(c) for c in embed.calls] == [2, 1]
    assert conn.deleted_files() == ["NASDAQ_NTAP_2022.pdf", "NASDAQ_MSFT_2021.pdf"]
    assert [len(b) for b in conn.batches] == [2, 1]
    assert conn.commits == 2


def test_index_chunks_does_not_delete_a_file_twice_in_one_run(caplog):
    conn = FakeConn()
    other = "NASDAQ_MSFT_2021.pdf"
    chunks = [make_chunk(0), make_chunk(0, source_file=other), make_chunk(1)]

    with caplog.at_level("WARNING"):
        assert ix.index_chunks(chunks, conn, fake_embedder()) == 3

    # NTAP comes back after MSFT: its second part is added, not a second delete.
    assert conn.deleted_files() == ["NASDAQ_NTAP_2022.pdf", other]
    assert [len(b) for b in conn.batches] == [1, 1, 1]
    assert "appears again" in caplog.text


def test_index_chunks_failed_embedding_leaves_the_document_untouched():
    conn = FakeConn()

    def broken_embed(texts):
        raise RuntimeError("openai down")

    with pytest.raises(RuntimeError):
        ix.index_chunks([make_chunk(0)], conn, broken_embed)

    assert conn.executed == []
    assert conn.commits == 0


def test_replace_document_rolls_back_when_the_write_fails():
    conn = FakeConn(fail_on_write=True)
    chunks = [make_chunk(0)]

    with pytest.raises(RuntimeError):
        ix.replace_document(conn, "NASDAQ_NTAP_2022.pdf", chunks, [[1.0, 1.0, 1.0]])

    assert conn.rollbacks == 1
    assert conn.commits == 0


def test_replace_document_without_delete_only_upserts():
    conn = FakeConn()
    ix.replace_document(conn, "NASDAQ_NTAP_2022.pdf", [make_chunk(0)], [[1.0, 1.0, 1.0]], delete_old=False)
    assert conn.deleted_files() == []
    assert [len(b) for b in conn.batches] == [1]


def test_upsert_rows_match_columns():
    c = make_chunk(0, section="Item 7")
    (row,) = ix.upsert_rows([c], [[0.1, 0.2, 0.3]])
    assert row[0] == c.id
    assert row[1] == "chunk 0"
    assert list(row[2].to_list()) == pytest.approx([0.1, 0.2, 0.3])
    assert row[3:9] == ("NASDAQ_NTAP_2022.pdf", 35, 0, "NetApp, Inc.", "NTAP", 2022)
    assert row[9].obj == {"section": "Item 7"}


def test_upsert_rows_rejects_count_mismatch():
    with pytest.raises(ValueError):
        ix.upsert_rows([make_chunk(0), make_chunk(1)], [[0.1]])


def test_ensure_schema_uses_configured_dimensions():
    conn = FakeConn()
    ix.ensure_schema(conn, 512)
    ddl = "\n".join(conn.executed)
    assert "vector(512)" in ddl
    assert "CREATE EXTENSION IF NOT EXISTS vector" in ddl
    assert "vector_cosine_ops" in ddl
    assert "(source_file)" in ddl
    assert conn.commits == 1


# ---- companies.json --------------------------------------------------------


def test_build_companies_maps_rows_and_handles_missing_years():
    rows = [("MSFT", "Microsoft Corp.", [2021, 2023]), ("NTAP", "NetApp, Inc.", None)]
    assert ix.build_companies(rows) == [
        {"ticker": "MSFT", "company": "Microsoft Corp.", "years": [2021, 2023]},
        {"ticker": "NTAP", "company": "NetApp, Inc.", "years": []},
    ]


def test_companies_sql_covers_whole_table_and_skips_rows_without_ticker():
    sql = " ".join(ix.COMPANIES_SQL.split())
    assert f"FROM {ix.TABLE}" in sql
    assert "ticker IS NOT NULL" in sql
    assert "GROUP BY ticker" in sql


def test_write_companies_writes_json_and_leaves_no_temp_file(tmp_path):
    path = tmp_path / "out" / "companies.json"
    companies = [{"ticker": "NTAP", "company": "NetApp, Inc.", "years": [2022]}]

    ix.write_companies(companies, path)

    assert json.loads(path.read_text(encoding="utf-8")) == companies
    assert [p.name for p in path.parent.iterdir()] == ["companies.json"]


def test_write_companies_replaces_previous_file(tmp_path):
    path = tmp_path / "companies.json"
    ix.write_companies([{"ticker": "OLD", "company": None, "years": []}], path)
    ix.write_companies([], path)
    assert json.loads(path.read_text(encoding="utf-8")) == []


def test_export_companies_reads_the_table_and_writes_the_file(tmp_path):
    conn = FakeConn(rows=[("NTAP", "NetApp, Inc.", [2022, 2023])])
    path = tmp_path / "companies.json"

    assert ix.export_companies(conn, path) == 1

    assert conn.executed == [ix.COMPANIES_SQL]
    assert json.loads(path.read_text(encoding="utf-8")) == [
        {"ticker": "NTAP", "company": "NetApp, Inc.", "years": [2022, 2023]}
    ]


# ---- Integration (real Postgres + pgvector) --------------------------------

TEST_DB = os.environ.get("TEST_DATABASE_URL")


@pytest.mark.skipif(not TEST_DB, reason="set TEST_DATABASE_URL to run against a real pgvector")
def test_index_into_real_pgvector_is_idempotent():
    dims = 3
    with ix.connect(TEST_DB) as conn:
        with conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {ix.TABLE}")
        conn.commit()
        ix.ensure_schema(conn, dims)

        chunks = [make_chunk(i) for i in range(3)]
        assert ix.index_chunks(chunks, conn, fake_embedder(dims), batch_size=2) == 3
        # Re-index with a changed text: same rows, updated content.
        chunks[0] = make_chunk(0, text="updated")
        ix.index_chunks(chunks, conn, fake_embedder(dims), batch_size=2)

        with conn.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM {ix.TABLE}")
            assert cur.fetchone()[0] == 3
            cur.execute(f"SELECT content, ticker, page FROM {ix.TABLE} WHERE id = %s", (chunks[0].id,))
            assert cur.fetchone() == ("updated", "NTAP", 35)
            # Nearest neighbour by cosine distance works.
            cur.execute(f"SELECT id FROM {ix.TABLE} ORDER BY embedding <=> %s LIMIT 1", (ix._to_vector([7.0] * dims),))
            assert cur.fetchone() is not None


@pytest.mark.skipif(not TEST_DB, reason="set TEST_DATABASE_URL to run against a real pgvector")
def test_reindexing_with_fewer_chunks_leaves_no_leftovers():
    dims = 3
    other = "NASDAQ_MSFT_2021.pdf"
    with ix.connect(TEST_DB) as conn:
        with conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {ix.TABLE}")
        conn.commit()
        ix.ensure_schema(conn, dims)

        # First run: 4 small chunks of NTAP (on different pages) and 1 of MSFT.
        first = [make_chunk(i, page=30 + i) for i in range(4)]
        ix.index_chunks(first + [make_chunk(0, source_file=other)], conn, fake_embedder(dims))

        # New chunking: NTAP now has 2 bigger chunks, with different ids.
        second = [make_chunk(i, page=30 + 2 * i, text=f"big chunk {i}") for i in range(2)]
        assert ix.index_chunks(second, conn, fake_embedder(dims)) == 2

        with conn.cursor() as cur:
            cur.execute(f"SELECT source_file, content FROM {ix.TABLE} ORDER BY source_file, content")
            assert cur.fetchall() == [
                (other, "chunk 0"),
                ("NASDAQ_NTAP_2022.pdf", "big chunk 0"),
                ("NASDAQ_NTAP_2022.pdf", "big chunk 1"),
            ]


@pytest.mark.skipif(not TEST_DB, reason="set TEST_DATABASE_URL to run against a real pgvector")
def test_companies_catalog_from_real_pgvector(tmp_path):
    dims = 3
    with ix.connect(TEST_DB) as conn:
        with conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {ix.TABLE}")
        conn.commit()
        ix.ensure_schema(conn, dims)

        chunks = [
            make_chunk(0),
            make_chunk(1, year=2023, source_file="NASDAQ_NTAP_2023.pdf"),
            make_chunk(0, ticker="MSFT", company="Microsoft Corp.", year=2021, source_file="NASDAQ_MSFT_2021.pdf"),
            make_chunk(0, ticker=None, company=None, source_file="unknown.pdf"),
        ]
        ix.index_chunks(chunks, conn, fake_embedder(dims))

        path = tmp_path / "companies.json"
        assert ix.export_companies(conn, path) == 2

    assert json.loads(path.read_text(encoding="utf-8")) == [
        {"ticker": "MSFT", "company": "Microsoft Corp.", "years": [2021]},
        {"ticker": "NTAP", "company": "NetApp, Inc.", "years": [2022, 2023]},
    ]
