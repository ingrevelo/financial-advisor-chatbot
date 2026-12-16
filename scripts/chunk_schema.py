"""
Frozen contract for a single chunk — the interface between chunking (fase 3, ING-3)
and indexing (fase 4, ING-5). See docs/FACT-Chunk-Schema.md and
docs/FACT-Ingestion-Proposal.md (section 4).

Stdlib only on purpose: both the chunker and the indexer import validate_chunk()
without pulling heavy dependencies, and the test suite can validate sample chunks
in CI (which installs only the ui/api/auth requirements).
"""

from __future__ import annotations

from typing import Any

# Bump when the chunk contract changes in a breaking way.
CHUNK_SCHEMA_VERSION = "1.0"

# Required fields and their expected Python types (after json.loads).
REQUIRED_FIELDS: dict[str, tuple[type, ...]] = {
    "chunk_id": (str,),      # stable + unique, convention: "{ticker_lower}_{year}_p{page}_c{nn}"
    "text": (str,),          # the chunk body (table rows arrive linearized "label: value (year)")
    "company": (str,),       # e.g. "NetApp, Inc."
    "ticker": (str,),        # e.g. "NTAP"
    "year": (int,),          # fiscal year of the 10-K
    "page": (int,),          # 1-based source page; needed to cite and for evidence_pages
    "source_file": (str,),   # original PDF name, e.g. "NASDAQ_NTAP_2022.pdf"
    "is_table": (bool,),     # True when the chunk is a (linearized) financial table
    "is_ocr": (bool,),       # True when the text came from OCR (scanned page)
}

# Optional fields (present only with structural parsing of 10-K Items).
OPTIONAL_FIELDS: dict[str, tuple[type, ...]] = {
    "section": (str,),         # e.g. "Item 8 - Financial Statements"
    "statement_type": (str,),  # which financial statement a table is; routes the gated table boost (ING-6)
}

ALLOWED_FIELDS = set(REQUIRED_FIELDS) | set(OPTIONAL_FIELDS)

# Allowed values for the optional statement_type. Only meaningful on table chunks
# (is_table=true); lets the retriever route its gated table boost by statement type,
# e.g. send a cash-flow question to cash_flow tables. Captured at ingestion time so the
# ~198 PDFs don't need reprocessing to add it later.
STATEMENT_TYPES = frozenset(
    {"income_statement", "balance_sheet", "cash_flow", "equity", "other"}
)

_MIN_YEAR, _MAX_YEAR = 1990, 2100


def _type_names(types: tuple[type, ...]) -> str:
    return " or ".join(t.__name__ for t in types)


def _matches(value: Any, types: tuple[type, ...]) -> bool:
    """Type check that keeps bool and int distinct (bool is a subclass of int)."""
    if bool in types:
        return isinstance(value, bool)
    if int in types:
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, types)


def validate_chunk(chunk: Any) -> list[str]:
    """Return a list of human-readable errors for one chunk (empty list = valid).

    Checks presence and type of every required field, the type of any known
    optional field, rejects unknown fields, and applies a few value rules
    (non-empty text/chunk_id, page >= 1, year within a sane range, and
    statement_type within the allowed set and only on table chunks). Pure and
    dependency-free so it can run anywhere in the pipeline.
    """
    if not isinstance(chunk, dict):
        return [f"chunk must be an object, got {type(chunk).__name__}"]

    errors: list[str] = []

    for field, types in REQUIRED_FIELDS.items():
        if field not in chunk:
            errors.append(f"missing required field '{field}'")
        elif not _matches(chunk[field], types):
            errors.append(
                f"field '{field}' must be {_type_names(types)}, got {type(chunk[field]).__name__}"
            )

    for field, types in OPTIONAL_FIELDS.items():
        if field in chunk and not _matches(chunk[field], types):
            errors.append(
                f"optional field '{field}' must be {_type_names(types)}, got {type(chunk[field]).__name__}"
            )

    for field in chunk:
        if field not in ALLOWED_FIELDS:
            errors.append(f"unknown field '{field}'")

    # Value rules (only when the field is present and already well-typed).
    if isinstance(chunk.get("text"), str) and not chunk["text"].strip():
        errors.append("field 'text' must not be empty")
    if isinstance(chunk.get("chunk_id"), str) and not chunk["chunk_id"].strip():
        errors.append("field 'chunk_id' must not be empty")
    if _matches(chunk.get("page"), (int,)) and chunk["page"] < 1:
        errors.append("field 'page' must be >= 1")
    if _matches(chunk.get("year"), (int,)) and not (_MIN_YEAR <= chunk["year"] <= _MAX_YEAR):
        errors.append(f"field 'year' looks out of range ({_MIN_YEAR}-{_MAX_YEAR})")
    statement_type = chunk.get("statement_type")
    if isinstance(statement_type, str):
        if statement_type not in STATEMENT_TYPES:
            errors.append(f"field 'statement_type' must be one of {sorted(STATEMENT_TYPES)}")
        if chunk.get("is_table") is False:
            errors.append("field 'statement_type' only applies to table chunks (is_table=true)")

    return errors


def is_valid_chunk(chunk: Any) -> bool:
    """Convenience boolean wrapper around validate_chunk()."""
    return not validate_chunk(chunk)
