"""
Tests for the Streamlit UI (no API or network needed).

    pip install -r ui/requirements.txt pytest
    pytest tests/test_ui.py
"""

import json
import sys
from pathlib import Path

import httpx
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "ui"
GOLDEN = ROOT / "notebooks" / "golden_questions_ntap_2022.json"
sys.path.insert(0, str(UI_DIR))

import api_client  # noqa: E402
import mock_api  # noqa: E402

APP = str(UI_DIR / "app.py")


def fake_post(status=200, json=None, content=None, error=None):
    def post(url, **kwargs):
        if error:
            raise error
        request = httpx.Request("POST", url)
        if content is not None:
            return httpx.Response(status, content=content, request=request)
        return httpx.Response(status, json=json, request=request)

    return post


def test_ask_sends_the_contract_and_parses_sources(monkeypatch):
    seen = {}

    def post(url, **kwargs):
        seen.update(url=url, body=kwargs["json"])
        body = {"answer": "42", "sources": [{"ticker": "NTAP", "page": 55}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(api_client.httpx, "post", post)

    result = api_client.ask("question?", "abc", "http://api:8000/")

    assert seen == {
        "url": "http://api:8000/chat",
        "body": {"question": "question?", "session_id": "abc"},
    }
    assert result.answer == "42"
    assert result.sources == ({"ticker": "NTAP", "page": 55},)


@pytest.mark.parametrize(
    "post, expected",
    [
        (fake_post(error=httpx.ConnectError("refused")), "Cannot reach the API"),
        (fake_post(error=httpx.ReadTimeout("slow")), "took too long"),
        (fake_post(status=500, json={}), "HTTP 500"),
        (fake_post(content=b"<html>"), "not valid JSON"),
        (fake_post(json={"sources": []}), "does not contain an answer"),
        (fake_post(json={"answer": "a", "sources": ["x"]}), "invalid list of sources"),
    ],
)
def test_ask_explains_every_failure(monkeypatch, post, expected):
    monkeypatch.setattr(api_client.httpx, "post", post)

    with pytest.raises(api_client.ChatError, match=expected):
        api_client.ask("question?", "abc", "http://api:8000")


def test_demo_mode_labels_answers_and_only_cites_known_examples():
    known = mock_api.ask(mock_api.EXAMPLE_QUESTIONS[0])
    unknown = mock_api.ask("What about another company?")

    assert known.answer.startswith(mock_api.DEMO_LABEL) and known.sources
    assert unknown.answer.startswith(mock_api.DEMO_LABEL) and not unknown.sources


def test_demo_examples_match_the_golden_questions():
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))

    assert list(mock_api.EXAMPLE_QUESTIONS) == [q["question"] for q in golden["questions"]]
    for question, expected in zip(mock_api.EXAMPLE_QUESTIONS, golden["questions"]):
        cited = {source["page"] for source in mock_api.ask(question).sources}
        assert cited <= {evidence["page"] for evidence in expected["evidence"]}


def test_example_button_shows_answer_sources_and_escaped_dollars(monkeypatch):
    monkeypatch.setenv("UI_MOCK", "true")
    app = AppTest.from_file(APP, default_timeout=30).run()

    app.button(key="example_1").click().run()

    assert not app.exception
    assert [m.name for m in app.chat_message] == ["user", "assistant"]
    assert "\\$6,318 million" in app.chat_message[1].markdown[0].value
    assert app.expander[0].label == "Sources (2)"


def test_unreachable_api_shows_an_error_instead_of_crashing(monkeypatch):
    monkeypatch.setenv("UI_MOCK", "false")
    monkeypatch.setenv("API_URL", "http://127.0.0.1:1")
    app = AppTest.from_file(APP, default_timeout=30).run()

    app.chat_input[0].set_value("What were NetApp's revenues?").run()

    assert not app.exception
    assert "Cannot reach the API" in app.chat_message[1].error[0].value


def test_new_conversation_clears_the_history(monkeypatch):
    monkeypatch.setenv("UI_MOCK", "true")
    app = AppTest.from_file(APP, default_timeout=30).run()
    app.button(key="example_1").click().run()
    first_session = app.session_state["session_id"]

    app.sidebar.button[0].click().run()

    assert app.session_state["messages"] == []
    assert app.session_state["session_id"] != first_session
