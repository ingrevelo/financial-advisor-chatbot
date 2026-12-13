"""
Mock RAG pipeline (PIPELINE_MODE=mock): sample sources and tokens through
contract B, without OpenAI or the database.

A question containing a marker simulates a failure (see docs/api.md):

    mock:<code>             fails before the first event
    mock:<code>:midstream   fails after the sources and the first token

<code> is one of RAG_ERROR_CODES, or internal_error for an exception that is
not a RagError.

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

DELAY_S = 0.05  # pause before each event, so the UI sees the answer arrive

_MARKER = re.compile(rf"mock:({'|'.join((*RAG_ERROR_CODES, 'internal_error'))})(:midstream)?$")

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
