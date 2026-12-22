"""
GET /documents/{file_name}: the annual report PDF a source points to.

    pytest api/tests/test_documents.py
"""

import pytest
from fastapi.testclient import TestClient

from app.settings import get_settings
from main import app

PDF_BYTES = b"%PDF-1.4\n" + b"0123456789" * 50 + b"\n%%EOF\n"


@pytest.fixture
def documents_dir(tmp_path, monkeypatch):
    (tmp_path / "NASDAQ_AAPL_2022.pdf").write_bytes(PDF_BYTES)
    (tmp_path / "NASDAQ_BRK.B_2021.pdf").write_bytes(PDF_BYTES)
    (tmp_path / "notes.txt").write_text("not a report", encoding="utf-8")
    monkeypatch.setenv("DOCUMENTS_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def get_document(name: str, **kwargs):
    with TestClient(app) as client:
        return client.get(f"/documents/{name}", **kwargs)


def test_serves_the_pdf_to_open_in_the_browser(documents_dir):
    response = get_document("NASDAQ_AAPL_2022.pdf")

    assert response.status_code == 200
    assert response.content == PDF_BYTES
    assert response.headers["content-type"] == "application/pdf"
    # inline: the browser shows it (and honours #page=N) instead of downloading it
    assert response.headers["content-disposition"].startswith("inline")


def test_serves_a_ticker_with_a_dot(documents_dir):
    assert get_document("NASDAQ_BRK.B_2021.pdf").status_code == 200


def test_a_range_request_gets_only_that_part(documents_dir):
    """The PDF viewer asks for pieces, so a page far into a big report opens fast."""
    response = get_document("NASDAQ_AAPL_2022.pdf", headers={"Range": "bytes=0-9"})

    assert response.status_code == 206
    assert response.content == PDF_BYTES[:10]


def test_a_report_that_is_not_there_is_a_404_with_the_error_body(documents_dir):
    response = get_document("NASDAQ_MSFT_2021.pdf")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "invalid_request"
    assert "NASDAQ_MSFT_2021.pdf" in response.json()["error"]["message"]


@pytest.mark.parametrize(
    "name",
    [
        "notes.txt",  # it is in the folder, but it is not a report
        "NASDAQ_AAPL_2022.PDF",
        "aapl_2022.pdf",
        "NASDAQ_AAPL_22.pdf",
        "NASDAQ_AAPL_2022.pdf.txt",
        "..%2Fsecrets.pdf",
        "..%5Csecrets.pdf",
        "%2e%2e%2fNASDAQ_AAPL_2022.pdf",
        "NASDAQ_AAPL_2022.pdf%00.txt",
        "NASDAQ_%2e%2e_2022.pdf",
    ],
)
def test_only_report_names_are_served(documents_dir, name):
    response = get_document(name)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "invalid_request"


def test_a_missing_folder_is_a_404_not_a_crash(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCUMENTS_DIR", str(tmp_path / "nowhere"))
    get_settings.cache_clear()

    try:
        assert get_document("NASDAQ_AAPL_2022.pdf").status_code == 404
    finally:
        get_settings.cache_clear()


def test_opening_a_report_needs_no_token_even_when_sessions_are_protected(documents_dir, monkeypatch):
    """A link opens in a new tab, which carries no bearer token. The reports are public filings."""
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("AUTH_JWT_SECRET", "x" * 40)
    get_settings.cache_clear()

    try:
        assert get_document("NASDAQ_AAPL_2022.pdf").status_code == 200
    finally:
        get_settings.cache_clear()
