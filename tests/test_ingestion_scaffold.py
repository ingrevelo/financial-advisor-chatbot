"""
Guard rails for the ingestion scaffold (ING-1/ING-3/ING-5):

  - the three scripts import with stdlib only (heavy deps stay lazy, so CI — which
    does not install the ingestion stack — can collect them);
  - the agreed public functions exist and are documented;
  - the not-yet-implemented functions raise NotImplementedError (the implementer
    replaces these with real behavioural tests when they land each function);
  - index_documents.load_chunks() actually loads and validates sample chunks.

    pytest tests/test_ingestion_scaffold.py
"""

import inspect
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "scripts"
FIXTURES = REPO_ROOT / "tests" / "fixtures"

# scripts/ is not a package; put it on sys.path so the modules (and their internal
# `from chunk_schema import ...`) resolve the same way `python scripts/x.py` does.
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import chunk_schema  # noqa: E402
import extract_text  # noqa: E402
import index_documents  # noqa: E402
import preprocess  # noqa: E402

SKELETONS = [
    (extract_text, ["extract_document", "extract_corpus"]),
    (preprocess, ["clean_document", "chunk_document", "chunk_corpus"]),
    (index_documents, ["embed_chunks", "upsert_chunks", "index_corpus"]),
]
# index_documents is implemented (ING-5): its behaviour is tested in
# tests/test_index_documents.py, so only the scripts still to write must raise.
IMPLEMENTED = {index_documents, extract_text, preprocess}
_SKELETON_FUNCS = [(mod, name) for mod, names in SKELETONS if mod not in IMPLEMENTED for name in names]


def test_the_three_scripts_import_with_stdlib_only():
    # Reaching this line means importing the scripts pulled no heavy dependency
    # (fitz / pdfplumber / haystack / openai / psycopg) at module-import time.
    assert extract_text and preprocess and index_documents and chunk_schema


def test_expected_public_functions_exist_and_are_documented():
    for mod, names in SKELETONS:
        for name in names:
            fn = getattr(mod, name, None)
            assert callable(fn), f"{mod.__name__}.{name} is missing"
            assert (fn.__doc__ or "").strip(), f"{mod.__name__}.{name} needs a docstring"


def _call_with_dummies(fn):
    """Call fn supplying a harmless dummy for each required positional arg.

    The skeletons raise on their first line, before touching the arguments, so the
    dummy values are never used.
    """
    args = []
    for p in inspect.signature(fn).parameters.values():
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        if p.default is inspect.Parameter.empty:
            args.append(Path("dummy"))
    fn(*args)


@pytest.mark.parametrize("mod,name", _SKELETON_FUNCS)
def test_skeleton_functions_raise_not_implemented(mod, name):
    with pytest.raises(NotImplementedError):
        _call_with_dummies(getattr(mod, name))


def test_index_documents_header_mentions_pgvector_not_pinecone():
    # The old stub still named "Pinecone or ElasticSearch"; the store is pgvector.
    doc = (index_documents.__doc__ or "").lower()
    assert "pgvector" in doc
    assert "pinecone" not in doc and "elasticsearch" not in doc


def test_load_chunks_reads_and_validates_the_sample_fixture():
    chunks = index_documents.load_chunks(FIXTURES)
    assert len(chunks) >= 4
    assert all(chunk_schema.is_valid_chunk(c) for c in chunks)


def test_load_chunks_rejects_an_invalid_chunk(tmp_path):
    (tmp_path / "bad.jsonl").write_text('{"chunk_id": "x"}\n', encoding="utf-8")
    with pytest.raises(ValueError):
        index_documents.load_chunks(tmp_path)
