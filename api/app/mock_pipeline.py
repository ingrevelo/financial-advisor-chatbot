"""
Mock RAG pipeline (PIPELINE_MODE=mock): sample sources and tokens through
contract B, without OpenAI or the database.

A question containing a marker simulates a failure (see docs/api.md):

    mock:<code>             fails before the first event
    mock:<code>:midstream   fails after the sources and the first token

<code> is one of RAG_ERROR_CODES, or internal_error for an exception that is
not a RagError. A question ending in mock:out_of_scope or mock:not_found gets
that refusal: no sources, the refusal text and that answer_type.

Owner: API role.
"""

import asyncio
import re
from collections.abc import AsyncGenerator, Sequence

from app.rag import (
    RAG_ERROR_CODES,
    ConversationTurn,
    Done,
    PipelineEvent,
    RagError,
    RetrievalFilters,
    Source,
    Sources,
    Token,
)
from app.rag.refusals import NOT_FOUND_EN, OUT_OF_SCOPE_EN

DELAY_S = 0.05  # pause before each event, so the UI sees the answer arrive

_MARKER = re.compile(rf"mock:({'|'.join((*RAG_ERROR_CODES, 'internal_error'))})(:midstream)?$")

_REFUSALS = {
    "out_of_scope": OUT_OF_SCOPE_EN.format(min_year=2019, max_year=2022),  # sample years
    "not_found": NOT_FOUND_EN,
}
_REFUSAL_MARKER = re.compile(rf"mock:({'|'.join(_REFUSALS)})$")

_SOURCES = Sources(
    sources=(
        Source(
            company="Apple Inc.",
            ticker="AAPL",
            year=2022,
            page=24,
            source_file="NASDAQ_AAPL_2022.pdf",
            score=None,
        ),
    )
)

_TOKENS = (
    "Total net sales ",
    "were $394,328 million ",
    "in fiscal year 2022, ",
    "up 8% from fiscal year 2021.",
)


def _failure(code: str) -> Exception:
    message = f"Simulated {code} (mock pipeline)."
    return RagError(code, message) if code in RAG_ERROR_CODES else RuntimeError(message)


class MockPipeline:
    """A `RagPipeline` that always answers with the same sample answer."""

    async def stream_answer(
        self,
        question: str,
        history: Sequence[ConversationTurn],
        filters: RetrievalFilters | None = None,
    ) -> AsyncGenerator[PipelineEvent, None]:
        marker = _MARKER.search(question)
        events = (_SOURCES, *map(Token, _TOKENS), Done("grounded"))
        if refusal := _REFUSAL_MARKER.search(question):
            answer_type = refusal.group(1)
            events = (Sources(sources=()), Token(_REFUSALS[answer_type]), Done(answer_type))
        if marker:
            code, midstream = marker.groups()
            events = events[:2] if midstream else ()
        for event in events:
            await asyncio.sleep(DELAY_S)
            yield event
        if marker:
            raise _failure(code)

    async def aclose(self) -> None:
        pass
