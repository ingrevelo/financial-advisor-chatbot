"""
Behavioural tests for ING-1 (scripts/extract_text.py) and ING-3 (scripts/preprocess.py).

The pure helpers run with stdlib only (as in CI). The two tests that build a real PDF need
PyMuPDF and are skipped when it is not installed.

    pytest tests/test_extract_preprocess.py
"""

import csv
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import chunk_schema  # noqa: E402
import extract_text  # noqa: E402
import preprocess  # noqa: E402


# ---------------------------------------------------------------- extract_text (stdlib)
@pytest.mark.parametrize("name,expected", [
    ("NASDAQ_NTAP_2022.pdf", ("NTAP", 2022)),
    ("42dec51a-NASDAQ_FLWS_2021.pdf", ("FLWS", 2021)),
    ("NASDAQ_BRK.B_2020.pdf", ("BRK.B", 2020)),
    ("AAPL_2022.pdf", ("AAPL", 2022)),
    ("notes.pdf", None),
])
def test_parse_filename(name, expected):
    assert extract_text.parse_filename(name) == expected


def test_clean_text_drops_nul_and_keeps_everything_else():
    # PyMuPDF returns NUL for glyphs without a Unicode mapping (bullets in some fonts).
    assert extract_text.clean_text("report.\x00\u2611\n\x00 We evaluate") == "report.\u2611\n We evaluate"
    assert extract_text.clean_text("plain text") == "plain text"


def test_needs_ocr_and_accept_ocr_thresholds():
    assert extract_text.needs_ocr(10, 0.0)            # página vacía
    assert extract_text.needs_ocr(167, 0.77)          # título + imagen (FLWS p.50)
    assert extract_text.needs_ocr(202, 0.50)          # justo en el umbral (FLWS p.51)
    assert not extract_text.needs_ocr(3000, 0.9)      # mucho texto: no se toca
    assert not extract_text.needs_ocr(300, 0.1)       # poco texto pero sin imagen
    assert extract_text.accept_ocr(100, 400)
    assert not extract_text.accept_ocr(100, 250)      # no agrega >= 200 caracteres


def test_value_re_accepts_figures_but_not_dates():
    for ok in ["2,122,245", "(84)", "$", "12%", "1,025.0", "––", "2021"]:
        assert extract_text.VALUE_RE.match(ok), ok
    for bad in ["30,", "June", "(1),", "Item"]:
        assert not extract_text.VALUE_RE.match(bad), bad


def test_words_to_lines_keeps_label_and_figures_together():
    w = [(10, 100, 60, 110, "Net"), (65, 100, 120, 110, "income"), (300, 101, 340, 111, "$"),
         (345, 101, 400, 111, "118,652"), (10, 130, 60, 140, "Total")]
    assert extract_text._words_to_lines(w).splitlines() == ["Net income $ 118,652", "Total"]


def test_words_to_lines_splits_side_by_side_prose_but_not_figures():
    w = [(10, 100, 40, 110, "Land"), (100, 100, 130, 110, "$"), (135, 100, 170, 110, "30,284"),
         (200, 100, 230, 110, "Loan"), (235, 100, 260, 110, "and")]
    out = extract_text._words_to_lines(w, split_gap=12, mid_x=190).splitlines()
    assert out == ["Land $ 30,284", "Loan and"]


def test_load_manifest(tmp_path):
    f = tmp_path / "m.csv"
    f.write_text("ticker,company\nNTAP,NetApp, Inc.\n".replace("NetApp, Inc.", '"NetApp, Inc."'), encoding="utf-8")
    assert extract_text.load_manifest(f) == {"NTAP": "NetApp, Inc."}
    assert extract_text.load_manifest(tmp_path / "missing.csv") == {}


def test_the_company_list_gives_each_ticker_one_name():
    with open(extract_text.COMPANIES_CSV, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    tickers = [r["ticker"] for r in rows]
    names = [r["company"] for r in rows]
    aliases = [a for r in rows for a in r["aliases"].split()]

    assert all(names)
    assert len(set(names)) == len(names)
    assert len(set(tickers + aliases)) == len(tickers + aliases)
    assert "PEGA" in tickers


def _fake_extraction(monkeypatch):
    monkeypatch.setattr(extract_text, "extract_document", lambda path, company, ocr, tables, ticker: {
        "ticker": ticker, "company": company, "source_file": path.name,
        "extraction": {"n_pages": 0, "ocr_pages": [], "table_pages": []},
    })


def test_names_come_from_the_company_list_and_old_tickers_are_renamed(tmp_path, monkeypatch):
    _fake_extraction(monkeypatch)
    for name in ("NASDAQ_PEGA_2020.pdf", "NASDAQ_BRCM_2016.pdf", "NASDAQ_ZZZZ_2020.pdf"):
        (tmp_path / name).write_bytes(b"")

    extract_text.extract_corpus(tmp_path, tmp_path / "out")

    docs = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "out").glob("*.json")}
    assert {name: (d["ticker"], d["company"]) for name, d in docs.items()} == {
        "PEGA_2020.json": ("PEGA", "Pegasystems Inc."),
        "AVGO_2016.json": ("AVGO", "Broadcom Inc."),
        "ZZZZ_2020.json": ("ZZZZ", "ZZZZ"),
    }


def test_two_files_for_the_same_report_do_not_overwrite_each_other(tmp_path, monkeypatch, capsys):
    _fake_extraction(monkeypatch)
    for name in ("NASDAQ_AVGO_2016.pdf", "NASDAQ_BRCM_2016.pdf"):
        (tmp_path / name).write_bytes(b"")

    stats = extract_text.extract_corpus(tmp_path, tmp_path / "out", resume=False)

    assert stats == {"ok": 1, "skipped": 1, "failed": 0}
    doc = json.loads((tmp_path / "out" / "AVGO_2016.json").read_text(encoding="utf-8"))
    assert doc["source_file"] == "NASDAQ_AVGO_2016.pdf"
    assert "NASDAQ_BRCM_2016.pdf" in capsys.readouterr().err


# ---------------------------------------------------------------- preprocess (stdlib)
def _doc(pages, **kw):
    return {"ticker": "TEST", "company": "Test Inc.", "year": 2021, "source_file": "NASDAQ_TEST_2021.pdf",
            "pages": pages, **kw}


def test_clean_removes_repeated_bands_and_page_numbers_but_keeps_real_footnotes():
    pages = [{"page": i, "text": f"Body {i}", "is_ocr": False,
              "header": "ACME ANNUAL REPORT", "footer": f"{i}"} for i in range(1, 6)]
    pages[2]["footer"] = "(1) Net of $12.5 million in rebates.\n3"
    out = preprocess.clean_document(_doc(pages))
    assert all("ANNUAL REPORT" not in p["text"] for p in out["pages"])
    assert out["pages"][0]["text"] == "Body 1"
    assert "$12.5 million" in out["pages"][2]["text"]          # nota al pie conservada
    assert out["cleaning"]["header_footer_lines_removed"] == 5
    assert out["cleaning"]["page_numbers_removed"] == 5


def test_clean_text_rules():
    pages = [{"page": 1, "text": "manage-\nment of costs ........ 12  and  fiﬁ ", "is_ocr": False,
              "header": "", "footer": ""}]
    out = preprocess.clean_document(_doc(pages))
    assert out["pages"][0]["text"].startswith("management of costs")
    assert "...." not in out["pages"][0]["text"]
    assert out["cleaning"]["hyphens_joined"] == 1


def test_linearize_lines_pairs_figures_with_years():
    text = "Years Ended\n2021 2020 2019\nNet revenues $ 2,122,245 $ 1,489,637 $ 1,248,623\nOperating expenses:\nOther (84) 12"
    got = preprocess.linearize_lines(text).splitlines()
    assert "Net revenues: 2,122,245 (2021); 1,489,637 (2020); 1,248,623 (2019)" in got
    assert "Operating expenses:" in got
    assert "Other: (84); 12" in got                             # cuenta distinta de años: sin etiquetar
    assert "June 30, 2021 2020" not in got


def test_split_words_windows_and_validation():
    words = " ".join(f"w{i}" for i in range(1000))
    parts = preprocess.split_words(words, 500, 50)
    assert [len(p.split()) for p in parts] == [500, 500, 100]
    assert parts[1].split()[0] == "w450"                       # solape de 50
    assert preprocess.split_words("", 500, 50) == []
    assert len(preprocess.split_words("a b c", 500, 50)) == 1
    with pytest.raises(ValueError):
        preprocess.split_words("a b", 10, 10)


def test_detect_section():
    assert preprocess.detect_section("blah\nItem 7. Management's Discussion and Analysis\nx") == \
        "Item 7 - Management's Discussion and Analysis"
    assert preprocess.detect_section("ITEM 1A. RISK FACTORS") == "Item 1A - Risk Factors"
    toc = "\n".join(f"Item {n}. X" for n in ("1", "1A", "2", "3", "7", "8"))
    assert preprocess.detect_section(toc) is None              # el índice no define sección
    assert preprocess.detect_section("no headings here") is None


def test_chunk_document_contract_pages_tables_and_section():
    prose = " ".join(f"word{i}" for i in range(1200))
    table = "\n".join(["Statement", "2021 2020"] + [f"Row {i} $ {i},000 $ {i},500" for i in range(1, 12)])
    pages = [
        {"page": 1, "text": "Item 7. Management's Discussion and Analysis\n" + prose, "is_ocr": False},
        {"page": 2, "text": table, "is_ocr": True},
    ]
    chunks = preprocess.chunk_document(_doc(pages), 500, 50, structural=True)
    assert all(chunk_schema.is_valid_chunk(c) for c in chunks), [chunk_schema.validate_chunk(c) for c in chunks]
    assert len({c["chunk_id"] for c in chunks}) == len(chunks)
    p1 = [c for c in chunks if c["page"] == 1]
    assert len(p1) == 3 and not any(c["is_table"] for c in p1)
    assert all(c["section"].startswith("Item 7") for c in chunks)      # la sección se arrastra
    (t,) = [c for c in chunks if c["page"] == 2]
    assert t["is_table"] and t["is_ocr"] and "Row 1: 1,000 (2021); 1,500 (2020)" in t["text"]
    assert t["chunk_id"] == "test_2021_p2_c01"


def test_chunk_document_without_structural_has_no_section():
    chunks = preprocess.chunk_document(_doc([{"page": 1, "text": "Item 1. Business\nhello", "is_ocr": False}]))
    assert chunks and "section" not in chunks[0]


def test_chunk_corpus_writes_valid_jsonl_and_skips_error_log(tmp_path):
    ex, out = tmp_path / "ex", tmp_path / "out"
    ex.mkdir()
    (ex / "TEST_2021.json").write_text(json.dumps(_doc([{"page": 1, "text": "Hello world " * 30, "is_ocr": False,
                                                       "header": "", "footer": ""}])), encoding="utf-8")
    (ex / "_errors.jsonl").write_text("{}", encoding="utf-8")
    stats = preprocess.chunk_corpus(ex, out)
    assert stats == {"docs": 1, "chunks": 1, "table_chunks": 0, "failed": 0}
    rows = [json.loads(line) for line in (out / "TEST_2021.jsonl").read_text(encoding="utf-8").splitlines()]
    assert all(chunk_schema.is_valid_chunk(r) for r in rows)


def test_chunk_corpus_reports_a_bad_document_and_continues(tmp_path):
    ex, out = tmp_path / "ex", tmp_path / "out"
    ex.mkdir()
    (ex / "BAD_2021.json").write_text("{not json", encoding="utf-8")
    (ex / "TEST_2021.json").write_text(json.dumps(_doc([{"page": 1, "text": "ok text", "is_ocr": False}])), encoding="utf-8")
    stats = preprocess.chunk_corpus(ex, out)
    assert stats["failed"] == 1 and stats["docs"] == 1


# ---------------------------------------------------------------- extract_text (necesita PyMuPDF)
def _make_pdf(path: Path, pages: list[str]) -> None:
    pymupdf = pytest.importorskip("pymupdf")
    pdf = pymupdf.open()
    for text in pages:
        page = pdf.new_page()
        page.insert_text((72, 100), text, fontsize=11)
        page.insert_text((72, 20), "RUNNING HEADER", fontsize=8)
        page.insert_text((72, 830), "7", fontsize=8)
    pdf.save(path)


def test_extract_document_and_corpus_end_to_end(tmp_path):
    pdf_dir, out = tmp_path / "pdfs", tmp_path / "out"
    pdf_dir.mkdir()
    _make_pdf(pdf_dir / "NASDAQ_TEST_2021.pdf", ["Net income was 118,652 in 2021.", "Second page text"])
    (pdf_dir / "NASDAQ_BAD_2021.pdf").write_bytes(b"not a pdf")

    stats = extract_text.extract_corpus(pdf_dir, out)
    assert stats == {"ok": 1, "skipped": 0, "failed": 1}
    doc = json.loads((out / "TEST_2021.json").read_text(encoding="utf-8"))
    assert (doc["ticker"], doc["year"], doc["extraction"]["n_pages"]) == ("TEST", 2021, 2)
    p1 = doc["pages"][0]
    assert "118,652" in p1["text"] and p1["header"] == "RUNNING HEADER" and p1["footer"] == "7"
    assert "RUNNING HEADER" not in p1["text"] and p1["is_ocr"] is False
    assert "NASDAQ_BAD_2021.pdf" in (out / "_errors.jsonl").read_text(encoding="utf-8")

    assert extract_text.extract_corpus(pdf_dir, out)["skipped"] == 1       # reanuda sin repetir


def test_full_pipeline_from_pdf_to_valid_chunks(tmp_path):
    pdf_dir, ex, ch = tmp_path / "pdfs", tmp_path / "ex", tmp_path / "ch"
    pdf_dir.mkdir()
    _make_pdf(pdf_dir / "NASDAQ_TEST_2021.pdf", ["Net income was 118,652 in 2021."] * 4)
    extract_text.extract_corpus(pdf_dir, ex)
    preprocess.chunk_corpus(ex, ch)
    rows = [json.loads(line) for line in (ch / "TEST_2021.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["page"] for r in rows] == [1, 2, 3, 4]
    assert all("RUNNING HEADER" not in r["text"] for r in rows)      # encabezado repetido: fuera
    assert all(chunk_schema.is_valid_chunk(r) for r in rows)


# ---------------------------------------------------------------- statement_type
_ROWS = "\n".join(f"Line {i} 1,000 2,000" for i in range(10))


@pytest.mark.parametrize("title,expected", [
    ("CONSOLIDATED BALANCE SHEETS", "balance_sheet"),
    ("Condensed Consolidated Balance Sheet (continued)", "balance_sheet"),
    ("Consolidated Statements of Financial Position", "balance_sheet"),
    ("CONSOLIDATED STATEMENTS OF INCOME", "income_statement"),
    ("Consolidated Statements of Operations and Comprehensive Loss", "income_statement"),
    ("CONSOLIDATED STATEMENTS OF OPERATIONS AND COMPREHENSIVE INCOME (LOSS)", "income_statement"),
    ("Consolidated Statements of Earnings (In millions)", "income_statement"),
    ("Consolidated Income Statements", "income_statement"),
    ("CONSOLIDATED STATEMENTS OF CASH FLOWS", "cash_flow"),
    ("Consolidated Statements of Cash Flows — (Continued)", "cash_flow"),
    ("CONSOLIDATED STATEMENTS OF STOCKHOLDERS' EQUITY", "equity"),
    ("Consolidated Statements of Changes in Shareholders' Deficit", "equity"),
    ("CONSOLIDATED STATEMENTS OF COMPREHENSIVE INCOME", "other"),
])
def test_statement_title_at_the_top_of_a_page_gives_its_type(title, expected):
    assert preprocess.detect_statement_type(f"NETAPP, INC.\n{title}\n{_ROWS}") == expected


@pytest.mark.parametrize("page", [
    # the index of the financial statements: titles followed by page numbers
    "INDEX TO CONSOLIDATED FINANCIAL STATEMENTS\nConsolidated Balance Sheets as of April 29, 2022 54\n"
    "Consolidated Statements of Income for the years ended April 29, 2022 55\n" + _ROWS,
    # a bare list of the statements (Item 15): several types, so no single one applies
    "Financial Statements\nConsolidated Balance Sheets\nConsolidated Statements of Income\n" + _ROWS,
    # notes that only mention a statement in a sentence
    "The following table presents cash as reported in our consolidated balance sheets:\n" + _ROWS,
    "Statements of cash flows additional information (in millions):\n" + _ROWS,
    # a column header of a note, not a statement title
    "Derivative instruments\nBalance Sheet\n" + _ROWS,
    # a title far down the page belongs to something else
    _ROWS + "\nCONSOLIDATED STATEMENTS OF CASH FLOWS",
    "",
])
def test_pages_that_are_not_a_statement_get_no_type(page):
    assert preprocess.detect_statement_type(page) is None


def test_only_table_chunks_are_labelled_with_the_statement_type():
    statement = f"NETAPP, INC.\nCONSOLIDATED STATEMENTS OF CASH FLOWS\n{_ROWS}"
    prose = "CONSOLIDATED STATEMENTS OF CASH FLOWS\nThe statements are discussed below in words only."
    note = f"Goodwill by segment\n{_ROWS}"
    doc = {"ticker": "NTAP", "year": 2022,
           "pages": [{"page": n, "text": text} for n, text in enumerate((statement, prose, note), start=1)]}

    by_page = {c["page"]: c for c in preprocess.chunk_document(doc)}

    assert by_page[1]["is_table"] and by_page[1]["statement_type"] == "cash_flow"
    assert not by_page[2]["is_table"] and "statement_type" not in by_page[2]
    assert by_page[3]["is_table"] and "statement_type" not in by_page[3]
    assert all(chunk_schema.is_valid_chunk(c) for c in by_page.values())
