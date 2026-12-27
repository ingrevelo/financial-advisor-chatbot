"""
Tests for the Chainlit UI (no API or network needed).

    pip install -r ui/requirements.txt pytest
    pytest tests/test_ui.py
"""

import asyncio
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
REAL_ASYNC_CLIENT = httpx.AsyncClient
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


def sse(*events):
    """The bytes of a stream with these (event, data) pairs; data is JSON-encoded."""
    return "".join(f"event: {kind}\ndata: {json.dumps(data)}\n\n" for kind, data in events).encode()


GOOD_STREAM = sse(
    ("sources", [{"ticker": "NTAP", "page": 55}]),
    ("token", {"text": "4"}),
    ("token", {"text": "2"}),
    ("done", {}),
)


def fake_stream(status=200, content=b"", json_body=None, error=None, seen=None):
    """Stands in for an async HTTPX stream request."""

    async def handler(request):
        if seen is not None:
            seen.update(
                method=request.method,
                url=str(request.url),
                body=json.loads(request.content),
                headers=request.headers,
            )
        if error:
            raise error
        if json_body is not None:
            return httpx.Response(status, json=json_body, request=request)
        return httpx.Response(status, content=content, request=request)

    return lambda **kwargs: REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kwargs)


def run_stream(monkeypatch, stream):
    monkeypatch.setattr(api_client.httpx, "AsyncClient", stream)

    async def collect():
        return [event async for event in api_client.ask_stream("question?", "abc", "http://api:8000")]

    return asyncio.run(collect())


def test_ask_stream_sends_the_contract_and_yields_the_events_in_order(monkeypatch):
    seen = {}

    events = run_stream(monkeypatch, fake_stream(content=GOOD_STREAM, seen=seen))

    assert seen["method"] == "POST" and seen["url"] == "http://api:8000/chat"
    assert seen["body"] == {"question": "question?", "session_id": "abc"}
    assert seen["headers"]["Accept"] == "text/event-stream"
    assert [(e.kind, e.data) for e in events] == [
        ("sources", [{"ticker": "NTAP", "page": 55}]),
        ("token", {"text": "4"}),
        ("token", {"text": "2"}),
        ("done", {}),
    ]


def test_the_token_goes_in_the_authorization_header_only_when_there_is_one(monkeypatch):
    seen = {}
    monkeypatch.setattr(api_client.httpx, "AsyncClient", fake_stream(content=GOOD_STREAM, seen=seen))

    async def ask(token):
        return [e async for e in api_client.ask_stream("q?", "abc", "http://api:8000", token)]

    asyncio.run(ask("jwt-1"))
    assert seen["headers"]["Authorization"] == "Bearer jwt-1"
    asyncio.run(ask(None))
    assert "Authorization" not in seen["headers"]


def test_a_401_means_the_session_expired(monkeypatch):
    body = {"error": {"code": "unauthorized", "message": "Your session expired. Log in again."}}

    with pytest.raises(api_client.SessionExpired, match="session expired"):
        run_stream(monkeypatch, fake_stream(status=401, json_body=body))


def test_cancel_sends_the_token_and_never_raises(monkeypatch):
    seen = {}

    def handler(request):
        seen["headers"] = request.headers
        return httpx.Response(401, json={}, request=request)

    monkeypatch.setattr(
        api_client.httpx,
        "AsyncClient",
        lambda **kwargs: REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kwargs),
    )

    asyncio.run(api_client.cancel("abc", "http://api:8000", "jwt-1"))  # a 401 is only logged
    assert seen["headers"]["Authorization"] == "Bearer jwt-1"
    asyncio.run(api_client.cancel("abc", "http://api:8000"))
    assert "Authorization" not in seen["headers"]


def test_the_trailing_slash_of_the_api_url_is_ignored(monkeypatch):
    seen = {}
    run_stream(monkeypatch, fake_stream(content=GOOD_STREAM, seen=seen))

    assert seen["url"] == "http://api:8000/chat"


def test_parse_sse_follows_the_format_rules():
    lines = [
        ": a comment line",
        "event: token",
        'data: {"text":',
        'data: "joined"}',  # a second data line continues the first, joined with a newline
        "",
        "event: ping",  # an event kind we do not know is skipped
        "data: {}",
        "id: 7",
        "retry: 1000",
        "",
        "event: done",
        "data:{}",  # the space after the colon is optional
        "",
    ]

    events = list(api_client.parse_sse(lines))

    assert [(e.kind, e.data) for e in events] == [("token", {"text": "joined"}), ("done", {})]


@pytest.mark.parametrize("answer_type", ["grounded", "not_found", "out_of_scope"])
def test_done_event_accepts_the_optional_answer_type(answer_type):
    event = next(api_client.parse_sse(["event: done", f'data: {{"answer_type": "{answer_type}"}}', ""]))

    assert event == api_client.StreamEvent("done", {"answer_type": answer_type})


@pytest.mark.parametrize("data", ['{"answer_type": "unknown"}', '[]', '"grounded"'])
def test_done_event_rejects_invalid_answer_type(data):
    with pytest.raises(api_client.ChatError, match="invalid answer type"):
        list(api_client.parse_sse(["event: done", f"data: {data}", ""]))


def test_an_event_cut_off_before_its_blank_line_is_discarded():
    events = list(api_client.parse_sse(["event: token", 'data: {"text": "par']))

    assert events == []


@pytest.mark.parametrize(
    "chunks, expected",
    [
        (["a\nb\r\nc\rd"], ["a", "b", "c", "d"]),
        (["a\r", "\nb"], ["a", "b"]),  # CRLF split between two chunks is one break, not two
        (["a", "b\n", "c"], ["ab", "c"]),
        (["x y \x85 z\x0b\x0c\n"], ["x y \x85 z\x0b\x0c"]),  # only CR, LF and CRLF end a line
        (["﻿event: done\n"], ["event: done"]),  # a leading byte order mark is dropped
        ([], []),
    ],
)
def test_sse_lines_break_only_on_cr_lf_and_crlf(chunks, expected):
    assert list(api_client.iter_sse_lines(chunks)) == expected


def test_a_token_with_a_unicode_line_separator_arrives_whole(monkeypatch):
    raw = 'event: sources\ndata: []\n\nevent: token\ndata: {"text": "a b\u0085c"}\n\nevent: done\ndata: {}\n\n'

    events = run_stream(monkeypatch, fake_stream(content=raw.encode("utf-8")))

    assert events[1].data == {"text": "a b\u0085c"}


def test_a_stream_with_crlf_line_endings_and_a_bom_parses(monkeypatch):
    raw = "﻿event: sources\r\ndata: []\r\n\r\nevent: done\r\ndata: {}\r\n\r\n"

    events = run_stream(monkeypatch, fake_stream(content=raw.encode("utf-8")))

    assert [e.kind for e in events] == ["sources", "done"]


@pytest.mark.parametrize(
    "stream, expected",
    [
        (fake_stream(error=httpx.ConnectError("refused")), "Cannot reach the API"),
        (fake_stream(error=httpx.ReadTimeout("slow")), "took too long"),
        (fake_stream(status=500, json_body={}), "HTTP 500"),
        (fake_stream(content=b"event: sources\ndata: <html>\n\n"), "not valid JSON"),
        (fake_stream(content=sse(("sources", {"a": 1}))), "invalid list of sources"),
        (fake_stream(content=sse(("sources", []), ("token", {"text": 5}))), "invalid piece of the answer"),
        (fake_stream(content=sse(("sources", []), ("token", {"text": "partial"}))), "cut off"),
        (fake_stream(content=b""), "cut off"),
    ],
)
def test_ask_stream_explains_every_failure(monkeypatch, stream, expected):
    with pytest.raises(api_client.ChatError, match=expected):
        run_stream(monkeypatch, stream)


def test_losing_the_connection_mid_answer_is_not_reported_as_an_unreachable_api(monkeypatch):
    class BrokenBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield sse(("sources", []))
            raise httpx.RemoteProtocolError("peer closed")

        async def aclose(self):
            pass

    async def handler(request):
        return httpx.Response(200, stream=BrokenBody(), request=request)

    monkeypatch.setattr(
        api_client.httpx,
        "AsyncClient",
        lambda **kwargs: REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kwargs),
    )

    async def collect():
        return [event async for event in api_client.ask_stream("q?", "abc", "http://api:8000")]

    with pytest.raises(api_client.ChatError, match="connection to the API was lost") as raised:
        asyncio.run(collect())

    assert "http://api" not in str(raised.value)


def test_an_error_event_in_the_middle_of_the_answer_uses_the_codes_wording(monkeypatch):
    stream = fake_stream(
        content=sse(
            ("sources", []),
            ("token", {"text": "Total net"}),
            ("error", {"code": "upstream_timeout", "message": "The answer took longer than 60 seconds."}),
        )
    )
    seen_tokens = []

    monkeypatch.setattr(api_client.httpx, "AsyncClient", stream)

    async def collect():
        async for event in api_client.ask_stream("q?", "abc", "http://api:8000"):
            seen_tokens.append(event.kind)

    with pytest.raises(api_client.ChatError, match="too long"):
        asyncio.run(collect())

    assert seen_tokens == ["sources", "token"]  # what arrived before the failure was delivered


def test_an_error_event_with_an_unknown_code_shows_its_message(monkeypatch):
    stream = fake_stream(content=sse(("error", {"code": "quota_exceeded", "message": "The daily quota is used up."})))

    with pytest.raises(api_client.ChatError, match="The daily quota is used up."):
        run_stream(monkeypatch, stream)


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

    with pytest.raises(api_client.ChatError, match=expected) as raised:
        run_stream(monkeypatch, fake_stream(status=503, json_body=body))

    assert "HTTP" not in str(raised.value) and "technical detail" not in str(raised.value)


def test_an_unknown_error_code_shows_the_message_from_the_api(monkeypatch):
    body = {"error": {"code": "quota_exceeded", "message": "The daily quota is used up."}}

    with pytest.raises(api_client.ChatError, match="The daily quota is used up."):
        run_stream(monkeypatch, fake_stream(status=429, json_body=body))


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
    with pytest.raises(api_client.ChatError, match="HTTP 502"):
        run_stream(monkeypatch, fake_stream(status=502, json_body=body))


def test_the_demo_streams_its_answer_word_by_word_and_ends_with_done():
    async def collect():
        return [event async for event in mock_api.ask_stream(mock_api.EXAMPLE_QUESTIONS[0], delay=0)]

    events = asyncio.run(collect())

    kinds = [e.kind for e in events]
    assert kinds[-2:] == ["sources", "done"] and kinds.count("token") > 5
    text = "".join(e.data["text"] for e in events if e.kind == "token")
    assert text == mock_api.ask(mock_api.EXAMPLE_QUESTIONS[0]).answer
    assert events[-2].data == list(mock_api.ask(mock_api.EXAMPLE_QUESTIONS[0]).sources)
    assert events[-1].data == {"answer_type": "grounded"}


def test_the_demo_marks_unknown_questions_without_answer_type():
    async def collect():
        return [event async for event in mock_api.ask_stream("What about another company?", delay=0)]

    events = asyncio.run(collect())

    assert events[-1] == api_client.StreamEvent("done", {})


def test_cancelling_a_stream_unblocks_a_waiting_read():
    """The Stop button cancels the async HTTP read without waiting for the server."""
    import http.server
    import threading
    import time

    started = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(sse(("sources", [])))
            self.wfile.flush()
            started.set()
            time.sleep(5)  # the API is "thinking": nothing else arrives

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    async def scenario():
        events = []

        async def reader():
            async for event in api_client.ask_stream(
                "q?", "abc", f"http://127.0.0.1:{server.server_port}"
            ):
                events.append(event.kind)

        worker = asyncio.create_task(reader())
        assert await asyncio.to_thread(started.wait, 5)
        await asyncio.sleep(0.3)  # let the reader block on the next event
        began = time.monotonic()
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker
        assert time.monotonic() - began < 2
        assert events == ["sources"]

    try:
        asyncio.run(scenario())
    finally:
        server.shutdown()


def test_closing_the_demo_stream_stops_it_early():
    async def scenario():
        stream = mock_api.ask_stream(mock_api.EXAMPLE_QUESTIONS[0], delay=0)
        first = await anext(stream)
        await stream.aclose()
        assert first.kind == "token" and [event async for event in stream] == []

    asyncio.run(scenario())


def test_the_demo_streams_a_refusal_with_no_sources():
    async def collect():
        return [event async for event in mock_api.ask_stream("Should I buy Apple stock right now?", delay=0)]

    events = asyncio.run(collect())

    assert events[-2].kind == "sources" and events[-2].data == []
    assert "recommend buying" in "".join(e.data["text"] for e in events if e.kind == "token")
    assert events[-1].data == {"answer_type": "out_of_scope"}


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


def test_the_table_says_which_marks_of_the_answer_each_page_backs():
    cited = ({**SOURCES[0], "marks": [3, 4]}, {**SOURCES[1], "marks": [1]})

    _, content = app.sources_table(cited)

    lines = content.splitlines()
    assert lines[0] == "| Cited | Company | Year | Page | File |"
    assert lines[2:] == [
        "| [3][4] | NetApp, Inc. | 2022 | 35 | NASDAQ_NTAP_2022.pdf |",
        "| [1] | NetApp, Inc. | 2022 | 55 | NASDAQ_NTAP_2022.pdf |",
    ]


def test_the_year_stays_on_one_line_with_or_without_the_marks_column():
    css = (UI_DIR / "public" / "custom.css").read_text(encoding="utf-8")
    keys = [key for key, _ in app.SOURCE_COLUMNS]
    # Counted from the end: the marks column, when there is one, comes first.
    from_the_end = len(keys) - keys.index("year")

    rule = rf"#side-view-content td:nth-last-child\({from_the_end}\)\s*\{{\s*white-space:\s*nowrap"
    assert re.search(rule, css)


def test_sources_become_one_table_without_repeated_pages():
    name, content = app.sources_table(SOURCES)

    assert name == "Sources (2)"
    lines = content.splitlines()
    assert lines[0] == "| Company | Year | Page | File |"
    assert lines[2:] == [
        "| NetApp, Inc. | 2022 | 35 | NASDAQ_NTAP_2022.pdf |",
        "| NetApp, Inc. | 2022 | 55 | NASDAQ_NTAP_2022.pdf |",
    ]


REPORTS_URL = "http://localhost:8000"


def test_the_file_is_a_link_to_the_report_on_the_page_of_the_source():
    _, content = app.sources_table(SOURCES, REPORTS_URL)

    assert content.splitlines()[2:] == [
        "| NetApp, Inc. | 2022 | 35 | [NASDAQ_NTAP_2022.pdf](http://localhost:8000/documents/NASDAQ_NTAP_2022.pdf#page=35) |",
        "| NetApp, Inc. | 2022 | 55 | [NASDAQ_NTAP_2022.pdf](http://localhost:8000/documents/NASDAQ_NTAP_2022.pdf#page=55) |",
    ]


def test_a_link_without_a_page_opens_the_report_from_the_start():
    source = {"company": "Cisco Systems, Inc.", "year": 2020, "page": None, "source_file": "NASDAQ_CSCO_2020.pdf"}

    _, content = app.sources_table((source,), REPORTS_URL)

    assert content.splitlines()[2].endswith("[NASDAQ_CSCO_2020.pdf](http://localhost:8000/documents/NASDAQ_CSCO_2020.pdf) |")


def test_the_reports_address_may_end_in_a_slash():
    _, content = app.sources_table(SOURCES[:1], "https://api.example.com/")

    assert "(https://api.example.com/documents/NASDAQ_NTAP_2022.pdf#page=35)" in content


def test_a_file_name_is_escaped_in_the_link_and_a_missing_name_is_not_a_link():
    odd = {"company": "X", "year": 2021, "page": 3, "source_file": "NASDAQ_A B)_2021.pdf"}
    nameless = {"company": "Y", "year": 2021, "page": 4, "source_file": None}

    _, content = app.sources_table((odd, nameless), REPORTS_URL)

    odd_row, nameless_row = content.splitlines()[2:]
    assert "(http://localhost:8000/documents/NASDAQ_A%20B%29_2021.pdf#page=3)" in odd_row
    assert nameless_row == "| Y | 2021 | 4 | n/a |"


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
    assert all("Michroma" in url for url in theme["custom_fonts"][:1])
    for color in ("#473a7d", "#3f6fd6", "#2fb79e", "#5bd0a8", "#f4f5f9"):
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
    files = [
        UI_DIR / "app.py",
        UI_DIR / "mock_api.py",
        UI_DIR / "accounts.py",
        UI_DIR / "chainlit.md",
        UI_DIR / "public" / "custom.css",
        UI_DIR / "public" / "login-link.js",
        UI_DIR / ".chainlit" / "translations" / "en-US.json",
    ]

    assert not [f.name for f in files if "·" in f.read_text(encoding="utf-8")]


def test_ui_texts_do_not_use_em_or_en_dashes():
    files = [*UI_DIR.glob("*.py"), UI_DIR / "chainlit.md", UI_DIR / "public" / "login-link.js"]

    assert not [f.name for f in files if re.search("[—–]", f.read_text(encoding="utf-8"))]


def test_footer_note_says_the_text_is_not_investment_advice():
    path = UI_DIR / ".chainlit" / "translations" / "en-US.json"
    translations = json.loads(path.read_text(encoding="utf-8"))

    assert translations["chat"]["watermark"] == (
        "Answers come from NASDAQ annual reports. "
        "This information should not be taken as investment advice."
    )


def test_css_shows_only_the_last_table_of_the_sources_sidebar():
    css = (UI_DIR / "public" / "custom.css").read_text(encoding="utf-8")

    assert re.search(r"#side-view-content > :not\(:last-child\)\s*\{\s*display:\s*none", css)
