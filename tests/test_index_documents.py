"""
Tests for the indexing script (scripts/index_documents.py).

    pip install -r scripts/requirements-index.txt pytest
    pytest tests/test_index_documents.py

The unit tests need no OpenAI key and no database. The integration tests at the
end run only when TEST_DATABASE_URL points to a Postgres with pgvector, e.g.

    docker run -d -p 5433:5432 -e POSTGRES_PASSWORD=postgres pgvector/pgvector:0.8.1-pg17
    TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/postgres pytest tests/test_index_documents.py
"""

import json
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import chunk_schema  # noqa: E402
import index_documents as ix  # noqa: E402

FIXTURES = REPO_ROOT / "tests" / "fixtures"
NTAP = "NASDAQ_NTAP_2022.pdf"
MSFT = "NASDAQ_MSFT_2021.pdf"


def make_chunk(i: int = 0, **overrides) -> dict:
    """A valid chunk (per chunk_schema) of the NTAP 10-K, page 35 by default."""
    chunk = {
        "text": f"chunk {i}",
        "company": "NetApp, Inc.",
        "ticker": "NTAP",
        "year": 2022,
        "page": 35,
        "source_file": NTAP,
        "is_table": False,
        "is_ocr": False,
    }
    chunk.update(overrides)
    chunk.setdefault("chunk_id", f"{chunk['ticker'].lower()}_{chunk['year']}_p{chunk['page']}_c{i:02d}")
    assert chunk_schema.validate_chunk(chunk) == [], "test helper built an invalid chunk"
    return chunk


def msft_chunk(i: int = 0, **overrides) -> dict:
    return make_chunk(i, company="Microsoft Corp.", ticker="MSFT", year=2021, source_file=MSFT, **overrides)


def write_jsonl(path: Path, chunks) -> None:
    path.write_text("\n".join(json.dumps(c) for c in chunks) + "\n", encoding="utf-8")


# ---- load_chunks ------------------------------------------------------------


def test_load_chunks_reads_the_sample_fixture():
    chunks = ix.load_chunks(FIXTURES)
    assert len(chunks) >= 4
    assert all(chunk_schema.is_valid_chunk(c) for c in chunks)


def test_load_chunks_reads_every_file_and_skips_blank_lines(tmp_path):
    write_jsonl(tmp_path / "a.jsonl", [make_chunk(0), make_chunk(1)])
    (tmp_path / "b.jsonl").write_text("\n" + json.dumps(msft_chunk(0)) + "\n\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")

    chunks = ix.load_chunks(tmp_path)

    assert [c["chunk_id"] for c in chunks] == ["ntap_2022_p35_c00", "ntap_2022_p35_c01", "msft_2021_p35_c00"]


def test_load_chunks_drops_nul_characters_from_the_text(tmp_path):
    # PyMuPDF returns NUL for glyphs without a Unicode mapping (bullets in some fonts);
    # Postgres rejects it in a TEXT column. json.dumps writes it as \u0000.
    write_jsonl(tmp_path / "a.jsonl", [make_chunk(0, text="\x00 We evaluate whether\x00 products")])

    (chunk,) = ix.load_chunks(tmp_path)

    assert chunk["text"] == " We evaluate whether products"


def test_load_chunks_of_an_empty_folder_is_empty(tmp_path):
    assert ix.load_chunks(tmp_path) == []


@pytest.mark.parametrize(
    "line,message",
    [
        ("not json", "not valid JSON"),
        (json.dumps({"chunk_id": "x"}), "missing required field"),
        (json.dumps({**make_chunk(0), "pagina": 3}), "unknown field 'pagina'"),
    ],
)
def test_load_chunks_names_the_file_and_line_of_a_bad_chunk(tmp_path, line, message):
    (tmp_path / "bad.jsonl").write_text(json.dumps(make_chunk(0)) + "\n" + line + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="bad.jsonl:2") as exc:
        ix.load_chunks(tmp_path)
    assert message in str(exc.value)


def test_load_chunks_rejects_a_repeated_chunk_id(tmp_path):
    write_jsonl(tmp_path / "a.jsonl", [make_chunk(0)])
    write_jsonl(tmp_path / "b.jsonl", [make_chunk(0, text="other text, same id")])
    with pytest.raises(ValueError, match="repeats chunk_id 'ntap_2022_p35_c00'.*a.jsonl:1"):
        ix.load_chunks(tmp_path)


# ---- group_by_document / batched --------------------------------------------


def test_group_by_document_keeps_order_even_when_files_are_mixed():
    chunks = [make_chunk(0), msft_chunk(0), make_chunk(1)]
    groups = ix.group_by_document(chunks)
    assert list(groups) == [NTAP, MSFT]
    assert [c["chunk_id"] for c in groups[NTAP]] == ["ntap_2022_p35_c00", "ntap_2022_p35_c01"]


def test_batched_splits_and_keeps_remainder():
    assert list(ix.batched([0, 1, 2, 3, 4], 2)) == [[0, 1], [2, 3], [4]]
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


# ---- embed_chunks ------------------------------------------------------------


def fake_embedder(dims=3):
    calls = []

    def embed(texts):
        calls.append(list(texts))
        return [[float(len(t))] * dims for t in texts]

    embed.calls = calls
    return embed


def test_embed_chunks_embeds_the_text_in_batches():
    embed = fake_embedder()
    chunks = [make_chunk(i) for i in range(5)]

    vectors = ix.embed_chunks(chunks, batch_size=2, embed=embed)

    assert [len(c) for c in embed.calls] == [2, 2, 1]
    assert [text.splitlines()[-1] for text in embed.calls[0]] == ["chunk 0", "chunk 1"]
    assert len(vectors) == 5


def test_embed_chunks_names_the_company_and_year_in_the_embedded_text():
    embed = fake_embedder()

    ix.embed_chunks([make_chunk(0), msft_chunk(1)], embed=embed)

    assert embed.calls[0] == [
        "NetApp, Inc. (NTAP), fiscal year 2022\nchunk 0",
        "Microsoft Corp. (MSFT), fiscal year 2021\nchunk 1",
    ]


def test_the_table_keeps_the_chunk_text_without_the_company_line():
    assert ix.upsert_rows([make_chunk(0)], [[0.0]])[0][1] == "chunk 0"


def test_embed_chunks_rejects_a_wrong_number_of_vectors():
    with pytest.raises(ValueError, match="2 embeddings for 3 chunks"):
        ix.embed_chunks([make_chunk(i) for i in range(3)], embed=lambda texts: [[0.0], [0.0]])


def test_default_dimensions_reads_the_environment(monkeypatch):
    monkeypatch.delenv("OPENAI_EMBEDDING_DIMENSIONS", raising=False)
    assert ix.default_dimensions() == 1536
    monkeypatch.setenv("OPENAI_EMBEDDING_DIMENSIONS", "512")
    assert ix.default_dimensions() == 512


# ---- database layer with a fake connection -----------------------------------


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

    def fetchone(self):
        return self.conn.fetchone_results.pop(0) if self.conn.fetchone_results else None

    def fetchall(self):
        return self.conn.rows


class FakeConn:
    """Records what the indexer sends. `fetchone_results` feeds ensure_schema's checks."""

    def __init__(self, rows=(), fail_on_write=False, fetchone_results=()):
        self.executed, self.params, self.batches = [], [], []
        self.commits = self.rollbacks = 0
        self.rows = list(rows)
        self.fail_on_write = fail_on_write
        self.fetchone_results = list(fetchone_results)

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def deleted_files(self):
        return [p[0] for sql, p in zip(self.executed, self.params) if sql == ix.DELETE_DOCUMENT_SQL]


def test_upsert_rows_match_columns():
    # statement_type is not in main's chunk schema yet (pending PR); the indexer
    # already stores it when a chunk carries it.
    c = {**make_chunk(0, is_table=True, section="Item 8"), "statement_type": "income"}
    (row,) = ix.upsert_rows([c], [[0.1, 0.2, 0.3]])
    assert row[0] == "ntap_2022_p35_c00"
    assert row[1] == "chunk 0"
    assert row[3:] == (NTAP, 35, "NetApp, Inc.", "NTAP", 2022, True, False, "Item 8", "income")


def test_upsert_rows_leaves_missing_optional_fields_empty():
    (row,) = ix.upsert_rows([make_chunk(0)], [[0.1, 0.2, 0.3]])
    assert row[-2:] == (None, None)


def test_upsert_rows_rejects_count_mismatch():
    with pytest.raises(ValueError):
        ix.upsert_rows([make_chunk(0)], [])


def test_schema_sql_has_vector_fulltext_and_filter_indexes():
    ddl = "\n".join(ix.schema_sql(512))
    assert "vector(512)" in ddl
    assert "chunk_id       TEXT PRIMARY KEY" in ddl
    assert "to_tsvector('english', content)" in ddl
    assert "USING gin (content_tsv)" in ddl
    assert "vector_cosine_ops" in ddl
    assert "(ticker, year)" in ddl and "(source_file)" in ddl
    for column in ("is_table", "is_ocr", "section", "statement_type"):
        assert column in ddl


def test_ensure_schema_creates_everything_on_a_new_database():
    conn = FakeConn()  # fetchone -> None: the table does not exist yet
    ix.ensure_schema(conn, 1536)
    assert all(sql in conn.executed for sql in ix.schema_sql(1536))
    assert conn.commits == 1


def test_ensure_schema_rejects_another_vector_size():
    conn = FakeConn(fetchone_results=[("vector(512)",)])
    with pytest.raises(RuntimeError, match="vector\\(512\\).*1536"):
        ix.ensure_schema(conn, 1536)


def test_ensure_schema_rejects_a_table_from_the_earlier_version():
    conn = FakeConn(fetchone_results=[("vector(1536)",), (0,)])
    with pytest.raises(RuntimeError, match="no chunk_id column"):
        ix.ensure_schema(conn, 1536)


def test_ensure_schema_accepts_the_current_table():
    conn = FakeConn(fetchone_results=[("vector(1536)",), (1,)])
    ix.ensure_schema(conn, 1536)
    assert conn.commits == 1


def test_replace_document_deletes_then_writes_in_one_transaction():
    conn = FakeConn()
    ix.replace_document(conn, NTAP, [make_chunk(0), make_chunk(1)], [[1.0] * 3, [2.0] * 3])
    assert conn.deleted_files() == [NTAP]
    assert [len(b) for b in conn.batches] == [2]
    assert conn.commits == 1


def test_replace_document_rolls_back_when_the_write_fails():
    conn = FakeConn(fail_on_write=True)
    with pytest.raises(RuntimeError):
        ix.replace_document(conn, NTAP, [make_chunk(0)], [[1.0] * 3])
    assert conn.rollbacks == 1
    assert conn.commits == 0


def test_upsert_chunks_replaces_each_document_once():
    conn = FakeConn()
    chunks = [make_chunk(0), msft_chunk(0), make_chunk(1)]
    vectors = [[1.0] * 3, [2.0] * 3, [3.0] * 3]

    assert ix.upsert_chunks(chunks, vectors, conn=conn) == 3

    # NTAP shows up twice in the input but is deleted and written once, whole.
    assert conn.deleted_files() == [NTAP, MSFT]
    assert [[r[0] for r in b] for b in conn.batches] == [["ntap_2022_p35_c00", "ntap_2022_p35_c01"], ["msft_2021_p35_c00"]]
    # Each chunk keeps its own vector after the regrouping.
    assert conn.batches[0][1][2].to_list() == [3.0] * 3


def test_upsert_chunks_with_nothing_to_write_does_nothing():
    conn = FakeConn()
    assert ix.upsert_chunks([], [], conn=conn) == 0
    assert conn.executed == []


def test_upsert_chunks_rejects_count_mismatch():
    with pytest.raises(ValueError):
        ix.upsert_chunks([make_chunk(0)], [], conn=FakeConn())


# ---- index_corpus --------------------------------------------------------------


def test_index_corpus_validates_everything_before_embedding(tmp_path):
    write_jsonl(tmp_path / "a.jsonl", [make_chunk(0)])
    (tmp_path / "b.jsonl").write_text(json.dumps({"chunk_id": "broken"}) + "\n", encoding="utf-8")
    embed, conn = fake_embedder(), FakeConn()

    with pytest.raises(ValueError, match="b.jsonl:1"):
        ix.index_corpus(tmp_path, 3, embed=embed, conn=conn, companies_out=None)

    assert embed.calls == []
    assert conn.executed == []


def test_index_corpus_writes_document_by_document_and_the_catalog(tmp_path):
    write_jsonl(tmp_path / "ntap.jsonl", [make_chunk(i) for i in range(3)])
    write_jsonl(tmp_path / "msft.jsonl", [msft_chunk(0)])
    embed = fake_embedder()
    conn = FakeConn(rows=[("MSFT", "Microsoft Corp.", [2021]), ("NTAP", "NetApp, Inc.", [2022])])
    out = tmp_path / "out" / "companies.json"

    total = ix.index_corpus(tmp_path, 3, embed=embed, conn=conn, batch_size=2, companies_out=out)

    assert total == 4
    # Files are read in name order (msft, ntap); batches never mix documents.
    assert [len(c) for c in embed.calls] == [1, 2, 1]
    assert conn.deleted_files() == [MSFT, NTAP]
    assert json.loads(out.read_text(encoding="utf-8"))[1] == {"ticker": "NTAP", "company": "NetApp, Inc.", "years": [2022]}


def test_index_corpus_with_no_chunks_touches_nothing(tmp_path):
    conn = FakeConn()
    assert ix.index_corpus(tmp_path, 3, embed=fake_embedder(), conn=conn) == 0
    assert conn.executed == []


def test_main_refuses_to_run_without_a_real_openai_key(monkeypatch, tmp_path):
    monkeypatch.setattr(ix, "REPO_ROOT", tmp_path)  # no .env to load
    monkeypatch.setenv("OPENAI_API_KEY", "<your_openai_key>")
    assert ix.main(["--chunks", str(tmp_path)]) == 2


# ---- companies.json --------------------------------------------------------


def test_build_companies_maps_rows_and_handles_missing_years():
    rows = [("MSFT", "Microsoft Corp.", [2021, 2023]), ("NTAP", "NetApp, Inc.", None)]
    assert ix.build_companies(rows) == [
        {"ticker": "MSFT", "company": "Microsoft Corp.", "years": [2021, 2023]},
        {"ticker": "NTAP", "company": "NetApp, Inc.", "years": []},
    ]


def test_companies_sql_covers_the_whole_table():
    sql = " ".join(ix.COMPANIES_SQL.split())
    assert f"FROM {ix.TABLE}" in sql
    assert "GROUP BY ticker" in sql


def test_write_companies_writes_json_and_leaves_no_temp_file(tmp_path):
    path = tmp_path / "out" / "companies.json"
    companies = [{"ticker": "NTAP", "company": "NetApp, Inc.", "years": [2022]}]

    ix.write_companies(companies, path)

    assert json.loads(path.read_text(encoding="utf-8")) == companies
    assert [p.name for p in path.parent.iterdir()] == ["companies.json"]


def test_write_companies_replaces_previous_file(tmp_path):
    path = tmp_path / "companies.json"
    ix.write_companies([{"ticker": "OLD", "company": "Old Co.", "years": []}], path)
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
needs_db = pytest.mark.skipif(not TEST_DB, reason="set TEST_DATABASE_URL to run against a real pgvector")
DIMS = 3


@pytest.fixture
def db():
    with ix.connect(TEST_DB) as conn:
        with conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {ix.TABLE}")
        conn.commit()
        ix.ensure_schema(conn, DIMS)
        yield conn


def rows(conn):
    with conn.cursor() as cur:
        cur.execute(f"SELECT source_file, chunk_id, content FROM {ix.TABLE} ORDER BY source_file, chunk_id")
        return cur.fetchall()


@needs_db
def test_real_reindex_is_idempotent_and_updates_content(db):
    chunks = [make_chunk(i) for i in range(3)]
    ix.upsert_chunks(chunks, ix.embed_chunks(chunks, embed=fake_embedder(DIMS)), conn=db)
    chunks[0] = make_chunk(0, text="updated")
    ix.upsert_chunks(chunks, ix.embed_chunks(chunks, embed=fake_embedder(DIMS)), conn=db)

    assert [r[2] for r in rows(db)] == ["updated", "chunk 1", "chunk 2"]
    with db.cursor() as cur:
        cur.execute(f"SELECT chunk_id FROM {ix.TABLE} ORDER BY embedding <=> %s LIMIT 1", (ix._to_vector([7.0] * DIMS),))
        assert cur.fetchone() is not None


@needs_db
def test_real_reindex_with_fewer_chunks_leaves_no_leftovers(db):
    first = [make_chunk(i, page=30 + i) for i in range(4)] + [msft_chunk(0)]
    ix.upsert_chunks(first, ix.embed_chunks(first, embed=fake_embedder(DIMS)), conn=db)

    # New chunking: NTAP now has 2 bigger chunks, with other ids.
    second = [make_chunk(i, page=30 + 2 * i, text=f"big chunk {i}") for i in range(2)]
    ix.upsert_chunks(second, ix.embed_chunks(second, embed=fake_embedder(DIMS)), conn=db)

    assert rows(db) == [
        (MSFT, "msft_2021_p35_c00", "chunk 0"),
        (NTAP, "ntap_2022_p30_c00", "big chunk 0"),
        (NTAP, "ntap_2022_p32_c01", "big chunk 1"),
    ]


@needs_db
def test_real_fulltext_column_finds_words(db):
    chunks = [make_chunk(0, text="Net revenues increased 10% in fiscal 2022"), make_chunk(1, text="Risk factors")]
    ix.upsert_chunks(chunks, ix.embed_chunks(chunks, embed=fake_embedder(DIMS)), conn=db)
    with db.cursor() as cur:
        cur.execute(f"SELECT chunk_id FROM {ix.TABLE} WHERE content_tsv @@ plainto_tsquery('english', 'revenue')")
        assert cur.fetchall() == [("ntap_2022_p35_c00",)]


@needs_db
def test_real_ensure_schema_rejects_another_size(db):
    with pytest.raises(RuntimeError, match="vector\\(3\\)"):
        ix.ensure_schema(db, 1536)
    db.rollback()


@needs_db
def test_real_index_corpus_and_catalog(db, tmp_path):
    write_jsonl(tmp_path / "ntap.jsonl", [make_chunk(0), make_chunk(1, page=36, year=2022)])
    write_jsonl(tmp_path / "msft.jsonl", [msft_chunk(0)])
    out = tmp_path / "companies.json"

    assert ix.index_corpus(tmp_path, DIMS, embed=fake_embedder(DIMS), conn=db, companies_out=out) == 3

    assert json.loads(out.read_text(encoding="utf-8")) == [
        {"ticker": "MSFT", "company": "Microsoft Corp.", "years": [2021]},
        {"ticker": "NTAP", "company": "NetApp, Inc.", "years": [2022]},
    ]


def test_default_batch_is_small_enough_for_the_openai_request_limit():
    # 1,500-word table chunks x 128 per call went over 300,000 tokens; 32 stays well under.
    assert ix.DEFAULT_BATCH_SIZE == 32
