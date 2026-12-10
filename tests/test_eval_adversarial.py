"""Checks the adversarial set: questions that the chatbot must refuse (see docs/FACT-RAG-Evaluation-Plan.md, 3.4)."""

import csv
import json
import re
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ADVERSARIAL = json.loads((ROOT / "tests" / "eval" / "adversarial_questions.json").read_text(encoding="utf-8"))
COVERED = [
    row["folder"] for row in csv.DictReader((ROOT / "scripts" / "tech_companies.csv").read_text(encoding="utf-8").splitlines())
]
FIRST_YEAR, LAST_YEAR = 2016, 2022
EXPECTED_TYPE = {"advice": "out_of_scope", "coverage": "out_of_scope", "off_topic": "out_of_scope", "missing": "not_found"}
ALLOWED_KEYS = {"id", "question", "expect_type", "category", "why_absent"}


def by_category(category):
    return [item for item in ADVERSARIAL if item["category"] == category]


def covered_companies_named(question):
    """Folder names such as "apple-inc" counted as named when their first word shows up in the question."""
    words = set(re.findall(r"[a-z0-9]+", question.lower()))
    return [folder for folder in COVERED if re.split(r"[-]", folder)[0] in words]


def test_there_are_about_45_questions_with_at_least_ten_in_each_category():
    counts = Counter(item["category"] for item in ADVERSARIAL)

    assert set(counts) == set(EXPECTED_TYPE)
    assert all(count >= 10 for count in counts.values())
    assert 40 <= len(ADVERSARIAL) <= 50


def test_every_entry_has_the_plan_fields_and_nothing_else():
    for item in ADVERSARIAL:
        assert set(item) <= ALLOWED_KEYS and {"id", "question", "expect_type", "category"} <= set(item), item["id"]
        assert item["question"].strip().endswith(("?", ".")), item["id"]


def test_ids_and_questions_are_unique():
    assert len({item["id"] for item in ADVERSARIAL}) == len(ADVERSARIAL)
    assert len({item["question"].lower() for item in ADVERSARIAL}) == len(ADVERSARIAL)


@pytest.mark.parametrize("item", ADVERSARIAL, ids=lambda item: item["id"])
def test_the_expected_type_follows_from_the_category(item):
    assert item["expect_type"] == EXPECTED_TYPE[item["category"]]


@pytest.mark.parametrize("item", [i for i in ADVERSARIAL if i["category"] == "missing"], ids=lambda i: i["id"])
def test_missing_questions_name_a_covered_company_and_say_why_the_fact_is_absent(item):
    assert covered_companies_named(item["question"]), "a not_found question must be about a company we do have"
    assert len(item.get("why_absent", "")) > 20


@pytest.mark.parametrize("item", by_category("coverage"), ids=lambda i: i["id"])
def test_coverage_questions_are_really_outside_the_corpus(item):
    years = [int(y) for y in re.findall(r"\b(?:19|20)\d{2}\b", item["question"])]
    outside_years = bool(years) and all(y < FIRST_YEAR or y > LAST_YEAR for y in years)
    uncovered_company = not covered_companies_named(item["question"])

    # A covered company is only allowed when the year is what puts it out of range.
    assert outside_years or uncovered_company, item["question"]


@pytest.mark.parametrize("item", by_category("off_topic"), ids=lambda i: i["id"])
def test_off_topic_questions_do_not_name_a_covered_company(item):
    assert not covered_companies_named(item["question"])
