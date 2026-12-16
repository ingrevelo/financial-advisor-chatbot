"""
Tests for POST /chat's stream (API-5, api/app/router.py), against the mock
pipeline and a few stub pipelines.

    pytest api/tests/test_chat_stream.py
"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app.pipeline import Done, RagError, Sources, Token
from app.router import _generations, start_generation
from app.schemas import STREAM_EVENTS, ChatRequest
from main import app


@pytest.fixture(autouse=True)
def fast_mock(monkeypatch):
    monkeypatch.setattr("app.mock_pipeline.DELAY_S", 0)


def parse(text: str) -> list[tuple[str, object]]:
    """The (event name, decoded data) pairs of an SSE body."""
    events = []
    for block in text.strip().split("\n\n"):
        name, data = block.split("\n")
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def post(question: str):
    with TestClient(app) as client:
        return client.post("/chat", json={"question": question, "session_id": "abc"})


def body(question: str = "Revenue?") -> ChatRequest:
    return ChatRequest(question=question, session_id="abc")


def collect(pipeline, timeout_s: int = 5):
    """Drain start_generation: the SSE events, and the error that ended it if any."""

    async def run():
        out = []
        try:
            async for event in start_generation(pipeline, body(), timeout_s):
                out.append(event)
        except RagError as error:
            return out, error
        return out, None

    return asyncio.run(run())


class Hangs:
    async def stream_answer(self, question, history, filters=None):
        yield Sources(sources=())
        await asyncio.sleep(3600)


def test_events_come_in_order_and_match_the_contract():
    response = post("Revenue?")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse(response.text)
    names = [name for name, _ in events]
    assert names[0] == "sources" and names[-1] == "done"
    assert set(names[1:-1]) == {"token"} and len(names) > 2
    for name, data in events:
        STREAM_EVENTS[name].model_validate(data)
    assert events[-1][1] == {"answer_type": "grounded"}


def test_error_before_the_first_event_is_an_http_error():
    response = post("Revenue? mock:llm_error")
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "llm_error"


def test_error_midstream_ends_with_an_error_event():
    response = post("Revenue? mock:llm_error:midstream")
    assert response.status_code == 200
    events = parse(response.text)
    assert [n for n, _ in events] == ["sources", "token", "error"]
    assert events[-1][1]["code"] == "llm_error"


def test_timeout_midstream_ends_with_upstream_timeout():
    out, error = collect(Hangs(), timeout_s=1)
    assert out[0].startswith("event: sources")
    assert error.code == "upstream_timeout"
    assert "1 seconds" in error.message


def test_generation_finishes_when_nobody_reads_it():
    finished = asyncio.Event()

    class Answers:
        async def stream_answer(self, question, history, filters=None):
            yield Sources(sources=())
            await asyncio.sleep(0.01)
            yield Token("Hi")
            yield Done("grounded")
            finished.set()

    async def run():
        events = start_generation(Answers(), body(), 5)  # the client never reads it
        await asyncio.wait_for(finished.wait(), 2)
        await asyncio.sleep(0)  # let the task close
        return [e async for e in events]  # everything was kept for a reader

    out = asyncio.run(run())
    assert out[-1].startswith("event: done")
    assert not _generations


def test_pipeline_unavailable_is_a_503(monkeypatch):
    monkeypatch.setenv("PIPELINE_MODE", "real")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    from app.settings import get_settings

    get_settings.cache_clear()
    try:
        response = post("Revenue?")
    finally:
        get_settings.cache_clear()
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "pipeline_unavailable"
