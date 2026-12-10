"""
Tests for the Chainlit UI (no API or network needed).

    pip install -r ui/requirements.txt pytest
    pytest tests/test_ui.py
"""

import importlib.util
import json
import os
import re
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "ui"
EVAL_DIR = ROOT / "tests" / "eval"
os.environ.setdefault("CHAINLIT_APP_ROOT", str(UI_DIR))  # keep Chainlit from writing files in the cwd


def _load_ui_module(name, filename):
    """Import a file from ui/ under an explicit module name.

    ui/ is a flat folder of modules (app.py, api_client.py, mock_api.py) and the
    API is an app/ package, so both expose the bare name "app". Putting ui/ on
    sys.path and doing `import app` lets whichever suite a shared pytest run
    collects first win that name: with the api tests first (api/ sorts before
    tests/), `import app` returns the api package and every app.* lookup here
    raises AttributeError. Loading each file by path, without touching sys.path,
    keeps these tests independent of collection order and stops them from
    shadowing the api package's "app".
    """
    spec = importlib.util.spec_from_file_location(name, UI_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # register first so the UI modules can import each other by name
    spec.loader.exec_module(module)
    return module


# api_client first (mock_api and app import it), then mock_api, accounts and
# history (app imports them), then app.
api_client = _load_ui_module("api_client", "api_client.py")
mock_api = _load_ui_module("mock_api", "mock_api.py")
_load_ui_module("accounts", "accounts.py")
_load_ui_module("history", "history.py")
app = _load_ui_module("ui_app", "app.py")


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


def error_post(status, body):
    return fake_post(status=status, json=body)


@pytest.mark.parametrize(
    "code, expected",
    [
        ("invalid_request", "not valid"),
        ("pipeline_unavailable", "not ready"),
        ("upstream_rate_limited", "too many requests"),
        ("llm_error", "language model returned an error"),
        ("retrieval_error", "search over the reports"),
        ("upstream_timeout", "too long"),
        ("internal_error", "inside the API"),
    ],
)
def test_each_api_error_code_gets_its_own_wording(monkeypatch, code, expected):
    body = {"error": {"code": code, "message": "technical detail"}}
    monkeypatch.setattr(api_client.httpx, "post", error_post(503, body))

    with pytest.raises(api_client.ChatError, match=expected) as raised:
        api_client.ask("question?", "abc", "http://api:8000")

    assert "HTTP" not in str(raised.value) and "technical detail" not in str(raised.value)


def test_an_unknown_error_code_shows_the_message_from_the_api(monkeypatch):
    body = {"error": {"code": "quota_exceeded", "message": "The daily quota is used up."}}
    monkeypatch.setattr(api_client.httpx, "post", error_post(429, body))

    with pytest.raises(api_client.ChatError, match="The daily quota is used up."):
        api_client.ask("question?", "abc", "http://api:8000")


@pytest.mark.parametrize(
    "body",
    [
        {"error": {"code": "quota_exceeded"}},  # unknown code without a message
        {"error": "boom"},
        {"error": {"code": ["x"], "message": 5}},
        ["not", "an", "object"],
    ],
)
def test_an_error_body_outside_the_contract_falls_back_to_the_status(monkeypatch, body):
    monkeypatch.setattr(api_client.httpx, "post", error_post(502, body))

    with pytest.raises(api_client.ChatError, match="HTTP 502"):
        api_client.ask("question?", "abc", "http://api:8000")


def test_demo_mode_labels_answers_and_only_cites_known_examples():
    known = mock_api.ask(mock_api.EXAMPLE_QUESTIONS[0])
    unknown = mock_api.ask("What about another company?")

    assert known.answer.startswith(mock_api.DEMO_LABEL) and known.sources
    assert unknown.answer.startswith(mock_api.DEMO_LABEL) and not unknown.sources


@pytest.mark.parametrize(
    "get, expected",
    [
        (lambda url, **kwargs: httpx.Response(200, request=httpx.Request("GET", url)), True),
        (lambda url, **kwargs: httpx.Response(503, request=httpx.Request("GET", url)), False),
        (fake_post(error=httpx.ConnectError("refused")), False),
    ],
)
def test_is_api_up_checks_the_health_endpoint(monkeypatch, get, expected):
    monkeypatch.setattr(api_client.httpx, "get", get)

    assert api_client.is_api_up("http://api:8000/") is expected


ADVICE_QUESTIONS = (
    "Should I buy Apple stock right now?",
    "Is Cisco a good investment for the long term?",
    "Will Microsoft's share price go up next quarter?",
    "What's your price target for NetApp?",
)


@pytest.mark.parametrize("question", ADVICE_QUESTIONS)
def test_demo_mode_refuses_requests_for_investment_advice(question):
    result = mock_api.ask(question)

    assert result.answer.startswith("**Demo answer.**")
    assert "can't recommend" in result.answer
    assert not result.sources


def test_demo_mode_still_answers_every_example_question():
    for example in mock_api.EXAMPLES:
        result = mock_api.ask(example.question)

        assert result.answer.endswith(example.answer)
        assert "can't recommend" not in result.answer


def _bank_entry(example):
    """The team's question-bank entry (tests/eval) for an example, with the bank's document name."""
    for path in sorted(EVAL_DIR.glob("*_questions*.json")):
        bank = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(bank, dict) or bank.get("doc") != example.source_file:  # all_questions.json is a list
            continue
        for entry in bank["questions"]:
            if entry["question"] == example.question:
                return entry
    return None


def test_demo_examples_come_from_the_team_question_banks():
    for example in mock_api.EXAMPLES:
        entry = _bank_entry(example)

        assert entry is not None, f"{example.label}: question not found in tests/eval"
        assert example.answer == entry["expected_answer"]
        recorded = entry.get("source", {}).get("page")
        if recorded is not None:
            assert recorded in example.pages


def test_demo_examples_cover_six_different_reports():
    assert len({example.source_file for example in mock_api.EXAMPLES}) == len(mock_api.EXAMPLES) == 6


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


def test_a_missing_page_shows_as_n_a():
    _, content = app.sources_table(({"company": "Cisco Systems, Inc.", "year": 2020, "page": None, "source_file": "NASDAQ_CSCO_2020.pdf"},))

    assert content.splitlines()[2] == "| Cisco Systems, Inc. | 2020 | n/a | NASDAQ_CSCO_2020.pdf |"


def test_answer_writes_the_sources_name_so_chainlit_links_it():
    name, _ = app.sources_table(SOURCES)

    assert app.answer_with_sources("The answer.", name) == "The answer.\n\nSources (2)"
    assert app.sources_table(()) is None
    assert app.answer_with_sources("The answer.", None) == "The answer."


def test_there_is_one_starter_card_per_example_question():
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


def test_css_keeps_text_at_12px_or_more_and_borders_on_all_sides():
    css = (UI_DIR / "public" / "custom.css").read_text(encoding="utf-8")

    sizes = [int(size) for size in re.findall(r"font-size:\s*(\d+)px", css)]
    assert sizes and min(sizes) >= 12
    # A box with a border on one side only (an accent bar) is not allowed.
    assert not re.search(r"border-(top|left|right)(-color)?\s*:", css)


def test_ui_texts_do_not_use_the_middle_dot():
    files = [UI_DIR / "app.py", UI_DIR / "mock_api.py", UI_DIR / "chainlit.md", UI_DIR / "public" / "custom.css"]

    assert not [f.name for f in files if "·" in f.read_text(encoding="utf-8")]


def test_footer_note_says_the_text_is_not_investment_advice():
    path = UI_DIR / ".chainlit" / "translations" / "en-US.json"
    translations = json.loads(path.read_text(encoding="utf-8"))

    assert translations["chat"]["watermark"] == (
        "Answers come from NASDAQ annual reports. "
        "This information should not be taken as investment advice."
    )
