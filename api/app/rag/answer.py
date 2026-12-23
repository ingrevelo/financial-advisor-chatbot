"""
The real pipeline (ING-7): contract B over a retriever and a chat model.

For each question:

    0. resolve_filters  the company and year the question (or the conversation) is about
    1. check_scope      a year or ticker outside the reports is refused, nothing is searched
    2. retrieve         the best passages
    3. check_retrieval  no passage, or none similar enough, is not_found
    4. generate         the model answers from the passages and cites them as [n]
    5. check_answer     a grounded answer must cite passages that were sent

The first words are held back until they cite a passage, so an answer without
citations is never shown. Refusals use the standard texts of
`app.rag.refusals`. docs/rag-pipeline.md explains both decisions.

This module imports only the standard library and `app.rag`; `app.pipeline`
builds it with the real retriever and model.

Owner: RAG pipeline role.
"""

from collections.abc import AsyncGenerator, Sequence
from typing import Literal, Protocol

from app.rag.citations import extract_citations, to_sources
from app.rag.contract import (
    ConversationTurn,
    Done,
    PipelineEvent,
    RetrievalFilters,
    RetrievedChunk,
    Sources,
    Token,
)
from app.rag.coverage import Coverage
from app.rag.mentions import CompanyDirectory, resolve_filters
from app.rag.prompt import AnswerStreamParser, PromptMessage, build_messages
from app.rag.refusals import (
    Refusal,
    check_answer,
    check_retrieval,
    check_scope,
    detect_language,
    refusal_message,
)


class Retriever(Protocol):
    async def retrieve(
        self, question: str, filters: RetrievalFilters, keywords: str | None = None
    ) -> list[RetrievedChunk]: ...

    async def aclose(self) -> None: ...


class ChatModel(Protocol):
    def stream(self, messages: Sequence[PromptMessage]) -> AsyncGenerator[str, None]: ...

    async def aclose(self) -> None: ...


class AnswerPipeline:
    """A `RagPipeline` that answers from retrieved passages."""

    def __init__(
        self,
        retriever: Retriever,
        model: ChatModel,
        coverage: Coverage,
        *,
        sim_threshold: float,
        max_history_turns: int,
        directory: CompanyDirectory | None = None,
    ) -> None:
        self._retriever = retriever
        self._model = model
        self._coverage = coverage
        self._sim_threshold = sim_threshold
        self._max_history_turns = max_history_turns
        self._directory = directory

    async def stream_answer(
        self,
        question: str,
        history: Sequence[ConversationTurn],
        filters: RetrievalFilters | None = None,
    ) -> AsyncGenerator[PipelineEvent, None]:
        language = detect_language(question)
        keywords = None  # the words for the full-text search; None = the whole question
        if self._directory is not None:
            filters = resolve_filters(
                question, history, filters, self._directory, self._coverage
            )
            keywords = self._directory.without_mentions(question)
        refusal = check_scope(question, filters, self._coverage)
        if refusal is None:
            chunks = await self._retriever.retrieve(
                question, filters or RetrievalFilters(), keywords
            )
            refusal = check_retrieval(chunks, threshold=self._sim_threshold)
        if refusal is not None:
            for event in self._refused(refusal, language):
                yield event
            return

        messages = build_messages(
            question, history, chunks, max_history_turns=self._max_history_turns
        )
        parser = AnswerStreamParser()
        answer = ""
        shown = False  # True once the text so far was sent
        pieces = self._model.stream(messages)
        texts = _without_header(pieces, parser)
        try:
            async for text in texts:
                if parser.answer_type not in (None, "grounded"):
                    break  # a refusal: its standard text replaces the model's
                if not text:
                    continue
                answer += text
                if shown:
                    yield Token(text=text)
                elif check_answer("grounded", extract_citations(answer), len(chunks)) is None:
                    yield Token(text=answer)
                    shown = True
        finally:
            await texts.aclose()
            await pieces.aclose()

        if parser.answer_type != "grounded":
            for event in self._refused(Refusal(parser.answer_type, "model_declared"), language):
                yield event
            return
        cited = extract_citations(answer)
        refusal = check_answer("grounded", cited, len(chunks))
        if refusal is None:
            # Only the passages the answer cites; check_answer made sure each number is in range.
            yield Sources(sources=to_sources([chunks[n - 1] for n in cited]))
            yield Done(answer_type="grounded")
        elif shown:
            # The text is already on screen: only the outcome can still change.
            yield Sources(sources=())
            yield Done(answer_type=refusal.answer_type)
        else:
            for event in self._refused(refusal, language):
                yield event

    async def aclose(self) -> None:
        await self._retriever.aclose()
        await self._model.aclose()

    def _refused(self, refusal: Refusal, language: Literal["en", "es"]) -> tuple[PipelineEvent, ...]:
        text = refusal_message(refusal, language=language, coverage=self._coverage)
        return (Token(text=text), Sources(sources=()), Done(answer_type=refusal.answer_type))


async def _without_header(
    pieces: AsyncGenerator[str, None], parser: AnswerStreamParser
) -> AsyncGenerator[str, None]:
    """The model's text as the user sees it, without the ANSWER_TYPE line."""
    async for piece in pieces:
        yield parser.feed(piece)
    yield parser.finish()
