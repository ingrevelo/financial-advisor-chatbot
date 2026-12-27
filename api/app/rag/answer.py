"""
The real pipeline (ING-7): contract B over a retriever and a chat model.

For each question:

    0. resolve_filters  the company and year the question (or the conversation) is about
    1. check_scope      a year or ticker outside the reports is refused, nothing is searched
       no company       with no company in the question, the selector or the conversation,
                        nothing is searched: the model refuses an off-topic request, and
                        for any other the assistant asks which company, once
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
from app.rag.mentions import CompanyDirectory, names_a_company, resolve_filters
from app.rag.prompt import (
    AnswerStreamParser,
    PromptMessage,
    build_messages,
    build_scope_check_messages,
)
from app.rag.refusals import (
    COMPANY_NOT_NAMED_TEXTS,
    Refusal,
    check_answer,
    check_retrieval,
    check_scope,
    detect_language,
    refusal_message,
)


# Most words, besides the company and the year, of a reply that only says which company the
# last question was about ("I mean Pega", "for Pegasystems in 2020").
_MAX_REPLY_WORDS = 3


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
        asked_before = bool(history) and history[-1].answer in COMPANY_NOT_NAMED_TEXTS
        if asked_before and self._directory is not None:
            question = _with_the_question_asked_before(question, history[-1], self._directory)
        language = detect_language(question)
        keywords = None  # the words for the full-text search; None = the whole question
        company_known = True  # without a directory the question is not read
        if self._directory is not None:
            filters = resolve_filters(
                question, history, filters, self._directory, self._coverage
            )
            keywords = self._directory.without_mentions(question)
            company_known = filters.ticker is not None or names_a_company(
                question, history, self._directory
            )
        refusal = check_scope(question, filters, self._coverage)
        if refusal is None and not company_known and not asked_before:
            # Asked once: a second question without a company is searched in every report.
            refusal = await self._refusal_without_a_company(question, history)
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
            yield Sources(sources=to_sources([chunks[n - 1] for n in cited], marks=cited))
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

    async def _refusal_without_a_company(
        self, question: str, history: Sequence[ConversationTurn]
    ) -> Refusal:
        """What to reply to a question that names no company: out of scope, or which company.

        The model sorts the question with the scope-check prompt and nothing is searched. An
        off-topic request or one for investment advice ("tell me a joke", "which stock should I
        buy") stays `out_of_scope`. Anything else may be about a report, so the assistant asks
        for the company. Only the header of the reply is read.
        """
        messages = build_scope_check_messages(
            question, history, max_history_turns=self._max_history_turns
        )
        parser = AnswerStreamParser()
        pieces = self._model.stream(messages)
        try:
            async for piece in pieces:
                parser.feed(piece)
                if parser.header_found:
                    break
            else:
                parser.finish()  # the reply is one line: its header ends with the stream
        finally:
            await pieces.aclose()
        if parser.answer_type == "out_of_scope":
            return Refusal("out_of_scope", "model_declared")
        return Refusal("not_found", "company_not_named")

    def _refused(self, refusal: Refusal, language: Literal["en", "es"]) -> tuple[PipelineEvent, ...]:
        text = refusal_message(refusal, language=language, coverage=self._coverage)
        return (Token(text=text), Sources(sources=()), Done(answer_type=refusal.answer_type))


def _with_the_question_asked_before(
    reply: str, asked: ConversationTurn, directory: CompanyDirectory
) -> str:
    """The question to answer after the assistant asked which company it is about.

    A short reply ("Pegasystems", "for Pega in 2020") only names the company, so the question
    that was left unanswered is put before it. A longer reply is a new question and is kept.
    """
    if len(directory.without_mentions(reply).split()) > _MAX_REPLY_WORDS:
        return reply
    return f"{asked.question} ({reply})"


async def _without_header(
    pieces: AsyncGenerator[str, None], parser: AnswerStreamParser
) -> AsyncGenerator[str, None]:
    """The model's text as the user sees it, without the ANSWER_TYPE line."""
    async for piece in pieces:
        yield parser.feed(piece)
    yield parser.finish()
