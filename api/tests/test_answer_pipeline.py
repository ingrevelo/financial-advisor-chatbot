"""
Tests for the real pipeline's flow (api/app/rag/answer.py): gates, streaming,
citation check and cancellation. The retriever and the model are fakes.

    pytest api/tests/test_answer_pipeline.py
"""

import asyncio
from pathlib import Path

import pytest
from app.rag import (
    ConversationTurn,
    Done,
    RagError,
    RagPipeline,
    RetrievalFilters,
    RetrievedChunk,
    Sources,
    Token,
)
from app.rag.answer import AnswerPipeline
from app.rag.conformance import collect_events, validate_event_stream
from app.rag.coverage import Coverage
from app.rag.mentions import CompanyDirectory
from app.rag.prompt import SCOPE_CHECK_PROMPT
from app.rag.refusals import (
    COMPANY_NOT_NAMED_EN,
    COMPANY_NOT_NAMED_ES,
    NOT_FOUND_EN,
    NOT_FOUND_ES,
    OUT_OF_SCOPE_EN,
    OUT_OF_SCOPE_ES,
)

COVERAGE = Coverage(tickers=frozenset({"NTAP"}), years=frozenset(range(2016, 2023)))
TECH_COMPANIES_CSV = Path(__file__).resolve().parents[2] / "scripts" / "tech_companies.csv"
GROUNDED = "ANSWER_TYPE: grounded\n\n"


def chunk(page=30, score=0.8):
    return RetrievedChunk(
        content="Net revenues were $6.3 billion in fiscal 2022.",
        company="NetApp, Inc.",
        ticker="NTAP",
        year=2022,
        source_file="NASDAQ_NTAP_2022.pdf",
        page=page,
        score=score,
    )


class FakeRetriever:
    def __init__(self, chunks=(), error=None):
        self.chunks = list(chunks)
        self.error = error
        self.calls = []
        self.keywords = []
        self.closed = 0

    async def retrieve(self, question, filters, keywords=None):
        self.calls.append((question, filters))
        self.keywords.append(keywords)
        if self.error is not None:
            raise self.error
        return self.chunks

    async def aclose(self):
        self.closed += 1


class FakeModel:
    """Streams `pieces`, then raises `error` if there is one."""

    def __init__(self, *pieces, error=None):
        self.pieces = pieces
        self.error = error
        self.calls = []
        self.sent = 0
        self.stream_closed = False
        self.closed = 0

    async def stream(self, messages):
        self.calls.append(messages)
        try:
            for piece in self.pieces:
                self.sent += 1
                yield piece
            if self.error is not None:
                raise self.error
        finally:
            self.stream_closed = True

    async def aclose(self):
        self.closed += 1


def pipeline(retriever=None, model=None, sim_threshold=-1.0, max_history_turns=5):
    return AnswerPipeline(
        retriever if retriever is not None else FakeRetriever([chunk()]),
        model if model is not None else FakeModel(GROUNDED, "Revenue was $6.3 billion [1]."),
        COVERAGE,
        sim_threshold=sim_threshold,
        max_history_turns=max_history_turns,
    )


def answer(subject, question="What were NetApp's revenues?", history=(), filters=None):
    events = asyncio.run(collect_events(subject, question, history, filters))
    validate_event_stream(events)
    return events


def text_of(events):
    return "".join(e.text for e in events if isinstance(e, Token))


def test_it_is_a_rag_pipeline():
    assert isinstance(pipeline(), RagPipeline)


def test_a_grounded_answer_sends_its_sources_and_the_text_without_the_header():
    model = FakeModel("ANSWER_TYPE: gro", "unded\n\nRevenue was ", "$6.3 billion [1].", " It grew.")

    events = answer(pipeline(model=model))

    [source] = events[-2].sources
    assert (source.ticker, source.page, source.score) == ("NTAP", 30, 0.8)
    assert text_of(events) == "Revenue was $6.3 billion [1]. It grew."
    assert events[-1] == Done("grounded")
    assert model.stream_closed


def test_text_is_held_until_the_first_citation_and_streamed_after_it():
    model = FakeModel(GROUNDED, "Revenue ", "was $6.3 billion", " [1].", " It ", "grew.")

    events = answer(pipeline(model=model))

    assert [e.text for e in events if isinstance(e, Token)] == [
        "Revenue was $6.3 billion [1].",
        " It ",
        "grew.",
    ]


@pytest.mark.parametrize(
    "reply",
    [
        "Revenue was $6.3 billion.",  # no citation
        "Revenue was $6.3 billion [7].",  # only one passage was sent
    ],
)
def test_an_answer_without_a_valid_citation_is_never_shown(reply):
    events = answer(pipeline(model=FakeModel(GROUNDED, reply)))

    assert events == [Token(NOT_FOUND_EN), Sources(()), Done("not_found")]


def test_an_invalid_citation_after_a_valid_one_downgrades_the_answer():
    model = FakeModel(GROUNDED, "Revenue was $6.3 billion [1].", " Margin was 66% [9].")

    events = answer(pipeline(model=model))

    assert text_of(events) == "Revenue was $6.3 billion [1]. Margin was 66% [9]."
    assert events[-1] == Done("not_found")


def test_a_reply_without_header_still_needs_citations():
    events = answer(pipeline(model=FakeModel("Revenue was $6.3 billion [1].")))

    assert text_of(events) == "Revenue was $6.3 billion [1]."
    assert events[-1] == Done("grounded")


def test_a_refusal_from_the_model_uses_the_standard_text_and_stops_the_model():
    model = FakeModel("ANSWER_TYPE: not_found\n\n", "I could not ", "find it.")

    events = answer(pipeline(model=model))

    assert events == [Token(NOT_FOUND_EN), Sources(()), Done("not_found")]
    assert model.sent == 1
    assert model.stream_closed


def test_a_refusal_answers_in_the_language_of_the_question():
    model = FakeModel("ANSWER_TYPE: out_of_scope\n\nNo doy consejos.")

    events = answer(pipeline(model=model), "¿Me conviene comprar acciones de NetApp?")

    assert text_of(events) == OUT_OF_SCOPE_ES.format(min_year=2016, max_year=2022)
    assert events[-1] == Done("out_of_scope")


def test_a_year_outside_the_reports_is_refused_without_searching():
    retriever, model = FakeRetriever([chunk()]), FakeModel()

    events = answer(pipeline(retriever, model), "What was NetApp's revenue in 2010?")

    assert events[-1] == Done("out_of_scope")
    assert retriever.calls == [] and model.calls == []


def test_no_passages_is_not_found_without_asking_the_model():
    model = FakeModel()

    events = answer(pipeline(FakeRetriever([]), model), "¿Cuántos empleados tenía NetApp?")

    assert events == [Token(NOT_FOUND_ES), Sources(()), Done("not_found")]
    assert model.calls == []


def test_passages_below_the_threshold_are_not_found():
    model = FakeModel()

    events = answer(pipeline(FakeRetriever([chunk(score=0.2)]), model, sim_threshold=0.5))

    assert events[-1] == Done("not_found")
    assert model.calls == []


@pytest.mark.parametrize(
    "filters, expected",
    [
        (None, RetrievalFilters()),
        (RetrievalFilters(ticker="NTAP", year=2022), RetrievalFilters(ticker="NTAP", year=2022)),
    ],
)
def test_filters_reach_the_retriever(filters, expected):
    retriever = FakeRetriever([chunk()])

    answer(pipeline(retriever), filters=filters)

    assert retriever.calls == [("What were NetApp's revenues?", expected)]


def resolving_pipeline(retriever, model=None):
    """A pipeline that reads the company and the year out of the conversation."""
    directory = CompanyDirectory.from_csv(TECH_COMPANIES_CSV)
    return AnswerPipeline(
        retriever,
        model if model is not None else FakeModel(GROUNDED, "Revenue was $6.3 billion [1]."),
        Coverage.from_csv(TECH_COMPANIES_CSV),
        sim_threshold=-1.0,
        max_history_turns=5,
        directory=directory,
    )


def test_the_company_and_the_year_of_the_question_reach_the_retriever():
    retriever = FakeRetriever([chunk()])

    answer(resolving_pipeline(retriever), "How many employees were in Pega in 2016?")

    [(_, filters)] = retriever.calls
    assert filters == RetrievalFilters(ticker="PEGA", year=2016)


def test_a_follow_up_searches_the_company_and_the_year_of_the_last_question():
    retriever = FakeRetriever([chunk()])
    history = [ConversationTurn("What was Apple's revenue in 2020?", "It was $274.5 billion [1].")]

    answer(resolving_pipeline(retriever), "And its net sales?", history)

    [(question, filters)] = retriever.calls
    assert question == "And its net sales?"
    assert filters == RetrievalFilters(ticker="AAPL", year=2020)


# ---- No company in the question, the selector or the conversation -------------


def test_a_question_without_a_company_asks_which_one_and_searches_nothing():
    retriever = FakeRetriever([chunk()])
    subject = resolving_pipeline(retriever)

    events = answer(subject, "How much cash balance sits outside the US?")

    assert events == [
        Token(text=COMPANY_NOT_NAMED_EN),
        Sources(sources=()),
        Done(answer_type="not_found"),
    ]
    assert retriever.calls == []


def test_an_off_topic_question_without_a_company_stays_out_of_scope():
    # The model reads the question with no passages: off-topic or advice is still refused.
    retriever = FakeRetriever([chunk()])
    model = FakeModel("ANSWER_TYPE: out_of_scope\n\n", "I only answer about annual reports.")

    events = answer(resolving_pipeline(retriever, model), "Tell me a joke.")

    assert text_of(events) == OUT_OF_SCOPE_EN.format(min_year=2016, max_year=2022)
    assert events[-1] == Done(answer_type="out_of_scope")
    assert retriever.calls == []
    assert "[1]" not in model.calls[0][-1].content  # no passages are sent
    assert model.sent == 1  # only the header is read
    assert model.stream_closed


def test_the_scope_check_has_its_own_prompt_and_sends_no_context():
    # The answer prompt, read with no passages, refused valid questions about a report.
    model = FakeModel("ANSWER_TYPE: not_found")

    answer(resolving_pipeline(FakeRetriever([chunk()]), model), "Where is headquarters moving to?")

    [messages] = model.calls
    assert messages[0].content == SCOPE_CHECK_PROMPT
    assert messages[-1].content == "<question>\nWhere is headquarters moving to?\n</question>"


def test_a_one_line_out_of_scope_reply_is_refused():
    # The scope check replies with the header alone: no line break ends it.
    model = FakeModel("ANSWER_TYPE: out", "_of_scope")

    events = answer(resolving_pipeline(FakeRetriever([chunk()]), model), "Tell me a joke.")

    assert events[-1] == Done(answer_type="out_of_scope")
    assert model.stream_closed


def test_a_model_that_finds_nothing_without_passages_asks_for_the_company():
    model = FakeModel("ANSWER_TYPE: not_found\n\n", "No passages were retrieved.")

    events = answer(resolving_pipeline(FakeRetriever([chunk()]), model), "How many employees?")

    assert text_of(events) == COMPANY_NOT_NAMED_EN
    assert events[-1] == Done(answer_type="not_found")


def test_the_company_is_asked_in_the_language_of_the_question():
    events = answer(resolving_pipeline(FakeRetriever([chunk()])), "¿Cuántos empleados tienen?")

    assert text_of(events) == COMPANY_NOT_NAMED_ES


def test_a_question_that_compares_companies_is_searched_without_asking():
    retriever = FakeRetriever([chunk()])

    events = answer(resolving_pipeline(retriever), "Compare the revenue of Apple and Microsoft")

    assert events[-1] == Done(answer_type="grounded")
    assert retriever.calls[0][1] == RetrievalFilters()


def test_a_company_picked_in_the_selector_is_not_asked_again():
    retriever = FakeRetriever([chunk()])
    chosen = RetrievalFilters(ticker="PEGA")

    events = answer(resolving_pipeline(retriever), "How many employees?", filters=chosen)

    assert events[-1] == Done(answer_type="grounded")
    assert retriever.calls[0][1] == chosen


def test_a_company_named_earlier_in_the_conversation_is_not_asked_again():
    retriever = FakeRetriever([chunk()])
    history = [
        ConversationTurn("Compare the revenue of Apple and Microsoft", "Apple had more [1]."),
    ]

    events = answer(resolving_pipeline(retriever), "And their margins?", history)

    assert events[-1] == Done(answer_type="grounded")


@pytest.mark.parametrize("reply", ["Pegasystems", "I mean Pega", "for Pega in 2020"])
def test_the_reply_with_the_company_answers_the_question_asked_before(reply):
    retriever = FakeRetriever([chunk()])
    history = [ConversationTurn("How much cash sits outside the US?", COMPANY_NOT_NAMED_EN)]

    events = answer(resolving_pipeline(retriever), reply, history)

    [(question, filters)] = retriever.calls
    assert question == f"How much cash sits outside the US? ({reply})"
    assert filters.ticker == "PEGA"
    assert events[-1] == Done(answer_type="grounded")


def test_a_new_question_after_being_asked_is_not_joined_to_the_old_one():
    retriever = FakeRetriever([chunk()])
    history = [ConversationTurn("How much cash sits outside the US?", COMPANY_NOT_NAMED_EN)]
    new_question = "What were the net revenues of NetApp in fiscal 2022?"

    answer(resolving_pipeline(retriever), new_question, history)

    assert retriever.calls[0][0] == new_question


def test_the_company_is_asked_only_once():
    # A reply that still names no covered company is searched in every report, as before.
    retriever = FakeRetriever([chunk()])
    history = [ConversationTurn("How much cash sits outside the US?", COMPANY_NOT_NAMED_EN)]

    events = answer(resolving_pipeline(retriever), "Any of them", history)

    assert events[-1] == Done(answer_type="grounded")
    assert retriever.calls[0][1] == RetrievalFilters()


def test_a_year_outside_the_reports_is_refused_before_asking_the_company():
    events = answer(resolving_pipeline(FakeRetriever([chunk()])), "Revenue in 2010?")

    assert events[-1] == Done(answer_type="out_of_scope")


def test_without_a_directory_the_question_is_not_read():
    retriever = FakeRetriever([chunk()])

    answer(pipeline(retriever), "How many employees were in NetApp in 2022?")

    assert retriever.calls[0][1] == RetrievalFilters()


def test_the_model_gets_the_last_turns_of_history():
    model = FakeModel(GROUNDED, "It was $6.3 billion [1].")
    history = [ConversationTurn("first?", "one"), ConversationTurn("second?", "two")]

    answer(pipeline(model=model, max_history_turns=1), "And in 2022?", history)

    [messages] = model.calls
    assert [m.role for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[1].content == "second?"
    assert "[1] NetApp, Inc. (NTAP) | fiscal year 2022 | page 30" in messages[-1].content


def test_a_retrieval_error_reaches_the_caller():
    error = RagError("retrieval_error", "The reports could not be searched.")

    with pytest.raises(RagError) as caught:
        answer(pipeline(FakeRetriever(error=error)))

    assert caught.value is error


def three_pages():
    return FakeRetriever([chunk(page=10, score=0.5), chunk(page=20, score=0.9), chunk(page=30)])


def pages_of(events):
    [sources] = [e for e in events if isinstance(e, Sources)]
    return [s.page for s in sources.sources]


def test_the_sources_are_only_the_passages_the_answer_cites():
    model = FakeModel(GROUNDED, "Revenue grew [2]. Margins held [3].")

    events = answer(pipeline(three_pages(), model))

    assert pages_of(events) == [20, 30]


def test_an_answer_that_cites_every_passage_lists_every_page():
    events = answer(pipeline(three_pages(), FakeModel(GROUNDED, "A [1], B [2], C [3].")))

    assert pages_of(events) == [10, 20, 30]


def test_a_passage_cited_twice_is_listed_once():
    events = answer(pipeline(three_pages(), FakeModel(GROUNDED, "A [2]. B [2]. C [1, 2].")))

    assert pages_of(events) == [10, 20]


def test_each_source_says_the_marks_the_answer_cites_it_with():
    same_page = FakeRetriever([chunk(page=10), chunk(page=20), chunk(page=10)])
    model = FakeModel(GROUNDED, "Margins held [3]. Revenue grew [2] [1].")

    events = answer(pipeline(same_page, model))

    [sources] = [e for e in events if isinstance(e, Sources)]
    assert [(s.page, s.marks) for s in sources.sources] == [(10, (1, 3)), (20, (2,))]


def test_the_sources_come_after_the_text_and_right_before_done():
    events = answer(pipeline(three_pages(), FakeModel(GROUNDED, "A [", "2].", " B [3].")))

    assert [type(e) for e in events[:-2]] == [Token] * (len(events) - 2)
    assert (type(events[-2]), events[-1]) == (Sources, Done("grounded"))


def test_a_model_error_midstream_reaches_the_caller_and_closes_the_stream():
    error = RagError("llm_error", "The answer could not be written.")
    model = FakeModel(GROUNDED, "Revenue was $6.3 billion [1].", error=error)

    with pytest.raises(RagError):
        answer(pipeline(model=model))

    assert model.stream_closed


def test_closing_the_answer_stops_the_model():
    model = FakeModel(GROUNDED, "Revenue was $6.3 billion [1].", " More.", " And more.")

    async def stop_after_the_first_words():
        stream = pipeline(model=model).stream_answer("Revenue?", ())
        assert isinstance(await anext(stream), Token)
        await stream.aclose()
        return model.stream_closed, model.sent

    closed, sent = asyncio.run(stop_after_the_first_words())

    assert closed
    assert sent == 2  # the header and the first words


def test_aclose_releases_the_retriever_and_the_model():
    retriever, model = FakeRetriever(), FakeModel()

    asyncio.run(pipeline(retriever, model).aclose())

    assert (retriever.closed, model.closed) == (1, 1)


def test_the_api_copy_of_the_company_list_matches_the_one_in_scripts():
    # The API image is built from api/, so it cannot read scripts/tech_companies.csv.
    root = Path(__file__).resolve().parents[2]
    original = (root / "scripts" / "tech_companies.csv").read_text(encoding="utf-8")
    copy = (root / "api" / "app" / "rag" / "tech_companies.csv").read_text(encoding="utf-8")

    assert copy == original


def test_the_company_and_the_year_are_left_out_of_the_words_to_search():
    retriever = FakeRetriever([chunk()])

    answer(resolving_pipeline(retriever), "How many employees were in Pega in 2016?")

    assert retriever.keywords == ["How many employees were in in"]


def test_without_a_directory_no_keywords_are_sent():
    retriever = FakeRetriever([chunk()])

    answer(pipeline(retriever), "How many employees were in NetApp in 2022?")

    assert retriever.keywords == [None]
