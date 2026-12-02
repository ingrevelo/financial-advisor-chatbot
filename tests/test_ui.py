"""
Tests for the Chainlit UI (no API or network needed).

    pip install -r ui/requirements.txt pytest
    pytest tests/test_ui.py
"""

import json
import os
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "ui"
GOLDEN = ROOT / "notebooks" / "golden_questions_ntap_2022.json"
sys.path.insert(0, str(UI_DIR))
os.environ.setdefault("CHAINLIT_APP_ROOT", str(UI_DIR))  # keep Chainlit from writing files in the cwd

import api_client  # noqa: E402
import app  # noqa: E402
import mock_api  # noqa: E402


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


SOURCES = (
    {"company": "NetApp, Inc.", "ticker": "NTAP", "year": 2022, "page": 35, "source_file": "NASDAQ_NTAP_2022.pdf"},
    {"company": "NetApp, Inc.", "ticker": "NTAP", "year": 2022, "page": 55, "source_file": "NASDAQ_NTAP_2022.pdf"},
    {"company": "NetApp, Inc.", "ticker": "NTAP", "year": 2022, "page": 55, "source_file": "NASDAQ_NTAP_2022.pdf"},
)


def test_sources_become_one_table_without_repeated_pages():
    name, content = app.sources_table(SOURCES)

    assert name == "Sources (2)"
    lines = content.splitlines()
    assert lines[0] == "| Company | Year | Page | File |"
    assert lines[2:] == [
        "| NetApp, Inc. | 2022 | 35 | NASDAQ_NTAP_2022.pdf |",
        "| NetApp, Inc. | 2022 | 55 | NASDAQ_NTAP_2022.pdf |",
    ]


def test_answer_writes_the_sources_name_so_chainlit_links_it():
    name, _ = app.sources_table(SOURCES)

    assert app.answer_with_sources("The answer.", name) == "The answer.\n\nSources (2)"
    assert app.sources_table(()) is None
    assert app.answer_with_sources("The answer.", None) == "The answer."


def test_starters_are_the_golden_questions_in_order():
    assert len(app.STARTER_LABELS) == len(mock_api.EXAMPLE_QUESTIONS)
    assert all(label for label in app.STARTER_LABELS)


def test_theme_files_are_consistent():
    config = (UI_DIR / ".chainlit" / "config.toml").read_text(encoding="utf-8")
    theme = json.loads((UI_DIR / "public" / "theme.json").read_text(encoding="utf-8"))
    css = (UI_DIR / "public" / "custom.css").read_text(encoding="utf-8")

    assert 'custom_css = "/public/custom.css"' in config
    assert set(theme["variables"]) == {"light", "dark"}
    assert all("Montserrat" in url for url in theme["custom_fonts"][:1])
    for color in ("#4e4187", "#3083dc", "#f8ffe5", "#7dde92", "#2ebfa5"):
        assert color in css.lower()
    for logo in ("logo_light.svg", "logo_dark.svg", "favicon.svg"):
        assert (UI_DIR / "public" / logo).exists()
