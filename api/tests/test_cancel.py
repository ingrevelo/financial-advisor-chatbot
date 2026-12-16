"""
Tests for POST /sessions/{id}/cancel (API-11).

    pytest api/tests/test_cancel.py
"""

import asyncio

import httpx
import pytest

from app.pipeline import Sources, Token
from app.router import _generations
from main import app


class Endless:
    """Writes one token and then waits for OpenAI forever; records how it ended."""

    def __init__(self, first=(Sources(sources=()), Token("Hi"))):
        self.first, self.started, self.cancelled = first, 0, 0

    async def stream_answer(self, question, history, filters=None):
        self.started += 1
        try:
            for event in self.first:
                yield event
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise


def ask(client, session_id):
    return asyncio.create_task(
        client.post("/chat", json={"question": "Revenue?", "session_id": session_id})
    )


def run(monkeypatch, pipeline, scenario):
    monkeypatch.setattr(app.state, "pipeline", pipeline, raising=False)

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            async with asyncio.timeout(5):
                await scenario(client)

    asyncio.run(main())


async def until(condition):
    while not condition():
        await asyncio.sleep(0.01)


def test_cancel_stops_the_generation_and_closes_the_stream(monkeypatch):
    pipeline = Endless()

    async def scenario(client):
        answer = ask(client, "abc")
        await until(lambda: pipeline.started)
        assert (await client.post("/sessions/abc/cancel")).status_code == 204
        response = await answer
        assert 'data: {"text":"Hi"}' in response.text
        assert "event: done" not in response.text and "event: error" not in response.text
        assert pipeline.cancelled == 1 and not _generations

    run(monkeypatch, pipeline, scenario)


def test_cancel_before_the_first_event_is_not_an_error(monkeypatch):
    pipeline = Endless(first=())

    async def scenario(client):
        answer = ask(client, "abc")
        await until(lambda: pipeline.started)
        await client.post("/sessions/abc/cancel")
        response = await answer
        assert response.status_code == 200 and response.text == ": cancelled\n\n"

    run(monkeypatch, pipeline, scenario)


def test_cancel_works_with_a_slash_in_the_session_id(monkeypatch):
    pipeline = Endless()

    async def scenario(client):
        answer = ask(client, "a/b")
        await until(lambda: pipeline.started)
        await client.post("/sessions/a%2Fb/cancel")
        await answer
        assert pipeline.cancelled == 1

    run(monkeypatch, pipeline, scenario)


def test_cancel_leaves_other_conversations_running(monkeypatch):
    pipeline = Endless()

    async def scenario(client):
        mine, other = ask(client, "mine"), ask(client, "other")
        await until(lambda: pipeline.started == 2)
        await client.post("/sessions/mine/cancel")
        await mine
        assert pipeline.cancelled == 1 and not other.done()
        await client.post("/sessions/other/cancel")
        await other

    run(monkeypatch, pipeline, scenario)


@pytest.mark.parametrize("session_id", ["unknown", "a%2Fb"])
def test_cancel_with_nothing_running_is_a_204(monkeypatch, session_id):
    async def scenario(client):
        assert (await client.post(f"/sessions/{session_id}/cancel")).status_code == 204

    run(monkeypatch, Endless(), scenario)
