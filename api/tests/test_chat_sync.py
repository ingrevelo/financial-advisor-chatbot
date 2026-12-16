"""
Tests for POST /chat/sync (API-6): the answer of /chat as one JSON body.

    pytest api/tests/test_chat_sync.py
"""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.pipeline import Sources, Token
from main import app
from test_chat_stream import parse


@pytest.fixture(autouse=True)
def fast_mock(monkeypatch):
    monkeypatch.setattr("app.mock_pipeline.DELAY_S", 0)


def post(path: str, payload: dict):
    with TestClient(app) as client:
        return client.post(path, json=payload)


def ask(question: str) -> dict:
    return {"question": question, "session_id": "abc"}


def test_returns_the_same_answer_and_sources_as_chat():
    events = parse(post("/chat", ask("Revenue?")).text)
    response = post("/chat/sync", ask("Revenue?"))
    assert response.status_code == 200
    assert response.json() == {
        "answer": "".join(data["text"] for name, data in events if name == "token"),
        "sources": events[0][1],
    }


@pytest.mark.parametrize(
    "payload",
    [
        ask(""),
        {"question": "Revenue?"},
        ask("Revenue? mock:llm_error"),
    ],
)
def test_errors_are_those_of_chat(payload):
    chat, sync = post("/chat", payload), post("/chat/sync", payload)
    assert (sync.status_code, sync.json()) == (chat.status_code, chat.json())


def test_midstream_error_is_an_http_error_without_a_partial_answer():
    response = post("/chat/sync", ask("Revenue? mock:llm_error:midstream"))
    assert response.status_code == 502
    assert set(response.json()) == {"error"}
    assert response.json()["error"]["code"] == "llm_error"


def test_slow_answer_is_an_upstream_timeout(monkeypatch):
    monkeypatch.setattr("app.mock_pipeline.DELAY_S", 3600)
    monkeypatch.setattr("app.router.get_settings", lambda: SimpleNamespace(request_timeout_s=0))
    response = post("/chat/sync", ask("Revenue?"))
    assert response.status_code == 504
    assert response.json()["error"]["code"] == "upstream_timeout"


@pytest.mark.parametrize("events", [(), (Sources(()), Token("Total "))], ids=["empty", "no_done"])
def test_incomplete_answer_is_an_internal_error(monkeypatch, events):
    class Incomplete:
        async def stream_answer(self, *args):
            for event in events:
                yield event

        async def aclose(self):
            pass

    monkeypatch.setattr("main.build_pipeline", lambda settings: Incomplete())
    response = post("/chat/sync", ask("Revenue?"))
    assert response.status_code == 500
    assert set(response.json()) == {"error"}
    assert response.json()["error"]["code"] == "internal_error"


def test_pipeline_unavailable_is_a_503(monkeypatch):
    monkeypatch.setenv("PIPELINE_MODE", "real")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    from app.settings import get_settings

    get_settings.cache_clear()
    try:
        response = post("/chat/sync", ask("Revenue?"))
    finally:
        get_settings.cache_clear()
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "pipeline_unavailable"
