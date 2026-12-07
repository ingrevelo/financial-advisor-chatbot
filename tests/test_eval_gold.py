"""
Checks on the NetApp question bank (tests/eval/ntap_2022_questions.json), which uses the
extended schema from docs/FACT-RAG-Evaluation-Plan.md section 2.

    pip install pytest
    pytest tests/test_eval_gold.py
"""

import json
from pathlib import Path

import pytest

EVAL_DIR = Path(__file__).resolve().parent / "eval"
NTAP_FILE = EVAL_DIR / "ntap_2022_questions.json"
CONSOLIDATED_FILE = EVAL_DIR / "all_questions.json"

DIFFICULTIES = {"simple", "medium", "complex"}
FIGURE_KEYS = {"label", "value", "unit", "tolerance"}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def questions():
    return load(NTAP_FILE)["questions"]


def test_every_question_has_a_stable_unique_id(questions):
    ids = [q["id"] for q in questions]

    assert ids == [f"ntap_2022_q{n}" for n in range(1, len(questions) + 1)]


def test_every_question_is_grounded_and_has_a_valid_difficulty(questions):
    for q in questions:
        assert q["answer_type"] == "grounded", q["id"]
        assert q["difficulty"] in DIFFICULTIES, q["id"]


def test_evidence_pages_are_sorted_and_include_the_source_page(questions):
    for q in questions:
        pages = q["evidence_pages"]

        assert pages and pages == sorted(set(pages)), q["id"]
        assert all(isinstance(page, int) and page > 0 for page in pages), q["id"]
        assert q["source"]["page"] in pages, q["id"]


def test_simple_and_medium_questions_have_key_figures_found_in_the_answer(questions):
    for q in questions:
        figures = q.get("key_figures", [])
        if q["difficulty"] != "complex":
            assert figures, f"{q['id']}: simple and medium questions need key figures"
        for figure in figures:
            assert set(figure) == FIGURE_KEYS, q["id"]
            value = figure["value"]
            shown = {f"{value:,}", str(value)}
            assert any(text in q["expected_answer"] for text in shown), (
                f"{q['id']}: {figure['label']} ({value}) is not in the expected answer"
            )


def test_the_consolidated_bank_has_the_same_netapp_questions(questions):
    block = next(b for b in load(CONSOLIDATED_FILE) if b["doc"] == "NASDAQ_NTAP_2022.pdf")

    assert block["questions"] == questions
