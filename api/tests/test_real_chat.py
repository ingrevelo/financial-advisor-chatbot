"""
/chat and /chat/sync with PIPELINE_MODE=real (ING-7). OpenAI is always faked:
no network calls and no API key needed.

    pytest api/tests/test_real_chat.py

The last test also uses a real pgvector as a small test index. It runs only
when TEST_DATABASE_URL is set, and it DROPS rag.chunks: use a throwaway
database, as in test_retriever_pg.py.
"""

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.history import ChatHistory
from app.rag import RetrievedChunk
from app.rag.refusals import NOT_FOUND_EN, OUT_OF_SCOPE_EN
from app.settings import get_settings
from main import app

TEST_DB = os.environ.get("TEST_DATABASE_URL")
CHUNK = RetrievedChunk(
    content="Net revenues were $6.3 billion in fiscal 2022.",
    company="NetApp, Inc.",
    ticker="NTAP",
    year=2022,
    source_file="NASDAQ_NTAP_2022.pdf",
    page=30,
    score=0.9,
)


class FakeRetriever:
    async def retrieve(self, question, filters, keywords=None):
        return [CHUNK]

    async def aclose(self):
        pass


class FakeOpenAI:
    """Stands in for `AsyncOpenAI()`: streams `FakeOpenAI.reply` and embeds as [1, 0, 0]."""

    reply = ""

    def __init__(self, **kwargs):
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._complete))
        self.embeddings = SimpleNamespace(create=self._embed)

    async def _complete(self, **kwargs):
        return FakeStream(FakeOpenAI.reply)

    async def _embed(self, **kwargs):
        return SimpleNamespace(data=[SimpleNamespace(embedding=[1.0, 0.0, 0.0])])

    async def close(self):
        pass


class FakeStream:
    def __init__(self, text):
        self.text = text

    async def __aiter__(self):
        for word in self.text.split(" "):
            delta = SimpleNamespace(content=word + " ")
            yield SimpleNamespace(choices=[SimpleNamespace(delta=delta)])

    async def close(self):
        pass


@pytest.fixture
def real_mode(monkeypatch):
    monkeypatch.setenv("PIPELINE_MODE", "real")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr("app.pipeline.openai.AsyncOpenAI", FakeOpenAI)

    async def memory_history(database_url, max_turns):
        return ChatHistory(max_turns)

    monkeypatch.setattr("main.open_pg_history", memory_history)  # no database in these tests
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


@pytest.fixture
def fake_index(real_mode):
    async def build(settings):
        return FakeRetriever()

    real_mode.setattr("app.pipeline.build_retriever", build)


def reply_with(text):
    FakeOpenAI.reply = text


def events_of(response):
    events = []
    for block in response.text.strip().split("\n\n"):
        name, data = block.split("\n")
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def ask(client, path, question):
    return client.post(path, json={"question": question, "session_id": "abc"})


def test_a_grounded_question_streams_the_answer_with_its_source(fake_index):
    reply_with("ANSWER_TYPE: grounded\n\nNet revenues were $6.3 billion [1].")

    with TestClient(app) as client:
        response = ask(client, "/chat", "What were NetApp's net revenues in 2022?")

    assert response.status_code == 200
    events = events_of(response)
    assert events[0] == (
        "sources",
        [{"company": "NetApp, Inc.", "ticker": "NTAP", "year": 2022, "page": 30,
          "source_file": "NASDAQ_NTAP_2022.pdf", "score": 0.9}],
    )
    assert "".join(d["text"] for n, d in events if n == "token").strip() == (
        "Net revenues were $6.3 billion [1]."
    )
    assert events[-1] == ("done", {"answer_type": "grounded"})


def test_an_off_topic_question_is_refused_without_sources(fake_index):
    reply_with("ANSWER_TYPE: out_of_scope\n\nI only answer about annual reports.")

    with TestClient(app) as client:
        response = ask(client, "/chat/sync", "Write me a poem about the sea.")

    assert response.status_code == 200
    assert response.json() == {
        "answer": OUT_OF_SCOPE_EN.format(min_year=2016, max_year=2022),
        "sources": [],
    }


def test_a_downgraded_answer_has_no_sources_in_chat_sync(fake_index):
    # The second citation points to no passage: the answer ends as not_found
    # after the sources were sent, and the consumer must discard them (I4).
    reply_with("ANSWER_TYPE: grounded\n\nRevenue [1]. Margin [9].")

    with TestClient(app) as client:
        response = ask(client, "/chat/sync", "What were NetApp's net revenues?")

    assert response.json()["sources"] == []


def test_an_uncited_answer_is_replaced_in_chat(fake_index):
    reply_with("ANSWER_TYPE: grounded\n\nNet revenues were $6.3 billion.")

    with TestClient(app) as client:
        response = ask(client, "/chat", "What were NetApp's net revenues?")

    assert events_of(response) == [
        ("sources", []),
        ("token", {"text": NOT_FOUND_EN}),
        ("done", {"answer_type": "not_found"}),
    ]


@pytest.mark.skipif(not TEST_DB, reason="set TEST_DATABASE_URL to run against a real pgvector")
def test_chat_answers_from_a_test_index(real_mode):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    import index_documents as ix

    row = {
        "chunk_id": "ntap_rev", "text": CHUNK.content, "page": 30, "is_table": False,
        "is_ocr": False, "company": CHUNK.company, "ticker": "NTAP", "year": 2022,
        "source_file": CHUNK.source_file,
    }
    with ix.connect(TEST_DB) as conn:
        with conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {ix.TABLE}")
        conn.commit()
        ix.ensure_schema(conn, 3)
        ix.upsert_chunks([row], [[1.0, 0.0, 0.0]], conn=conn)
    real_mode.setenv("DATABASE_URL", TEST_DB)
    real_mode.setenv("OPENAI_EMBEDDING_DIMENSIONS", "3")
    get_settings.cache_clear()
    reply_with("ANSWER_TYPE: grounded\n\nNet revenues were $6.3 billion [1].")
    # psycopg's async mode cannot use Windows' default ProactorEventLoop.
    options = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}

    with TestClient(app, backend_options=options) as client:
        response = ask(client, "/chat/sync", "What were NetApp's net revenues in 2022?")

    assert response.status_code == 200
    assert response.json()["answer"].strip() == "Net revenues were $6.3 billion [1]."
    [source] = response.json()["sources"]
    assert (source["ticker"], source["page"]) == ("NTAP", 30)
