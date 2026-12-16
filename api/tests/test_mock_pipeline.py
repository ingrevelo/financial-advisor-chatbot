"""
Tests for the mock pipeline (api/app/mock_pipeline.py), seen through the same
entry point the API uses: build_pipeline(settings).stream_answer().

    pip install -r api/requirements.txt pytest
    pytest api/tests/test_mock_pipeline.py
"""

import asyncio
import inspect

import pytest

from app.pipeline import Done, RAG_ERROR_CODES, RagError, RagPipeline, Sources, Token, build_pipeline
from app.rag.conformance import collect_events, validate_event_stream
from app.settings import Settings


@pytest.fixture
def pipeline(monkeypatch):
    monkeypatch.setattr("app.mock_pipeline.DELAY_S", 0)
    settings = Settings(
        _env_file=None, database_url="postgresql://user:pass@db:5432/app", pipeline_mode="mock"
    )
    return build_pipeline(settings)


def run(pipeline, question):
    """The events received and the exception that ended the stream, if any."""

    async def drain():
        events = []
        try:
            async for event in pipeline.stream_answer(question, ()):
                events.append(event)
        except Exception as error:
            return events, error
        return events, None

    return asyncio.run(drain())


def test_mock_streams_sample_sources_and_then_tokens(pipeline):
    events = asyncio.run(collect_events(pipeline, "What were Apple's net sales?"))
    validate_event_stream(events)
    sources, *tokens, done = events
    assert sources.sources and all(source.score is None for source in sources.sources)
    assert len(tokens) > 1
    assert "$394,328 million" in "".join(token.text for token in tokens)
    assert done.answer_type == "grounded"


def test_mock_waits_between_events(pipeline, monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr("app.mock_pipeline.DELAY_S", 0.05)
    monkeypatch.setattr("asyncio.sleep", fake_sleep)
    events = asyncio.run(collect_events(pipeline, "Revenue?"))
    assert waits == [0.05] * len(events)


def test_mock_has_the_signature_of_the_contract(pipeline):
    assert isinstance(pipeline, RagPipeline)
    assert inspect.signature(type(pipeline).stream_answer) == inspect.signature(
        RagPipeline.stream_answer
    )
    asyncio.run(pipeline.aclose())


@pytest.mark.parametrize("answer_type", ["out_of_scope", "not_found"])
def test_mock_simulates_each_refusal(pipeline, answer_type):
    events = asyncio.run(collect_events(pipeline, f"Revenue? mock:{answer_type}"))
    validate_event_stream(events)
    sources, token, done = events
    assert sources.sources == ()
    assert token.text
    assert done.answer_type == answer_type


@pytest.mark.parametrize("code", RAG_ERROR_CODES)
def test_mock_simulates_each_error_before_the_first_event(pipeline, code):
    events, error = run(pipeline, f"Revenue? mock:{code}")
    assert events == []
    assert isinstance(error, RagError) and error.code == code


@pytest.mark.parametrize("code", (*RAG_ERROR_CODES, "internal_error"))
def test_mock_simulates_each_error_halfway_through_the_answer(pipeline, code):
    events, error = run(pipeline, f"mock:{code}:midstream")
    assert [type(event) for event in events] == [Sources, Token]
    expected = RuntimeError if code == "internal_error" else RagError
    assert type(error) is expected and code in str(error)


def test_mock_simulates_an_unexpected_failure(pipeline):
    """Contract A's internal_error: any exception that is not a RagError."""
    events, error = run(pipeline, "mock:internal_error")
    assert events == []
    assert isinstance(error, RuntimeError)


@pytest.mark.parametrize(
    "question",
    (
        "mock:llm_errorXYZ",
        "mock:llm_error:midstream_extra",
        "mock:llm_error:midstream and more text",
        "mock:not_a_real_error",
    ),
)
def test_mock_marker_must_end_the_question(pipeline, question):
    events, error = run(pipeline, question)
    assert [type(event) for event in events] == [Sources, Token, Token, Token, Token, Done]
    assert error is None
