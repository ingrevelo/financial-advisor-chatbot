"""
Contract B: what the API asks the RAG pipeline and the events it gets back.

The API builds one pipeline at startup and, for each question, iterates the
async stream returned by `RagPipeline.stream_answer`. The stream yields, in
this order:

    Token(text="...")                  zero or more, the answer piece by piece
    Sources(sources=(Source, ...))     exactly once, right before Done (the tuple may be empty)
    Done(answer_type="grounded")       exactly once, last

A failure raises `RagError` from the iterator instead. The API translates each
event to the event of the same name in contract A (api/app/schemas.py), and
each `RagError` to contract A's error with the same code and message.
docs/rag-contract.md explains the contract with examples.

This module imports only the standard library, so offline evaluation scripts
can use it without the API's dependencies.

Owner: RAG pipeline role.
"""

from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, get_args, runtime_checkable

# The outcome of an answer: answered from the reports, not found in them, or
# refused because the request is outside what the assistant answers.
AnswerType = Literal["grounded", "not_found", "out_of_scope"]


# ---- Values -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ConversationTurn:
    """One finished turn of the conversation: the user's question and the answer given."""

    question: str
    answer: str


@dataclass(frozen=True, slots=True)
class RetrievalFilters:
    """Optional retrieval restrictions. `None` means no restriction on that field."""

    ticker: str | None = None
    year: int | None = None


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    """One passage returned by the retriever (a row of `rag.chunks`).

    `score` is the cosine similarity between the question and the passage;
    higher is more relevant. `page` is `None` when the page is unknown.
    """

    content: str
    company: str
    ticker: str
    year: int
    source_file: str
    page: int | None
    score: float


@dataclass(frozen=True, slots=True)
class Source:
    """One citation: a page of an annual report that the answer is based on.

    Field for field the same as contract A's `Source` (api/app/schemas.py), so
    `schemas.Source(**dataclasses.asdict(source))` converts it. `page` is `None`
    when unknown; `score` is the retriever similarity, `None` when there is none.
    `marks` are the `[n]` numbers the answer cites this page with, in ascending order.
    """

    company: str
    ticker: str
    year: int
    page: int | None
    source_file: str
    score: float | None
    marks: tuple[int, ...] = ()


# ---- Stream events ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Sources:
    """The passages the answer cites. Sent exactly once, right before `Done`; may be empty."""

    sources: tuple[Source, ...]


@dataclass(frozen=True, slots=True)
class Token:
    """One piece of the answer, to append to the pieces before it."""

    text: str


@dataclass(frozen=True, slots=True)
class Done:
    """Last event: the answer is complete. `answer_type` is the authoritative outcome."""

    answer_type: AnswerType


PipelineEvent = Sources | Token | Done


# ---- Errors -----------------------------------------------------------------

# The failures the pipeline reports. Each one is also a contract A `ErrorCode`.
RagErrorCode = Literal[
    "pipeline_unavailable",
    "upstream_rate_limited",
    "llm_error",
    "retrieval_error",
    "upstream_timeout",
]
RAG_ERROR_CODES: tuple[RagErrorCode, ...] = get_args(RagErrorCode)


class RagError(Exception):
    """A pipeline failure, reported to the user with the same error code.

    Built as `RagError(code, message)`. `code` is one of `RAG_ERROR_CODES`; any
    other value raises `ValueError`. `message` explains the failure, and
    `str(error)` returns it.
    """

    code: RagErrorCode
    message: str

    def __init__(self, code: RagErrorCode, message: str) -> None:
        if code not in RAG_ERROR_CODES:
            raise ValueError(
                f"unknown RagError code {code!r}; expected one of: {', '.join(RAG_ERROR_CODES)}"
            )
        # Both values in `args`, so the error can be copied and pickled.
        super().__init__(code, message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return self.message


# ---- The pipeline -----------------------------------------------------------


@runtime_checkable
class RagPipeline(Protocol):
    """The RAG pipeline as the API sees it (contract B).

    The API builds one instance at startup with `app.pipeline.build_pipeline`,
    calls `stream_answer` once per question and `aclose` once at shutdown.

    Event order. The iterator returned by `stream_answer` yields:

    - I1. Exactly one `Sources` event, right before `Done`. It holds only the
      passages the answer cites. Its tuple may be empty.
    - I2. Before it, zero or more `Token` events. Concatenating their `text`
      gives the full answer.
    - I3. Last, exactly one `Done` event, carrying the authoritative
      `answer_type`. Nothing follows it.
    - I4. When `Done.answer_type` is not "grounded", the consumer must discard
      the sources it received: a refusal shows no sources. Refusals send the
      refusal text as a `Token` and an empty `Sources`.

    History. `history` is ordered oldest first and contains only finished
    turns. The pipeline never mutates it.

    Errors. A failure raises `RagError` from the iterator, either before the
    first event or mid-stream. After raising, the iterator produces no more
    events.

    Cancellation. The consumer cancels by cancelling the task that iterates or
    by calling `aclose()` on the iterator. The pipeline must then stop
    requesting tokens upstream, release its resources in a `finally` block,
    and never swallow `asyncio.CancelledError`.

    `app.rag.conformance` checks an event stream against I1, I2 and I3.
    """

    def stream_answer(
        self,
        question: str,
        history: Sequence[ConversationTurn],
        filters: RetrievalFilters | None = None,
    ) -> AsyncGenerator[PipelineEvent, None]:
        """Answer `question` as a stream of events, in the order I1 to I3.

        Implement it as an async generator function (`async def` with `yield`).
        The return type is an async generator, not a plain iterator, because
        the consumer may call its `aclose()` to cancel.

        Args:
            question: the user's question, already validated by the API.
            history: the previous finished turns of the conversation, oldest
                first. The pipeline reads it and never mutates it.
            filters: optional retrieval restrictions; `None` means none.

        Raises:
            RagError: from the iterator, before the first event or mid-stream.
        """
        ...

    async def aclose(self) -> None:
        """Release the pipeline's resources at application shutdown.

        Idempotent: calling it again does nothing.
        """
        ...
