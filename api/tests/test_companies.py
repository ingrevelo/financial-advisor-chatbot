"""
GET /companies (API-15) and the optional `ticker` and `year` filters of /chat.

    pytest api/tests/test_companies.py
"""

import json

import pytest
from fastapi.testclient import TestClient

from app.pipeline import Done, RetrievalFilters, Sources, Token
from app.settings import get_settings
from main import app

NETAPP = {"ticker": "NTAP", "company": "NetApp, Inc.", "years": [2021, 2022]}


@pytest.fixture
def companies_file(tmp_path, monkeypatch):
    path = tmp_path / "companies.json"
    monkeypatch.setenv("COMPANIES_PATH", str(path))
    get_settings.cache_clear()
    yield path
    get_settings.cache_clear()


def get_companies():
    with TestClient(app) as client:
        return client.get("/companies")


def test_returns_the_companies_the_indexer_wrote(companies_file):
    companies_file.write_text(json.dumps([NETAPP]), encoding="utf-8")

    response = get_companies()

    assert response.status_code == 200
    assert response.json() == [NETAPP]


@pytest.mark.parametrize("content", [None, "not json", '{"ticker": "NTAP"}', '[{"ticker": "NTAP"}]'])
def test_a_missing_or_broken_file_gives_an_empty_list_and_a_warning(companies_file, content, caplog):
    if content is not None:
        companies_file.write_text(content, encoding="utf-8")

    response = get_companies()

    assert response.status_code == 200
    assert response.json() == []
    assert str(companies_file) in caplog.text


class Recorder:
    """A pipeline that records the filters it receives."""

    def __init__(self):
        self.filters = []

    async def stream_answer(self, question, history, filters=None):
        self.filters.append(filters)
        yield Sources(())
        yield Token("ok")
        yield Done("grounded")

    async def aclose(self):
        pass


@pytest.mark.parametrize(
    "extra, expected",
    [
        ({}, None),
        ({"ticker": "NTAP"}, RetrievalFilters(ticker="NTAP")),
        ({"year": 2022}, RetrievalFilters(year=2022)),
        ({"ticker": "NTAP", "year": 2022}, RetrievalFilters(ticker="NTAP", year=2022)),
        ({"ticker": None, "year": None}, None),
    ],
)
def test_the_filters_of_the_request_reach_the_pipeline(monkeypatch, extra, expected):
    pipeline = Recorder()
    monkeypatch.setattr("main.build_pipeline", lambda settings: pipeline)

    with TestClient(app) as client:
        response = client.post("/chat/sync", json={"question": "Revenue?", "session_id": "a", **extra})

    assert response.status_code == 200
    assert pipeline.filters == [expected]


@pytest.mark.parametrize("extra", [{"ticker": ""}, {"ticker": "ntap; drop"}, {"year": "last"}, {"year": 1800}])
def test_an_invalid_filter_is_rejected(extra):
    with TestClient(app) as client:
        response = client.post("/chat", json={"question": "Revenue?", "session_id": "a", **extra})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
