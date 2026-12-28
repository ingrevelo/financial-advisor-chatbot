"""
Tests for RAG-2: the system prompt, the context, the chat messages, the answer stream parser
and the citations (api/app/rag/prompt.py, api/app/rag/citations.py).

    pip install -r api/requirements.txt pytest
    pytest api/tests/test_rag_prompt.py

The companies and figures below are invented.
"""

import dataclasses
import json
import math
import re
from collections.abc import Iterable

import pytest
from app.rag import ConversationTurn, RetrievedChunk, Source
from app.rag.citations import extract_citations, to_sources
from app.rag.prompt import (
    SCOPE_CHECK_PROMPT,
    SYSTEM_PROMPT,
    AnswerStreamParser,
    PromptMessage,
    build_messages,
    build_scope_check_messages,
    format_context,
)


def _chunk(
    *,
    content: str = "Total revenue was $4,812.5 million in fiscal 2021.",
    company: str = "Halvern Networks Inc.",
    ticker: str = "HLVN",
    year: int = 2021,
    source_file: str = "NASDAQ_HLVN_2021.pdf",
    page: int | None = 38,
    score: float = 0.8,
) -> RetrievedChunk:
    return RetrievedChunk(
        content=content,
        company=company,
        ticker=ticker,
        year=year,
        source_file=source_file,
        page=page,
        score=score,
    )


def _source(chunk: RetrievedChunk) -> Source:
    return Source(
        company=chunk.company,
        ticker=chunk.ticker,
        year=chunk.year,
        page=chunk.page,
        source_file=chunk.source_file,
        score=chunk.score,
    )


def _parse(pieces: Iterable[str]) -> tuple[str, AnswerStreamParser]:
    """Feed `pieces` to a new parser, finish it, and return everything it forwarded."""
    parser = AnswerStreamParser()
    forwarded = "".join(parser.feed(piece) for piece in pieces) + parser.finish()
    return forwarded, parser


# ---- S8. System prompt ------------------------------------------------------


def test_system_prompt_examples_are_one_grounded_answer_and_one_refusal_per_category():
    # Grounded, then advice, coverage and off-topic (out_of_scope), then missing data.
    replies = re.findall(r"<reply>\n(.*?)\n</reply>", SYSTEM_PROMPT, flags=re.DOTALL)
    parsed = []
    for reply in replies:
        answer, parser = _parse([reply])
        assert parser.header_found
        parsed.append((parser.answer_type, extract_citations(answer)))
    assert parsed == [
        ("grounded", (1, 2)),
        ("out_of_scope", ()),
        ("out_of_scope", ()),
        ("out_of_scope", ()),
        ("not_found", ()),
    ]


def test_system_prompt_prefers_grounded_component_figures_over_not_found_for_synthesis():
    assert "Never invent, estimate or calculate a figure." in SYSTEM_PROMPT
    assert "do not reply not_found" in SYSTEM_PROMPT
    assert "answer\ngrounded by giving the reported component figures or facts" in SYSTEM_PROMPT


def test_system_prompt_answers_the_part_of_a_question_the_passages_cover():
    # "total and split by country" when the report gives the total and a split by region.
    assert "answer only part of a multi-part question" in SYSTEM_PROMPT
    assert "say which part they do not state" in SYSTEM_PROMPT
    assert "The missing part alone is never a reason to reply not_found." in SYSTEM_PROMPT


# ---- S9. Context formatting -------------------------------------------------

REVENUE = _chunk(
    content="Total revenue was $4,812.5 million in fiscal 2021.", page=38, score=0.62
)
EMPLOYEES = _chunk(
    content="As of June 30, 2021, we had approximately 9,400 employees.", page=12, score=0.91
)
OTHER_COMPANY = _chunk(
    content="Net income was $310.0 million.",
    company="Quorvia Software Corp.",
    ticker="QRVS",
    year=2019,
    source_file="NASDAQ_QRVS_2019.pdf",
    page=7,
    score=0.55,
)


def test_format_context_numbers_several_chunks_in_the_given_order():
    assert format_context([REVENUE, EMPLOYEES, OTHER_COMPANY]) == (
        "[1] Halvern Networks Inc. (HLVN) | fiscal year 2021 | page 38 | NASDAQ_HLVN_2021.pdf\n"
        "Total revenue was $4,812.5 million in fiscal 2021.\n"
        "\n"
        "[2] Halvern Networks Inc. (HLVN) | fiscal year 2021 | page 12 | NASDAQ_HLVN_2021.pdf\n"
        "As of June 30, 2021, we had approximately 9,400 employees.\n"
        "\n"
        "[3] Quorvia Software Corp. (QRVS) | fiscal year 2019 | page 7 | NASDAQ_QRVS_2019.pdf\n"
        "Net income was $310.0 million."
    )


# ---- S10. Message building --------------------------------------------------

QUESTION = "And how many employees did it have?"
CHUNKS = (REVENUE, EMPLOYEES)
HISTORY = (
    ConversationTurn(question="Who audits Halvern Networks?", answer="Reed & Lowe LLP [2]."),
    ConversationTurn(question="Since when?", answer="Since 2011 [1]."),
    ConversationTurn(question="What was its revenue?", answer="$4,812.5 million [1]."),
)


@pytest.mark.parametrize(
    "max_history_turns, kept", [(2, HISTORY[1:]), (0, ())], ids=["last-2-turns", "no-turns"]
)
def test_build_messages_sends_the_system_prompt_then_the_last_turns_then_the_question(
    max_history_turns, kept
):
    messages = build_messages(QUESTION, HISTORY, CHUNKS, max_history_turns=max_history_turns)

    past_turns = []
    for turn in kept:  # oldest first; past turns carry no context
        past_turns.append(PromptMessage(role="user", content=turn.question))
        past_turns.append(PromptMessage(role="assistant", content=turn.answer))
    assert messages[0] == PromptMessage(role="system", content=SYSTEM_PROMPT)
    assert messages[1:-1] == past_turns
    assert messages[-1] == PromptMessage(
        role="user",
        content=(
            f"<context>\n{format_context(CHUNKS)}\n</context>\n\n"
            f"<question>\n{QUESTION}\n</question>"
        ),
    )


# ---- S13. Answer stream parser ----------------------------------------------


def test_parser_reads_a_header_split_character_by_character():
    output = "ANSWER_TYPE: not_found\n\nThe passages do not say."
    parser = AnswerStreamParser()
    forwarded, types = [], []
    for char in output:
        forwarded.append(parser.feed(char))
        types.append(parser.answer_type)

    header_end = output.index("\n")
    answer_start = output.index("The")
    assert types == [None] * header_end + ["not_found"] * (len(output) - header_end)
    assert forwarded[:answer_start] == [""] * answer_start
    assert "".join(forwarded) + parser.finish() == "The passages do not say."
    assert parser.header_found


# Header forms a model may drift into. A form the parser misses is shown to the user.
@pytest.mark.parametrize(
    "output, answer_type",
    [
        ("**ANSWER_TYPE: grounded**\n\nText.", "grounded"),
        ("ANSWER TYPE: grounded\n\nText.", "grounded"),
        ("ANSWER_TYPE: Not Found\n\nText.", "not_found"),
        ("\nANSWER_TYPE: not_found\n\nText.", "not_found"),
        ("**ANSWER_TYPE:** `not_found`\n\nText.", "not_found"),
    ],
    ids=[
        "bold",
        "key-with-space",
        "value-with-space-and-capitals",
        "blank-first-line",
        "decoration-next-to-the-colon",
    ],
)
def test_parser_reads_a_header_written_with_model_drift(output, answer_type):
    forwarded, parser = _parse([output])
    assert forwarded == "Text."
    assert parser.header_found
    assert parser.answer_type == answer_type


@pytest.mark.parametrize(
    "output, expected",
    [
        ("\n\nRevenue fell [1].\n\nIt fell [2].", "Revenue fell [1].\n\nIt fell [2]."),
        ("Revenue fell [1].", "Revenue fell [1]."),  # no newline: only `finish` can return it
        ("", ""),
    ],
    ids=["first-line-is-not-a-header", "short-reply-without-a-newline", "empty-stream"],
)
def test_parser_without_a_header_forwards_the_output_char_by_char_as_grounded(output, expected):
    forwarded, parser = _parse(list(output))
    assert forwarded == expected  # only the leading blank lines are dropped
    assert not parser.header_found
    assert parser.answer_type == "grounded"  # provisional: the citation check decides later


# ---- S11. Sources -----------------------------------------------------------


def test_to_sources_keeps_one_source_per_page_with_the_best_score():
    page_38 = _chunk(page=38, score=0.61)
    page_38_better = _chunk(page=38, score=0.87)
    page_12 = _chunk(page=12, score=0.74)
    page_12_worse = _chunk(page=12, score=0.52)

    sources = to_sources([page_38, page_12, page_38_better, page_12_worse])

    assert sources == (_source(page_38_better), _source(page_12))


def test_to_sources_never_takes_a_nan_score_and_reports_it_as_none():
    alone = _chunk(page=12, score=math.nan)
    finite = _chunk(page=38, score=0.4)

    # The NaN chunk of page 38 comes first: the finite score that follows must still win.
    sources = to_sources([_chunk(page=38, score=math.nan), alone, finite])

    assert sources == (_source(finite), dataclasses.replace(_source(alone), score=None))
    json.dumps([dataclasses.asdict(source) for source in sources], allow_nan=False)


def test_to_sources_keeps_every_mark_of_a_page():
    page_9 = _chunk(page=9, score=0.5)
    page_37 = _chunk(page=37)
    page_9_better = _chunk(page=9, score=0.9)

    sources = to_sources([page_9, page_37, page_9_better], marks=(2, 3, 5))

    assert [(s.page, s.marks) for s in sources] == [(9, (2, 5)), (37, (3,))]


# ---- S12. Citation extraction -----------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Revenue grew 10% [3][1][3].", (1, 3)),  # also unique and ascending
        ("Revenue grew 10% [1, 3].", (1, 3)),
        ("Revenue grew 10% [1; 3].", (1, 3)),
        ("Revenue grew 10% [1-3] and margins rose [5–6].", (1, 2, 3, 5, 6)),
    ],
    ids=["adjacent", "comma", "semicolon", "hyphen-and-en-dash-ranges"],
)
def test_extract_citations_reads_each_recognised_form(text, expected):
    assert extract_citations(text) == expected


def test_scope_check_messages_hold_the_question_and_no_context():
    history = [ConversationTurn("Tell me a joke.", "I only answer about annual reports.")]

    messages = build_scope_check_messages(
        "How much cash sits outside the US?", history, max_history_turns=5
    )

    assert messages == [
        PromptMessage("system", SCOPE_CHECK_PROMPT),
        PromptMessage("user", "Tell me a joke."),
        PromptMessage("assistant", "I only answer about annual reports."),
        PromptMessage("user", "<question>\nHow much cash sits outside the US?\n</question>"),
    ]


def test_scope_check_messages_reject_a_negative_history_limit():
    with pytest.raises(ValueError):
        build_scope_check_messages("Tell me a joke.", [], max_history_turns=-1)
