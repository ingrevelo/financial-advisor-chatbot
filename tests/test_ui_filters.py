"""The company and report year pickers next to the message box (UI-7)."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from tests.test_ui import api_client, app
from tests.test_ui_chat import ScriptedStream, chat, say, words  # noqa: F401  (chat is a fixture)

COMPANIES = [
    {"ticker": "AAPL", "company": "Apple Inc.", "years": [2022]},
    {"ticker": "NTAP", "company": "NetApp, Inc.", "years": [2021, 2022]},
]
REAL_ASYNC_CLIENT = httpx.AsyncClient


def serve(monkeypatch, handler):
    monkeypatch.setattr(
        api_client.httpx,
        "AsyncClient",
        lambda **kwargs: REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kwargs),
    )


def companies():
    return asyncio.run(api_client.get_companies("http://api:8000/"))


def test_reads_the_companies_from_the_api(monkeypatch):
    def handler(request):
        assert str(request.url) == "http://api:8000/companies"
        return httpx.Response(200, json=COMPANIES)

    serve(monkeypatch, handler)

    assert companies() == COMPANIES


def refuse(request):
    raise httpx.ConnectError("refused")


@pytest.mark.parametrize(
    "handler",
    [
        refuse,
        lambda request: httpx.Response(404),
        lambda request: httpx.Response(200, text="<html>"),
        lambda request: httpx.Response(200, json={"companies": []}),
        lambda request: httpx.Response(200, json=[{"ticker": "AAPL"}]),
    ],
)
def test_no_list_when_the_api_cannot_give_one(monkeypatch, handler):
    serve(monkeypatch, handler)

    assert companies() == []


def test_the_pickers_list_the_companies_and_their_years():
    company, year = app.filter_pickers(COMPANIES)

    assert [(o.id, o.name, o.description) for o in company.options] == [
        ("all", "All companies (2)", None),
        ("AAPL", "AAPL", "Apple Inc."),
        ("NTAP", "NTAP", "NetApp, Inc."),
    ]
    assert [o.id for o in year.options] == ["all", "2022", "2021"]
    assert company.options[0].default and year.options[0].default


def test_no_pickers_without_companies():
    assert app.filter_pickers([]) == []


@pytest.mark.parametrize("demo_mode, calls", [(False, 1), (True, 0)])
def test_demo_mode_does_not_ask_the_api(monkeypatch, demo_mode, calls):
    asked, shown = [], []

    async def get_companies(api_url):
        asked.append(api_url)
        return COMPANIES

    async def set_modes(modes):
        shown.append(modes)

    monkeypatch.setattr(api_client, "get_companies", get_companies)
    monkeypatch.setattr(app.cl, "context", SimpleNamespace(emitter=SimpleNamespace(set_modes=set_modes)))

    asyncio.run(app.show_filters(demo_mode))

    assert len(asked) == calls
    assert len(shown) == 1 and bool(shown[0]) == bool(calls)


@pytest.mark.parametrize(
    "modes, expected",
    [
        (None, {}),
        ({"company": "all", "year": "all"}, {}),
        ({"company": "NTAP", "year": "all"}, {"ticker": "NTAP"}),
        ({"company": "NTAP", "year": "2022"}, {"ticker": "NTAP", "year": 2022}),
    ],
)
def test_the_selection_becomes_the_filters_of_the_request(modes, expected):
    assert app.chosen_filters(modes) == expected


def test_the_request_carries_only_the_filters_that_are_set(monkeypatch):
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, text='event: done\ndata: {"answer_type": "grounded"}\n\n')

    serve(monkeypatch, handler)

    async def ask(**filters):
        return [e async for e in api_client.ask_stream("q?", "abc", "http://api:8000", **filters)]

    asyncio.run(ask())
    asyncio.run(ask(ticker="NTAP", year=2022))

    assert bodies == [
        {"question": "q?", "session_id": "abc"},
        {"question": "q?", "session_id": "abc", "ticker": "NTAP", "year": 2022},
    ]


@pytest.mark.parametrize("demo_mode, expected", [(False, {"ticker": "NTAP"}), (True, None)])
def test_a_question_is_sent_with_the_selected_company(chat, monkeypatch, demo_mode, expected):  # noqa: F811
    chat.session["demo_mode"] = demo_mode
    seen = []

    def ask_stream(question, session_id=None, api_url=None, token=None, **filters):
        if session_id is not None:  # the API client, not the demo
            seen.append(filters)
        return ScriptedStream(words("ok"))

    monkeypatch.setattr(app.api_client, "ask_stream", ask_stream)
    monkeypatch.setattr(app.mock_api, "ask_stream", ask_stream)
    message = SimpleNamespace(content="Revenue?", modes={"company": "NTAP", "year": "all"})

    asyncio.run(app.on_message(message))

    assert seen == ([expected] if expected else [])


# The headcount question names no company: only its card says which report it is about.
HEADCOUNT = next(e for e in app.mock_api.EXAMPLES if e.ticker == "PEGA")
CARD_COMPANIES = [*COMPANIES, {"ticker": "PEGA", "company": "Pegasystems Inc.", "years": [2019, 2020]}]


def test_the_pickers_can_show_a_selection():
    company, year = app.filter_pickers(COMPANIES, {"ticker": "NTAP", "year": 2021})

    assert [o.id for o in company.options if o.default] == ["NTAP"]
    assert [o.id for o in year.options if o.default] == ["2021"]


def test_a_selection_the_list_does_not_have_leaves_the_pickers_on_all():
    company, year = app.filter_pickers(COMPANIES, {"ticker": "TSLA", "year": 1999})

    assert [o.id for o in company.options if o.default] == ["all"]
    assert [o.id for o in year.options if o.default] == ["all"]


def test_every_starter_card_is_marked_as_an_example():
    cards = asyncio.run(app.set_starters())

    assert [(c.message, c.command) for c in cards] == [
        (question, app.EXAMPLE_COMMAND) for question in app.mock_api.EXAMPLE_QUESTIONS
    ]


@pytest.mark.parametrize(
    "command, sent, picked",
    [
        # a card: its company and year win over whatever the pickers had
        (app.EXAMPLE_COMMAND, {"ticker": "PEGA", "year": 2020}, [("PEGA", "2020")]),
        # the same words typed by hand: the pickers decide
        (None, {"ticker": "AAPL"}, []),
    ],
)
def test_a_starter_card_applies_its_company_and_year(chat, monkeypatch, command, sent, picked):  # noqa: F811
    chat.session["demo_mode"] = False
    seen, shown = [], []

    def ask_stream(question, session_id, api_url, token=None, **filters):
        seen.append(filters)
        return ScriptedStream(words("ok"))

    async def get_companies(api_url):
        return CARD_COMPANIES

    async def set_modes(modes):
        shown.append(tuple(o.id for mode in modes for o in mode.options if o.default))

    monkeypatch.setattr(api_client, "get_companies", get_companies)
    monkeypatch.setattr(app.api_client, "ask_stream", ask_stream)
    monkeypatch.setattr(app.cl, "context", SimpleNamespace(emitter=SimpleNamespace(set_modes=set_modes)))
    message = SimpleNamespace(content=HEADCOUNT.question, modes={"company": "AAPL", "year": "all"}, command=command)

    asyncio.run(app.on_message(message))

    assert seen == [sent]
    assert shown == picked
