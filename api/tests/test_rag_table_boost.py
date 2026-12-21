"""
Tests for the table boost (api/app/rag/table_boost.py).

    pip install -r api/requirements.txt pytest
    pytest api/tests/test_rag_table_boost.py
"""

import pytest
from app.rag.table_boost import TABLE_BOOST, boost_tables, classify_question


@pytest.mark.parametrize(
    "question, expected",
    [
        ("What were Apple's net sales in 2022?", "income_statement"),
        ("How much revenue did NetApp report?", "income_statement"),
        ("What was Microsoft's EPS in 2021?", "income_statement"),
        ("¿Cuánto facturó Apple en 2022?", "income_statement"),
        ("¿Cuál fue la utilidad neta de Cisco?", "income_statement"),
        ("What were the total assets of Pegasystems?", "balance_sheet"),
        ("How much long-term debt does Cisco have?", "balance_sheet"),
        ("¿Cuánta deuda tiene Apple?", "balance_sheet"),
        ("What was the cash flow from operating activities?", "cash_flow"),
        ("How much did Apple spend on capital expenditures?", "cash_flow"),
        ("¿Cuál fue el flujo de caja de Microsoft?", "cash_flow"),
        ("What was total stockholders' equity?", "equity"),
        ("What was total stockholders\u2019 equity?", "equity"),
        ("How much did Apple pay in dividends?", "equity"),
        ("¿Hubo recompras de acciones?", "equity"),
    ],
)
def test_question_about_one_statement_gets_its_class(question, expected):
    assert classify_question(question) == expected


@pytest.mark.parametrize(
    "question",
    [
        "What are the main risk factors for NetApp?",
        "Who is the CEO of Apple?",
        "Describe Microsoft's cloud strategy.",
        "",
        # Two classes: no boost, so neither statement's tables are favoured.
        "Compare Apple's revenue with its total debt.",
        # "sales" must not match inside another word.
        "How many wholesalers does the company use?",
    ],
)
def test_question_without_a_single_class_gets_none(question):
    assert classify_question(question) is None


def test_boost_moves_a_matching_table_up():
    fused = [("text", 0.085), ("risk", 0.080), ("table", 0.070)]
    types = {"table": "income_statement"}
    result = boost_tables(fused, types, "income_statement")
    assert [chunk_id for chunk_id, _ in result] == ["table", "text", "risk"]
    assert dict(result)["table"] == pytest.approx(0.070 + TABLE_BOOST)


def test_boost_ignores_tables_of_another_statement_and_text_chunks():
    fused = [("text", 0.085), ("balance", 0.070)]
    types = {"balance": "balance_sheet", "text": None}
    assert boost_tables(fused, types, "income_statement") == fused


def test_boost_amount_can_be_passed():
    fused = [("text", 0.085), ("table", 0.070)]
    result = boost_tables(fused, {"table": "cash_flow"}, "cash_flow", boost=0.01)
    assert [chunk_id for chunk_id, _ in result] == ["text", "table"]


def test_ties_keep_the_fused_order():
    fused = [("a", 0.05), ("b", 0.05)]
    assert boost_tables(fused, {}, "equity") == fused
