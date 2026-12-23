"""
Tests for the refusal gates: the coverage list and the deterministic checks that refuse
before retrieval, after retrieval and after generation (api/app/rag/coverage.py,
api/app/rag/refusals.py).

    pip install -r api/requirements.txt pytest
    pytest api/tests/test_rag_refusals.py
"""

import json
from pathlib import Path

import pytest
from app.rag import RetrievalFilters, RetrievedChunk
from app.rag.coverage import Coverage
from app.rag.refusals import (
    Refusal,
    check_answer,
    check_retrieval,
    check_scope,
    detect_language,
    extract_years,
    refusal_message,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TECH_COMPANIES_CSV = REPO_ROOT / "scripts" / "tech_companies.csv"
GOLD_QUESTIONS_JSON = REPO_ROOT / "tests" / "eval" / "all_questions.json"

NAN = float("nan")
INF = float("inf")


@pytest.fixture(scope="module")
def coverage() -> Coverage:
    """The real coverage: the 49 companies of scripts/tech_companies.csv, fiscal 2016-2022."""
    return Coverage.from_csv(TECH_COMPANIES_CSV)


def chunk(score: float) -> RetrievedChunk:
    """A retrieved passage with the given similarity score."""
    return RetrievedChunk(
        content="Total net sales were $394,328 million.",
        company="Apple Inc.",
        ticker="AAPL",
        year=2022,
        source_file="NASDAQ_AAPL_2022.pdf",
        page=24,
        score=score,
    )


# ---- S16. Scope gate (layer 1) ----------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("FY2020 and fiscal 2021", (2020, 2021)),
        ("FY22", (2022,)),
        # Verification found these read as a single year, which refused questions about
        # covered years.
        ("2015,2016", (2015, 2016)),  # a comma without a space
        ("fiscal 2015-16", (2015, 2016)),  # a range whose end has two digits
        ("the 2010s", ()),  # a decade is not a year mention
        # Amounts and digits inside larger numbers are not years.
        ("$2000 million, 12000 stores and 20000 employees", ()),
    ],
)
def test_extract_years(text, expected):
    assert extract_years(text) == expected


@pytest.mark.parametrize(
    "question, filters, expected",
    [
        pytest.param(
            "What were the net sales?",
            RetrievalFilters(ticker="XOM"),
            Refusal("out_of_scope", "ticker_not_covered"),
            id="ticker-filter-not-covered",
        ),
        pytest.param(
            "What were the net sales?",
            RetrievalFilters(ticker="aapl", year=2022),  # lower case, and the last covered year
            None,
            id="covered-filters",
        ),
        pytest.param(
            "What was Microsoft's revenue in fiscal 2023?",  # the year after the last report
            None,
            Refusal("out_of_scope", "year_not_covered"),
            id="question-year-not-covered",
        ),
        pytest.param(
            "How did sales change between 2015 and 2016?",  # one covered year is enough
            None,
            None,
            id="one-covered-year",
        ),
    ],
)
def test_the_scope_gate_refuses_only_uncovered_tickers_and_years(
    coverage, question, filters, expected
):
    assert check_scope(question, filters, coverage) == expected


def gold_questions() -> list[str]:
    """The 65 real questions of the evaluation set, read-only."""
    data = json.loads(GOLD_QUESTIONS_JSON.read_text(encoding="utf-8"))
    return [item["question"] for group in data for item in group["questions"]]


def test_no_gold_question_is_refused_by_the_scope_gate(coverage):
    questions = gold_questions()
    assert len(questions) == 65
    refused = [question for question in questions if check_scope(question, None, coverage)]
    assert refused == []


# ---- S17. Retrieval gate (layer 2) ------------------------------------------

LOW_SIMILARITY = Refusal("not_found", "low_similarity")


@pytest.mark.parametrize(
    "scores, threshold, expected",
    [
        pytest.param([], 0.5, Refusal("not_found", "no_evidence"), id="no-chunks"),
        pytest.param([0.2, 0.49], 0.5, LOW_SIMILARITY, id="best-score-below-threshold"),
        pytest.param([0.3, 0.5], 0.5, None, id="best-score-equal-to-threshold"),
        # Verification found that a NaN in first position made the chunks pass.
        pytest.param([NAN, 0.1], 0.5, LOW_SIMILARITY, id="nan-is-not-evidence"),
        pytest.param([NAN, INF], -1.0, LOW_SIMILARITY, id="no-finite-score"),
    ],
)
def test_the_retrieval_gate_refuses_without_similar_enough_evidence(scores, threshold, expected):
    chunks = [chunk(score) for score in scores]
    assert check_retrieval(chunks, threshold=threshold) == expected


# ---- S18. Output validation (layer 4) ---------------------------------------

INVALID_CITATIONS = Refusal("not_found", "invalid_citations")


@pytest.mark.parametrize(
    "answer_type, citations, expected",
    [
        pytest.param("grounded", [1, 3], None, id="cites-retrieved-passages"),
        pytest.param("grounded", [], INVALID_CITATIONS, id="no-citations"),
        pytest.param("grounded", [1, 4], INVALID_CITATIONS, id="cites-a-passage-not-retrieved"),
        pytest.param("out_of_scope", [], None, id="the-model-refused"),
    ],
)
def test_the_output_check_refuses_a_grounded_answer_with_invalid_citations(
    answer_type, citations, expected
):
    # Three passages were retrieved, numbered 1 to 3 in the prompt: 3 is the last valid one.
    assert check_answer(answer_type, citations, 3) == expected


# ---- S19. Refusal messages --------------------------------------------------


@pytest.mark.parametrize(
    "refusal",
    [Refusal("out_of_scope", "year_not_covered"), Refusal("not_found", "low_similarity")],
    ids=["out_of_scope", "not_found"],
)
@pytest.mark.parametrize("language", ["en", "es"])
def test_each_refusal_message_is_complete_and_in_the_requested_language(refusal, language):
    # The texts are drafts the team will rewrite, so this checks what any text must do.
    narrow = Coverage(tickers=frozenset({"AAPL"}), years=frozenset({2018, 2019, 2020}))
    message = refusal_message(refusal, language=language, coverage=narrow)
    assert "{" not in message  # every placeholder was filled
    assert detect_language(message) == language
    if refusal.answer_type == "out_of_scope":
        # The covered years come from the coverage, not from the text.
        assert "2018" in message
        assert "2020" in message


@pytest.mark.parametrize(
    "text, expected",
    [
        ("¿Cuánto ganó Apple?", "es"),  # Spanish-only characters, no stopword
        ("Cual fue el ingreso de Apple en 2021", "es"),  # no accents: Spanish stopwords
        # One stopword ("la") is not enough, and "a" is not a stopword.
        ("What did Cisco say about a new office in La Jolla?", "en"),
    ],
)
def test_detect_language(text, expected):
    assert detect_language(text) == expected


def test_coverage_knows_which_reports_a_company_has():
    known = Coverage.from_csv(TECH_COMPANIES_CSV, reports={"pega": [2016, 2020]})

    assert known.has_report("PEGA", 2020)
    assert not known.has_report(" pega ", 2022)
    assert known.has_report("AAPL", 2022)  # not listed: nothing is known, so no year is ruled out


def test_coverage_without_reports_rules_out_no_year(coverage):
    assert coverage.has_report("PEGA", 2022)
