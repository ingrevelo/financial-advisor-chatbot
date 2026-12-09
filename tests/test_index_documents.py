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

    def executemany(self, sql, rows):
        self.conn.batches.append(list(rows))


class FakeConn:
    def __init__(self):
        self.executed, self.batches, self.commits = [], [], 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1


def fake_embedder(dims=3):
    calls = []

    def embed(texts):
        calls.append(list(texts))
        return [[float(len(t))] * dims for t in texts]

    embed.calls = calls
    return embed


def test_index_chunks_batches_embeds_and_commits_each_batch():
    conn, embed = FakeConn(), fake_embedder()
    chunks = [make_chunk(i) for i in range(5)]

    total = ix.index_chunks(chunks, conn, embed, batch_size=2)

    assert total == 5
    assert [len(c) for c in embed.calls] == [2, 2, 1]
    assert [len(b) for b in conn.batches] == [2, 2, 1]
    assert conn.commits == 3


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
    assert conn.commits == 1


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
