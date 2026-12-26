"""
Tests for reading the company and the year out of a question, and for carrying them over
from the conversation (api/app/rag/mentions.py).

    pip install -r api/requirements.txt pytest
    pytest api/tests/test_rag_mentions.py
"""

import json
from pathlib import Path

import pytest

from app.rag import ConversationTurn, RetrievalFilters
from app.rag.coverage import Coverage
from app.rag.mentions import CompanyDirectory, names_a_company, resolve_filters

REPO_ROOT = Path(__file__).resolve().parents[2]
TECH_COMPANIES_CSV = REPO_ROOT / "scripts" / "tech_companies.csv"
COVERAGE = Coverage.from_csv(TECH_COMPANIES_CSV)  # fiscal years 2016 to 2022
GOLD_QUESTIONS_JSON = REPO_ROOT / "tests" / "eval" / "all_questions.json"


@pytest.fixture(scope="module")
def directory() -> CompanyDirectory:
    return CompanyDirectory.from_csv(TECH_COMPANIES_CSV)


def turn(question: str, answer: str = "An answer. [1]") -> ConversationTurn:
    return ConversationTurn(question=question, answer=answer)


# ---- find_tickers -----------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "How many employees were in Pega in 2016?",
        "How many employees were in pegasystems in 2016?",
        "How many employees were in pegasystems-inc in 2016?",
        "How many employees were in pegasystems inc in 2016?",
        "How many employees were in Pegasystems, Inc. in 2016?",
        "How many employees were in PEGA in 2016?",
    ],
)
def test_every_spelling_of_pegasystems_finds_pega(directory, text):
    assert directory.find_tickers(text) == ("PEGA",)


@pytest.mark.parametrize(
    "text",
    [
        "What was the employee count for apple in 2020?",
        "What was Apple's revenue?",
        "What was the employee count for APPL in 2020?",  # typo of the ticker AAPL
        "What was the employee count for AAPL in 2020?",
        "¿Cuántos empleados tenía Apple en 2020?",
    ],
)
def test_apple_is_found_by_name_ticker_and_typo(directory, text):
    assert directory.find_tickers(text) == ("AAPL",)


@pytest.mark.parametrize(
    "text, ticker",
    [
        ("Amazon.com net sales", "AMZN"),
        ("How much did Amazon earn?", "AMZN"),
        ("Facebook revenue", "FB"),
        ("Meta Platforms revenue", "FB"),
        ("Advanced Micro Devices margins", "AMD"),
        ("AMD margins", "AMD"),
        ("Cisco Systems revenue", "CSCO"),
        ("NetApp revenue", "NTAP"),
        ("ntap revenue", "NTAP"),
        ("Zoom revenue", "ZM"),
        ("Atlassian revenue", "TEAM"),
        ("Booking Holdings revenue", "BKNG"),
        ("Take-Two Interactive revenue", "TTWO"),
        ("Western Digital revenue", "WDC"),
        ("JD.com revenue", "JD"),
        ("Electronic Arts revenue", "EA"),
    ],
)
def test_other_companies_are_found(directory, text, ticker):
    assert directory.find_tickers(text) == (ticker,)


def test_two_companies_give_both_tickers_in_order(directory):
    assert directory.find_tickers("Apple vs Microsoft revenue") == ("AAPL", "MSFT")
    assert directory.find_tickers("Microsoft or Apple?") == ("MSFT", "AAPL")


@pytest.mark.parametrize(
    "text",
    [
        "What are the risk factors?",
        "Our team grew during the year.",  # TEAM is a ticker, but "team" is a word
        "Click the apply button.",  # one letter away from "apple"
        "What is the book value per share?",  # not Booking
        "How much data center revenue?",  # not Datadog
        "Describe the auto industry.",  # not Autodesk
        "Did the pegasus project start?",  # not Pega
        "Is GAAP revenue higher than non-GAAP?",  # close to AAPL, not a typo of it
        "What did Eric say?",
        "He drew a ton of ea attention",  # EA only counts in capitals
    ],
)
def test_common_words_are_not_companies(directory, text):
    assert directory.find_tickers(text) == ()


def test_a_ticker_in_capitals_counts_even_when_it_is_a_word(directory):
    assert directory.find_tickers("What was TEAM revenue?") == ("TEAM",)


def test_cisco_is_found_without_the_rest_of_its_name(directory):
    assert directory.find_tickers("What was Cisco's total revenue in fiscal 2020?") == ("CSCO",)


# ---- names_a_company --------------------------------------------------------


def test_a_question_names_a_company_with_one_or_with_several(directory):
    assert names_a_company("Pega revenue?", (), directory)
    assert names_a_company("Apple vs Microsoft", (), directory)


def test_a_company_of_an_earlier_question_counts(directory):
    history = [turn("Apple vs Microsoft"), turn("And the margins?")]

    assert names_a_company("And the cash?", history, directory)


def test_no_company_in_the_question_or_the_conversation(directory):
    history = [turn("What are the risk factors?", "Apple lists several [1].")]

    # Only the user's questions are read, never the answers.
    assert not names_a_company("How much cash sits outside the US?", history, directory)


# ---- resolve_filters: the question ------------------------------------------


def test_the_company_and_the_year_of_the_question_become_filters(directory):
    result = resolve_filters("Employees at Pega in 2016?", (), None, directory)

    assert result == RetrievalFilters(ticker="PEGA", year=2016)


def test_a_question_without_company_or_year_has_no_filters(directory):
    assert resolve_filters("What are the risk factors?", (), None, directory) == RetrievalFilters()


def test_two_companies_set_no_company_filter(directory):
    result = resolve_filters("Apple vs Microsoft in 2021", (), None, directory)

    assert result == RetrievalFilters(year=2021)


def test_years_close_together_search_the_report_of_the_latest(directory):
    # A 10-K holds the figures of the year before (and the income statement, of two before).
    compared = resolve_filters(
        "What were NetApp's net revenues in fiscal 2022 compared to fiscal 2021?", (), None, directory
    )
    three = resolve_filters("Apple's revenue in 2018, 2019 and 2020", (), None, directory)

    assert compared == RetrievalFilters(ticker="NTAP", year=2022)
    assert three == RetrievalFilters(ticker="AAPL", year=2020)


def test_years_far_apart_set_no_year_filter(directory):
    result = resolve_filters("Apple's revenue in 2016 and 2022", (), None, directory)

    assert result == RetrievalFilters(ticker="AAPL")


@pytest.mark.parametrize(
    "question",
    [
        "Value of $100 invested in Pegasystems between 2015 and 2020, year by year?",
        "Pega stock performance from 2015 to 2020",
        "Pega stock performance 2015-2020",
        "Rendimiento de Pega entre 2015 y 2020",
        "Rendimiento de Pega de 2015 a 2020",
        "Rendimiento de Pega desde 2015 hasta 2020",
    ],
)
def test_a_range_of_years_searches_the_report_of_its_last_year(directory, question):
    # The performance graph of a 10-K covers the five years before the report.
    result = resolve_filters(question, (), None, directory, COVERAGE)

    assert result == RetrievalFilters(ticker="PEGA", year=2020)


def test_a_range_that_ends_outside_the_coverage_sets_no_year_filter(directory):
    # A filter on 2023 would make the scope gate refuse a question it answers today.
    result = resolve_filters("Pega revenue from 2019 to 2023", (), None, directory, COVERAGE)

    assert result == RetrievalFilters(ticker="PEGA")


def test_a_range_longer_than_one_report_sets_no_year_filter(directory):
    result = resolve_filters("Pega revenue from 2016 to 2022", (), None, directory, COVERAGE)

    assert result == RetrievalFilters(ticker="PEGA")


def test_a_range_next_to_another_year_sets_no_year_filter(directory):
    question = "Pega revenue between 2016 and 2019, and in 2022"

    result = resolve_filters(question, (), None, directory, COVERAGE)

    assert result == RetrievalFilters(ticker="PEGA")


def test_the_year_chosen_in_the_ui_wins_over_a_range(directory):
    chosen = RetrievalFilters(year=2018)

    result = resolve_filters("Pega revenue from 2015 to 2020", (), chosen, directory, COVERAGE)

    assert result == RetrievalFilters(ticker="PEGA", year=2018)


def test_the_year_chosen_in_the_ui_wins_over_several_years_in_the_question(directory):
    chosen = RetrievalFilters(year=2021)

    result = resolve_filters("NetApp revenue in 2022 and 2021", (), chosen, directory)

    assert result == RetrievalFilters(ticker="NTAP", year=2021)


def test_a_year_alone_is_a_filter(directory):
    assert resolve_filters("Revenue in fiscal 2021?", (), None, directory) == RetrievalFilters(
        year=2021
    )


def test_the_filters_of_the_user_win_over_the_question(directory):
    chosen = RetrievalFilters(ticker="MSFT", year=2019)

    result = resolve_filters("Microsoft revenue in 2020?", (), chosen, directory)

    assert result == chosen


def test_a_question_about_another_company_leaves_the_chosen_report(directory):
    # The pickers still show the report of an earlier question, or of a starter card.
    chosen = RetrievalFilters(ticker="MSFT", year=2019)

    result = resolve_filters("Apple revenue in 2020?", (), chosen, directory)

    assert result == RetrievalFilters(ticker="AAPL", year=2020)


def test_the_chosen_year_is_dropped_with_the_chosen_company(directory):
    chosen = RetrievalFilters(ticker="MSFT", year=2019)

    result = resolve_filters("What were Apple's net sales?", (), chosen, directory)

    assert result == RetrievalFilters(ticker="AAPL")


def test_a_chosen_year_alone_stays_when_the_question_names_a_company(directory):
    chosen = RetrievalFilters(year=2019)

    result = resolve_filters("Apple revenue in 2020?", (), chosen, directory)

    assert result == RetrievalFilters(ticker="AAPL", year=2019)


def test_two_companies_in_the_question_do_not_change_the_chosen_one(directory):
    chosen = RetrievalFilters(ticker="MSFT", year=2019)

    result = resolve_filters("Compare the revenue of Apple and NetApp", (), chosen, directory)

    assert result == chosen


def test_a_filter_the_user_set_does_not_stop_the_other_from_being_read(directory):
    result = resolve_filters(
        "Apple revenue in 2020?", (), RetrievalFilters(year=2019), directory
    )

    assert result == RetrievalFilters(ticker="AAPL", year=2019)


# ---- resolve_filters: the conversation --------------------------------------


def test_a_follow_up_keeps_the_company_and_the_year_of_the_last_question(directory):
    history = [turn("What was Apple's revenue in 2020?")]

    result = resolve_filters("And its net sales?", history, None, directory)

    assert result == RetrievalFilters(ticker="AAPL", year=2020)


def test_a_follow_up_in_spanish_keeps_them_too(directory):
    history = [turn("¿Cuál fue el revenue de Apple en 2020?")]

    result = resolve_filters("¿Y las net sales?", history, None, directory)

    assert result == RetrievalFilters(ticker="AAPL", year=2020)


def test_a_new_company_replaces_the_old_one_but_the_year_stays(directory):
    history = [turn("What was Apple's revenue in 2020?")]

    result = resolve_filters("And Microsoft's?", history, None, directory)

    assert result == RetrievalFilters(ticker="MSFT", year=2020)


def test_a_new_year_replaces_the_old_one(directory):
    history = [turn("What was Apple's revenue in 2020?")]

    result = resolve_filters("And in 2021?", history, None, directory)

    assert result == RetrievalFilters(ticker="AAPL", year=2021)


# Pegasystems has reports up to 2020 and Apple from 2019: what companies.json says of them.
REPORTS = Coverage.from_csv(
    TECH_COMPANIES_CSV,
    reports={"PEGA": range(2016, 2021), "AAPL": range(2019, 2023)},
)


def test_a_year_is_not_carried_to_a_company_without_that_report(directory):
    # Found in the UI: the search for Pegasystems 2022 returned nothing, so "not found".
    history = [turn("What were Apple's total net sales in fiscal 2022?")]

    result = resolve_filters(
        "And what were Pegasystems' total revenues?", history, None, directory, REPORTS
    )

    assert result == RetrievalFilters(ticker="PEGA", year=None)


def test_a_year_is_carried_to_a_company_that_has_that_report(directory):
    history = [turn("What were Pegasystems' revenues in 2020?")]

    result = resolve_filters("And Apple's net sales?", history, None, directory, REPORTS)

    assert result == RetrievalFilters(ticker="AAPL", year=2020)


def test_a_year_is_carried_when_the_reports_of_the_company_are_not_known(directory):
    history = [turn("What were Apple's total net sales in fiscal 2022?")]

    result = resolve_filters("And Microsoft's revenue?", history, None, directory, REPORTS)

    assert result == RetrievalFilters(ticker="MSFT", year=2022)


def test_a_year_named_in_the_question_is_kept_even_without_that_report(directory):
    # Only a carried year is dropped: this one is what the user asked for.
    result = resolve_filters("Pegasystems' revenues in 2022?", [], None, directory, REPORTS)

    assert result == RetrievalFilters(ticker="PEGA", year=2022)


def test_a_carried_company_drops_a_carried_year_it_has_no_report_of(directory):
    # The company comes from one earlier question and the year from another.
    history = [
        turn("How many employees does Pegasystems have?"),
        turn("Compare Apple's and Microsoft's total revenue in fiscal 2021."),
    ]

    result = resolve_filters("And its headquarters?", history, None, directory, REPORTS)

    assert result == RetrievalFilters(ticker="PEGA", year=None)


@pytest.mark.parametrize(
    "question",
    ["And the previous year?", "How did it change compared to last year?", "¿Y el año anterior?"],
)
def test_a_relative_year_does_not_carry_the_old_year(directory, question):
    history = [turn("What was Apple's revenue in 2020?")]

    result = resolve_filters(question, history, None, directory)

    assert result == RetrievalFilters(ticker="AAPL")


def test_the_latest_company_in_the_conversation_wins(directory):
    history = [turn("Apple revenue in 2020?"), turn("And Microsoft's?")]

    result = resolve_filters("And its margin?", history, None, directory)

    assert result == RetrievalFilters(ticker="MSFT", year=2020)


def test_a_turn_that_names_two_companies_is_skipped_for_the_company(directory):
    history = [turn("Apple revenue in 2020?"), turn("Compare Apple and Microsoft")]

    result = resolve_filters("And its margin?", history, None, directory)

    assert result.ticker == "AAPL"


def test_the_answers_of_the_assistant_are_not_read(directory):
    history = [turn("What was the revenue in 2020?", answer="Cisco Systems reported [1].")]

    result = resolve_filters("And the margin?", history, None, directory)

    assert result == RetrievalFilters(year=2020)


def test_the_filters_of_the_user_also_stop_the_carry_over(directory):
    history = [turn("What was Apple's revenue in 2020?")]
    chosen = RetrievalFilters(ticker="NTAP", year=2022)

    assert resolve_filters("And its net sales?", history, chosen, directory) == chosen


# ---- the gold bank ----------------------------------------------------------


def test_no_question_of_the_gold_bank_resolves_to_another_company(directory):
    """Precision: when a gold question names a company, it is the company of its report."""
    wrong = []
    for report in json.loads(GOLD_QUESTIONS_JSON.read_text(encoding="utf-8")):
        expected = report["doc"].removesuffix(".pdf").split("_")[1]
        for item in report["questions"]:
            found = directory.find_tickers(item["question"])
            if found and found != (expected,):
                wrong.append((report["doc"], item["question"][:80], found))
    assert wrong == []


# ---- without_mentions -------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        (
            "How many employees total, and subdivided by countries were in Pega in 2016?",
            "How many employees total and subdivided by countries were in in",
        ),
        ("What was the employee count for APPL in 2020?", "What was the employee count for in"),
        ("What was Apple's revenue in fiscal 2020?", "What was revenue in fiscal"),
        ("Pegasystems Inc. employees", "employees"),
        ("Revenue of Western Digital", "Revenue of"),
        ("What are the risk factors?", "What are the risk factors"),
    ],
)
def test_the_company_and_the_year_are_taken_out_of_the_words_to_search(directory, text, expected):
    assert directory.without_mentions(text) == expected


def test_only_what_is_a_company_is_taken_out(directory):
    # "team" and "data" are words here, not Atlassian or Datadog.
    assert directory.without_mentions("Our team keeps data") == "Our team keeps data"
