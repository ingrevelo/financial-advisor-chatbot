"""
Tests for the API's error format (API-3, api/app/errors.py).

Every error leaves the API as {"error": {"code", "message"}}: before the stream
starts, as an HTTP response with the code's status; once it has started, as an
`event: error` with the same body. These tests use a small app of their own,
with routes that fail on purpose, so they do not depend on /chat's stream (API-5).

    pytest api/tests/test_errors.py
"""

import json
from collections.abc import AsyncIterator
from typing import get_args

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.errors import STATUS_BY_CODE, register_error_handlers, sse_error, stream_events
from app.pipeline import RAG_ERROR_CODES, RagError
from app.schemas import ErrorCode
from main import app as main_app

SECRET = "db password is hunter2"  # must never reach the client

EXPECTED_STATUS = {
    "invalid_request": 422,
    "pipeline_unavailable": 503,
    "upstream_rate_limited": 503,
    "llm_error": 502,
    "retrieval_error": 502,
    "upstream_timeout": 504,
    "internal_error": 500,
}


async def events_then_fail(error: Exception) -> AsyncIterator[str]:
    """A stream that sends one event and then fails."""
    yield "event: sources\ndata: []\n\n"
    raise error


async def fail_at_once(error: Exception) -> AsyncIterator[str]:
    """A stream that fails before its first event."""
    raise error
    yield  # pragma: no cover  (makes this an async generator)


async def empty_events() -> AsyncIterator[str]:
    """A stream that finishes without producing an event."""
    return
    yield  # pragma: no cover  (makes this an async generator)


async def complete_stream() -> AsyncIterator[str]:
    yield "event: sources\ndata: []\n\n"
    yield 'event: token\ndata: {"text": "Hi"}\n\n'
    yield "event: done\ndata: {}\n\n"


def build_app() -> FastAPI:
    test_app = FastAPI()
    register_error_handlers(test_app)

    @test_app.get("/rag-error/{code}")
    async def rag_error(code: str):
        raise RagError(code, f"{code} happened")

    @test_app.get("/crash")
    async def crash():
        raise RuntimeError(SECRET)

    @test_app.get("/http-error/{status_code}")
    async def http_error(status_code: int):
        raise HTTPException(status_code=status_code, detail=SECRET)

    @test_app.get("/stream/fails-before/{code}")
    async def stream_fails_before(code: str):
        error = RuntimeError(SECRET) if code == "internal_error" else RagError(code, f"{code} happened")
        return await stream_events(fail_at_once(error))

    @test_app.get("/stream/fails-after/{code}")
    async def stream_fails_after(code: str):
        error = RuntimeError(SECRET) if code == "internal_error" else RagError(code, f"{code} happened")
        return await stream_events(events_then_fail(error))

    @test_app.get("/stream/empty")
    async def stream_empty():
        return await stream_events(empty_events())

    @test_app.get("/stream/ok")
    async def stream_ok():
        return await stream_events(complete_stream())

    return test_app


@pytest.fixture
def client():
    # raise_server_exceptions=False: the client gets what a real client would,
    # instead of the test seeing the exception re-raised.
    return TestClient(build_app(), raise_server_exceptions=False)


def assert_error_body(response, status: int, code: str) -> dict:
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["code"] == code
    assert body["error"]["message"]
    return body["error"]


def parse_sse(text: str) -> list[tuple[str, dict]]:
    """The (event, data) pairs of an SSE body."""
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


# ---- The table of codes ------------------------------------------------------


def test_every_code_has_a_status():
    assert STATUS_BY_CODE == EXPECTED_STATUS
    assert set(STATUS_BY_CODE) == set(get_args(ErrorCode))


# ---- Before the stream: an HTTP response with the code's status --------------


@pytest.mark.parametrize("code", RAG_ERROR_CODES)
def test_rag_error_answers_with_its_status_and_code(client, code):
    error = assert_error_body(client.get(f"/rag-error/{code}"), EXPECTED_STATUS[code], code)
    assert error["message"] == f"{code} happened"


def test_unexpected_exception_is_internal_error_without_details(client):
    response = client.get("/crash")
    error = assert_error_body(response, 500, "internal_error")
    assert SECRET not in response.text
    assert "Traceback" not in response.text
    assert "RuntimeError" not in error["message"]


def test_invalid_request_keeps_its_handler():
    test_app = build_app()

    @test_app.post("/needs-body")
    async def needs_body(payload: dict):
        return payload

    response = TestClient(test_app).post("/needs-body", content="not json")
    assert_error_body(response, 422, "invalid_request")


def test_unknown_route_is_404_in_the_error_format(client):
    assert_error_body(client.get("/no-such-route"), 404, "invalid_request")


def test_wrong_method_is_405_in_the_error_format(client):
    assert_error_body(client.post("/crash"), 405, "invalid_request")


@pytest.mark.parametrize(
    ("status_code", "expected_status", "expected_code", "expected_message"),
    [
        (500, 500, "internal_error", "Something failed inside the API."),
        (503, 500, "internal_error", "Something failed inside the API."),
        (400, 400, "invalid_request", SECRET),
    ],
)
def test_http_exception_response_does_not_expose_5xx_details(
    client, status_code, expected_status, expected_code, expected_message
):
    response = client.get(f"/http-error/{status_code}")
    error = assert_error_body(response, expected_status, expected_code)
    assert error["message"] == expected_message
    if status_code >= 500:
        assert SECRET not in response.text


@pytest.mark.parametrize("code", [*RAG_ERROR_CODES, "internal_error"])
def test_stream_that_fails_before_its_first_event_answers_with_a_status(client, code):
    response = client.get(f"/stream/fails-before/{code}")
    assert_error_body(response, EXPECTED_STATUS[code], code)
    assert SECRET not in response.text


# ---- After the stream started: an `event: error` -----------------------------


def test_complete_stream_is_untouched(client):
    response = client.get("/stream/ok")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert [name for name, _ in parse_sse(response.text)] == ["sources", "token", "done"]


def test_empty_stream_returns_internal_error_before_stream_starts(client):
    response = client.get("/stream/empty")
    error = assert_error_body(response, 500, "internal_error")
    assert error["message"] == "Something failed inside the API."


@pytest.mark.parametrize("code", [*RAG_ERROR_CODES, "internal_error"])
def test_stream_that_fails_midway_ends_with_an_error_event(client, code):
    response = client.get(f"/stream/fails-after/{code}")
    assert response.status_code == 200
    events = parse_sse(response.text)
    assert [name for name, _ in events] == ["sources", "error"]
    _, data = events[-1]
    assert set(data) == {"code", "message"}
    assert data["code"] == code
    assert SECRET not in response.text
    assert "Traceback" not in response.text


def test_sse_error_is_one_error_event():
    text = sse_error("upstream_timeout", "Too slow.")
    assert text.endswith("\n\n")
    assert parse_sse(text) == [("error", {"code": "upstream_timeout", "message": "Too slow."})]


# ---- The real app ------------------------------------------------------------


def test_chat_placeholder_answers_internal_error_as_json():
    # /chat still raises NotImplementedError (API-5): it must not leak it.
    client = TestClient(main_app, raise_server_exceptions=False)
    response = client.post("/chat", json={"question": "Revenue?", "session_id": "abc"})
    assert_error_body(response, 500, "internal_error")
    assert "NotImplementedError" not in response.text


def test_main_app_unknown_route_is_in_the_error_format():
    response = TestClient(main_app).get("/no-such-route")
    assert_error_body(response, 404, "invalid_request")
