"""
Tests for contract A: the /chat request, its stream events and the OpenAPI spec
(api/app/schemas.py, api/main.py, docs/openapi.json).

    pip install -r api/requirements.txt pytest httpx
    pytest api/tests
"""

import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from fastapi.testclient import TestClient  # noqa: E402

import export_openapi  # noqa: E402
from app.schemas import (  # noqa: E402
    STREAM_EVENTS,
    ChatRequest,
    DoneEvent,
    ErrorEvent,
    Source,
    SourcesEvent,
    TokenEvent,
)
from app.settings import get_settings  # noqa: E402
from main import app  # noqa: E402

SESSION = "3f1c2a9e-7d4b-4e0a-9b51-2c6f8d0e4a17"
SOURCE = {
    "company": "Apple Inc.",
    "ticker": "AAPL",
    "year": 2022,
    "page": 24,
    "source_file": "NASDAQ_AAPL_2022.pdf",
    "score": 0.83,
    "marks": [1],
}


@pytest.fixture
def client():
    # The /chat handler is still a placeholder (API-5): a valid request ends in
    # a 500, which these tests only use to tell it apart from a 422.
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def max_chars(monkeypatch):
    """Set MAX_QUESTION_CHARS for one test, without a local .env getting in the way."""

    def set_limit(limit: int) -> int:
        monkeypatch.setenv("MAX_QUESTION_CHARS", str(limit))
        get_settings.cache_clear()
        return limit

    yield set_limit
    get_settings.cache_clear()


def post_chat(client, body):
    return client.post("/chat", json=body)


def assert_invalid_request(response, field):
    assert response.status_code == 422
    body = response.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == "invalid_request"
    assert field in body["error"]["message"]


# ---- ChatRequest ------------------------------------------------------------


def test_valid_request_is_accepted():
    request = ChatRequest(question="What was Apple's revenue?", session_id=SESSION)
    assert request.question == "What was Apple's revenue?"
    assert request.session_id == SESSION


def test_question_is_stripped():
    assert ChatRequest(question="  Revenue?\n", session_id=SESSION).question == "Revenue?"


def test_filters_are_not_part_of_the_request():
    assert "filters" not in ChatRequest.model_json_schema()["properties"]


@pytest.mark.parametrize("question", ["", "   ", "\n\t"])
def test_empty_question_is_rejected(question):
    with pytest.raises(ValidationError) as exc:
        ChatRequest(question=question, session_id=SESSION)
    assert "question" in str(exc.value)


def test_question_at_the_limit_is_accepted(max_chars):
    limit = max_chars(50)
    assert len(ChatRequest(question="a" * limit, session_id=SESSION).question) == limit


def test_question_over_the_limit_is_rejected(max_chars):
    limit = max_chars(50)
    with pytest.raises(ValidationError) as exc:
        ChatRequest(question="a" * (limit + 1), session_id=SESSION)
    assert f"at most {limit} characters" in str(exc.value)


def test_default_limit_is_4000_characters(max_chars, monkeypatch):
    monkeypatch.delenv("MAX_QUESTION_CHARS", raising=False)
    monkeypatch.setattr("app.settings.ENV_FILE", ROOT / "no-such.env")
    get_settings.cache_clear()
    ChatRequest(question="a" * 4000, session_id=SESSION)
    with pytest.raises(ValidationError):
        ChatRequest(question="a" * 4001, session_id=SESSION)


def test_missing_session_id_is_rejected():
    with pytest.raises(ValidationError) as exc:
        ChatRequest(question="Revenue?")
    assert "session_id" in str(exc.value)


def test_empty_session_id_is_rejected():
    with pytest.raises(ValidationError):
        ChatRequest(question="Revenue?", session_id="")


# ---- POST /chat: invalid requests answer 422 invalid_request ----------------


def test_http_empty_question(client):
    assert_invalid_request(post_chat(client, {"question": "", "session_id": SESSION}), "question")


def test_http_blank_question(client):
    assert_invalid_request(post_chat(client, {"question": "  ", "session_id": SESSION}), "question")


def test_http_question_too_long(client, max_chars):
    limit = max_chars(20)
    response = post_chat(client, {"question": "a" * (limit + 1), "session_id": SESSION})
    assert_invalid_request(response, "question")


def test_http_missing_session_id(client):
    assert_invalid_request(post_chat(client, {"question": "Revenue?"}), "session_id")


def test_http_missing_question(client):
    assert_invalid_request(post_chat(client, {"session_id": SESSION}), "question")


def test_http_body_that_is_not_json(client):
    response = client.post("/chat", content="hello", headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_http_valid_request_passes_validation(client):
    response = post_chat(client, {"question": "Revenue?", "session_id": SESSION})
    assert response.status_code != 422


# ---- Stream events ----------------------------------------------------------


def test_events_are_the_four_of_the_contract_in_wire_order():
    assert list(STREAM_EVENTS) == ["sources", "token", "done", "error"]


def test_source_has_the_contract_fields():
    assert set(Source.model_fields) == {
        "company",
        "ticker",
        "year",
        "page",
        "source_file",
        "score",
        "marks",
    }
    assert Source(**SOURCE).model_dump(mode="json") == SOURCE


def test_source_page_and_score_can_be_null():
    source = Source(company="Cisco Systems, Inc.", ticker="CSCO", year=2020, source_file="x.pdf")
    assert source.page is None and source.score is None


def test_sources_event_data_is_a_list():
    event = SourcesEvent([SOURCE])
    assert json.loads(event.model_dump_json()) == [SOURCE]
    assert SourcesEvent([]).model_dump() == []


def test_token_event():
    assert json.loads(TokenEvent(text="Apple").model_dump_json()) == {"text": "Apple"}


@pytest.mark.parametrize("answer_type", ["grounded", "not_found", "out_of_scope"])
def test_done_event_carries_the_answer_type(answer_type):
    event = DoneEvent(answer_type=answer_type)
    assert json.loads(event.model_dump_json()) == {"answer_type": answer_type}


@pytest.mark.parametrize(
    "fields", [{}, {"answer_type": "maybe"}, {"answer_type": "grounded", "answer": "extra"}]
)
def test_done_event_rejects_anything_else(fields):
    with pytest.raises(ValidationError):
        DoneEvent(**fields)


def test_error_event_codes():
    event = ErrorEvent(code="upstream_timeout", message="Too slow.")
    assert json.loads(event.model_dump_json()) == {"code": "upstream_timeout", "message": "Too slow."}
    with pytest.raises(ValidationError):
        ErrorEvent(code="something_else", message="Unknown code.")


def test_error_codes_match_the_ui():
    from typing import get_args

    sys.path.insert(0, str(ROOT / "ui"))
    import api_client

    codes = set(get_args(ErrorEvent.model_fields["code"].annotation))
    assert codes == set(api_client.ERROR_MESSAGES)


# ---- OpenAPI spec -----------------------------------------------------------


@pytest.fixture(scope="module")
def spec():
    return TestClient(app).get("/openapi.json").json()


def test_models_appear_in_the_spec(spec):
    schemas = spec["components"]["schemas"]
    for name in (
        "ChatRequest",
        "Source",
        "SourcesEvent",
        "TokenEvent",
        "DoneEvent",
        "ErrorEvent",
        "ErrorResponse",
    ):
        assert name in schemas, name


def test_spec_request_body_and_required_fields(spec):
    post = spec["paths"]["/chat"]["post"]
    body = post["requestBody"]["content"]["application/json"]["schema"]
    assert body == {"$ref": "#/components/schemas/ChatRequest"}
    assert spec["components"]["schemas"]["ChatRequest"]["required"] == ["question", "session_id"]
    assert "filters" not in spec["components"]["schemas"]["ChatRequest"]["properties"]
    assert "ChatFilters" not in spec["components"]["schemas"]


def test_spec_chat_streams_events(spec):
    ok = spec["paths"]["/chat"]["post"]["responses"]["200"]["content"]
    assert list(ok) == ["text/event-stream"]
    events = ok["text/event-stream"]["schema"]["x-sse-events"]
    assert list(events) == ["sources", "token", "done", "error"]
    for ref in events.values():
        assert ref["$ref"].removeprefix("#/components/schemas/") in spec["components"]["schemas"]


def test_spec_422_is_the_error_body(spec):
    bad = spec["paths"]["/chat"]["post"]["responses"]["422"]["content"]
    assert bad == {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}}
    assert "HTTPValidationError" not in spec["components"]["schemas"]


@pytest.mark.parametrize("status", ["500", "502", "503", "504"])
def test_spec_5xx_are_the_error_body(spec, status):
    response = spec["paths"]["/chat"]["post"]["responses"][status]
    assert response["content"] == {
        "application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}
    }


def test_every_ref_resolves(spec):
    refs = []

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                refs.append(node["$ref"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(spec)
    assert refs
    for ref in refs:
        assert ref.removeprefix("#/components/schemas/") in spec["components"]["schemas"], ref


def test_docs_page_is_served(client):
    assert client.get("/docs").status_code == 200


def test_committed_spec_is_up_to_date(spec):
    committed = export_openapi.OUTPUT.read_text(encoding="utf-8")
    assert committed == export_openapi.render(spec), (
        "docs/openapi.json is out of date: run python scripts/export_openapi.py"
    )
