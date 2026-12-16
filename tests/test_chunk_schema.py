"""
Checks on the frozen chunk contract (ING-2): scripts/chunk_schema.py validates the
sample chunks in tests/fixtures/chunks_sample.jsonl and rejects malformed ones.

    pytest tests/test_chunk_schema.py

scripts/ is not a package, so the module is loaded by path (same convention the UI
tests use to avoid the api/app package shadowing imports).
"""

import copy
import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE = REPO_ROOT / "tests" / "fixtures" / "chunks_sample.jsonl"


def _load_module(name):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


chunk_schema = _load_module("chunk_schema")


def _sample_chunks():
    lines = [ln for ln in SAMPLE.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return [json.loads(ln) for ln in lines]


def test_the_sample_file_has_several_chunks():
    chunks = _sample_chunks()
    assert len(chunks) >= 4
    # Coverage of the interesting flags, so the fixture exercises the schema.
    assert any(c["is_table"] for c in chunks)
    assert any(c["is_ocr"] for c in chunks)
    assert any("section" not in c for c in chunks)  # the optional field is truly optional
    assert any(c.get("statement_type") for c in chunks)  # statement_type exercised on a table chunk


def test_every_sample_chunk_is_valid():
    for chunk in _sample_chunks():
        assert chunk_schema.validate_chunk(chunk) == [], chunk["chunk_id"]
        assert chunk_schema.is_valid_chunk(chunk)


def test_a_missing_required_field_is_reported():
    chunk = _sample_chunks()[0]
    del chunk["page"]
    errors = chunk_schema.validate_chunk(chunk)
    assert any("page" in e for e in errors)


def test_a_boolean_is_not_accepted_where_an_int_is_required():
    chunk = _sample_chunks()[0]
    chunk["page"] = True  # bool is a subclass of int, but must be rejected here
    errors = chunk_schema.validate_chunk(chunk)
    assert any("page" in e for e in errors)


def test_an_int_is_not_accepted_where_a_boolean_is_required():
    chunk = _sample_chunks()[0]
    chunk["is_table"] = 1
    errors = chunk_schema.validate_chunk(chunk)
    assert any("is_table" in e for e in errors)


def test_unknown_fields_are_rejected():
    chunk = _sample_chunks()[0]
    chunk["pagina"] = 40  # typo for "page"
    errors = chunk_schema.validate_chunk(chunk)
    assert any("pagina" in e for e in errors)


def test_value_rules_catch_empty_text_and_bad_page_and_year():
    chunk = _sample_chunks()[0]
    chunk["text"] = "   "
    chunk["page"] = 0
    chunk["year"] = 1000
    errors = chunk_schema.validate_chunk(chunk)
    assert any("text" in e for e in errors)
    assert any("page" in e for e in errors)
    assert any("year" in e for e in errors)


@pytest.mark.parametrize("bad", [None, 42, "a string", ["list"]])
def test_non_objects_are_rejected(bad):
    assert chunk_schema.validate_chunk(bad)  # non-empty error list


def test_statement_type_valid_value_is_accepted():
    chunk = next(c for c in _sample_chunks() if c["is_table"])
    chunk["statement_type"] = "cash_flow"
    assert chunk_schema.validate_chunk(chunk) == []


def test_statement_type_unknown_value_is_rejected():
    chunk = next(c for c in _sample_chunks() if c["is_table"])
    chunk["statement_type"] = "profit_and_loss"  # not in the controlled set
    errors = chunk_schema.validate_chunk(chunk)
    assert any("statement_type" in e for e in errors)


def test_statement_type_only_applies_to_table_chunks():
    chunk = next(c for c in _sample_chunks() if not c["is_table"])
    chunk["statement_type"] = "income_statement"  # valid value, but not a table chunk
    errors = chunk_schema.validate_chunk(chunk)
    assert any("statement_type" in e for e in errors)
