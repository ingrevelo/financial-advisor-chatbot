"""
Tests for contract B: the RAG pipeline's types, Protocol, errors and entry point
(api/app/rag/contract.py, api/app/rag/conformance.py, api/app/pipeline.py).

    pip install -r api/requirements.txt pytest
    pytest api/tests/test_rag_contract.py

Coroutines run with asyncio.run inside plain test functions, so no async plugin is needed.
"""

import ast
import asyncio
import dataclasses
import re
import sys
import typing
from collections.abc import AsyncGenerator, Sequence
from pathlib import Path

import pytest
from app import pipeline as entry
from app import schemas
from app.rag import (
    RAG_ERROR_CODES,
    ConversationTurn,
    Done,
    PipelineEvent,
    RagError,
    RagPipeline,
    RetrievalFilters,
    Source,
    Sources,
    Token,
)
from app.rag.conformance import ContractViolation, collect_events, validate_event_stream
from app.settings import Settings

API_DIR = Path(__file__).resolve().parents[1]
RAG_DIR = API_DIR / "app" / "rag"

SOURCE = Source(
    company="Apple Inc.",
    ticker="AAPL",
    year=2022,
    page=24,
    source_file="NASDAQ_AAPL_2022.pdf",
    score=0.83,
)


class ScriptedPipeline:
    """Fake pipeline that replays a fixed list of events."""

    def __init__(self, events: Sequence[PipelineEvent]) -> None:
        self.events = list(events)

    async def stream_answer(
        self,
        question: str,
        history: Sequence[ConversationTurn],
        filters: RetrievalFilters | None = None,
    ) -> AsyncGenerator[PipelineEvent, None]:
        for event in self.events:
            yield event

    async def aclose(self) -> None:
        pass


# ---- S4. Conformance helpers ------------------------------------------------


@pytest.mark.parametrize(
    "events",
    [
        pytest.param(
            (
                Token(text="Total net sales were"),
                Token(text=" $394,328 million [1]."),
                Sources(sources=(SOURCE,)),
                Done(answer_type="grounded"),
            ),
            id="grounded",
        ),
        pytest.param(
            (Sources(sources=()), Done(answer_type="not_found")),
            id="not-found-without-text",
        ),
    ],
)
def test_a_scripted_fake_satisfies_the_protocol_and_its_stream_is_valid(events):
    pipeline = ScriptedPipeline(events)
    assert isinstance(pipeline, RagPipeline)
    collected = asyncio.run(collect_events(pipeline, "What were Apple's net sales?"))
    assert collected == list(events)
    assert validate_event_stream(collected) is None


@pytest.mark.parametrize(
    "events, invariant, detail",
    [
        pytest.param(
            [Token(text="x"), Done(answer_type="grounded")],
            "I1",
            "0 Sources events",
            id="no-sources",
        ),
        pytest.param(
            [Sources(sources=()), Token(text="x"), Done(answer_type="grounded")],
            "I1",
            "the event before Done is Token",
            id="sources-before-the-text",
        ),
        pytest.param(
            [Token(text=5), Sources(sources=()), Done(answer_type="grounded")],
            "I2",
            "the text of the Token at index 0 is int",
            id="token-text-not-str",
        ),
        pytest.param([Sources(sources=()), Token(text="x")], "I3", "no Done", id="no-done"),
        pytest.param(
            [Sources(sources=()), Done(answer_type="maybe")],
            "I3",
            "answer_type 'maybe'",
            id="unknown-answer-type",
        ),
    ],
)
def test_validate_event_stream_rejects_each_invariant_violation(events, invariant, detail):
    with pytest.raises(ContractViolation, match=rf"^{invariant} violated: .*{re.escape(detail)}"):
        validate_event_stream(events)


# ---- S3. RagError -----------------------------------------------------------


def test_rag_error_carries_its_code_and_message_and_rejects_an_unknown_code():
    error = RagError("upstream_timeout", "The answer took too long.")
    assert error.code == "upstream_timeout"
    assert error.message == "The answer took too long."
    assert str(error) == "The answer took too long."

    with pytest.raises(ValueError, match=re.escape("unknown RagError code 'internal_error'")):
        RagError("internal_error", "Something failed.")


# ---- S5. Entry point --------------------------------------------------------


def test_build_pipeline_in_real_mode_builds_without_connecting():
    settings = Settings(
        _env_file=None, database_url="postgresql://user:pass@db:5432/app",
        pipeline_mode="real",
        openai_api_key="sk-test",
    )
    pipeline = entry.build_pipeline(settings)

    assert isinstance(pipeline, entry.RagPipeline)
    asyncio.run(pipeline.aclose())
    asyncio.run(pipeline.aclose())  # idempotent


# ---- S6. Compatibility with contract A --------------------------------------


@pytest.mark.parametrize("page, score", [(24, 0.83), (None, None)])
def test_rag_source_converts_to_contract_a_source(page, score):
    source = dataclasses.replace(SOURCE, page=page, score=score)
    model = schemas.Source(**dataclasses.asdict(source))
    assert model.model_dump() == dataclasses.asdict(source)


def test_every_rag_error_code_is_a_contract_a_error_code():
    assert set(RAG_ERROR_CODES) <= set(typing.get_args(schemas.ErrorCode))


# ---- Layering: app.rag is framework-free ------------------------------------


def _imports_outside_rag(source: str, package: tuple[str, ...]) -> list[str]:
    """The modules `source` imports that are neither standard library nor app.rag.

    `package` is the dotted package of the module, used to resolve relative imports.
    """

    def allowed(module: str) -> bool:
        if module == "app.rag" or module.startswith("app.rag."):
            return True
        return module.split(".")[0] in sys.stdlib_module_names

    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level:
            base = package[: len(package) - node.level + 1] if node.level <= len(package) else ()
            modules = [".".join((*base, node.module) if node.module else base) or "."]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module or ""]
        else:
            continue
        found.extend(module for module in modules if not allowed(module))
    return found


def test_rag_modules_import_only_the_standard_library_and_app_rag():
    modules = sorted(RAG_DIR.rglob("*.py"))
    assert {"__init__.py", "contract.py"} <= {path.name for path in modules}
    violations = {}
    for path in modules:
        package = path.relative_to(API_DIR).parent.parts
        outside = _imports_outside_rag(path.read_text(encoding="utf-8"), package)
        if outside:
            violations[path.relative_to(API_DIR).as_posix()] = outside
    assert violations == {}
