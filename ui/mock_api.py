"""
Sample answers in the same shape as the API's, so the UI can be built and shown
before the RAG pipeline exists.

Each example is a question and expected answer from the team's evaluation banks
(tests/eval/*.json), one per company and word for word, so the demo shows the mix
of reports the chatbot has to cover. The page numbers are the ones recorded in
those banks; where a bank has none, the sources panel shows "n/a". Every answer is
labelled as a demo.

Owner: UI role.
"""

import asyncio
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass

from api_client import ChatResult, StreamEvent

WORD_DELAY_SECONDS = 0.04  # pause between words, so the demo reads like a live answer

DEMO_LABEL = "**Demo answer, taken from the team's question bank.**"

# Questions that ask whether to buy or sell, for a price target or for a price forecast.
ADVICE_PATTERN = re.compile(
    r"should i (buy|sell|invest)|good (investment|stock to buy)|worth (buying|investing)"
    r"|price target|buy or sell|(share|stock) price .{0,20}(go|rise|fall|increase|drop)"
    r"|will .{0,40}(go up|go down)",
    re.IGNORECASE,
)
ADVICE_REFUSAL = (
    "**Demo answer.**\n\n"
    "I can't recommend buying or selling a stock, and I can't predict prices. I can tell you "
    "what a company's annual report says, with the page it comes from. Try asking about its "
    "revenue, cash flow or risks."
)


@dataclass(frozen=True)
class Example:
    label: str  # short title for the starter card
    question: str
    answer: str
    company: str
    ticker: str
    year: int
    source_file: str
    pages: tuple = (None,)  # None when the question bank does not record the page


EXAMPLES = (
    Example(
        label="NetApp revenue growth",
        question=(
            "What were NetApp's net revenues in fiscal 2022, and how much did they grow "
            "compared to fiscal 2021?"
        ),
        answer=(
            "Net revenues were $6,318 million in fiscal 2022, up about 10% from $5,744 "
            "million in fiscal 2021. Product revenues were $3,284 million and services "
            "revenues $3,034 million. Fiscal 2022 ended on April 29, 2022."
        ),
        company="NetApp, Inc.",
        ticker="NTAP",
        year=2022,
        source_file="NASDAQ_NTAP_2022.pdf",
        pages=(35, 55),
    ),
    Example(
        label="Cisco earnings per share",
        question="Why did diluted earnings per share rise even though net income fell in fiscal 2020?",
        answer=(
            "The weighted-average diluted share count fell by 199 million shares. That more "
            "than offset the 4% decline in net income, so diluted earnings per share rose "
            "from $2.61 to $2.64."
        ),
        company="Cisco Systems, Inc.",
        ticker="CSCO",
        year=2020,
        source_file="NASDAQ_CSCO_2020.pdf",
    ),
    Example(
        label="Microsoft Azure growth",
        question=(
            "By how much did Azure revenue grow in fiscal 2021, and what drove the growth "
            "of the Intelligent Cloud segment?"
        ),
        answer=(
            "Azure revenue grew 50%, driven by growth in consumption-based services. Within "
            "Intelligent Cloud, server products and cloud services revenue increased $11.2 "
            "billion or 27%, driven by Azure."
        ),
        company="Microsoft Corporation",
        ticker="MSFT",
        year=2021,
        source_file="NASDAQ_MSFT_2021.pdf",
    ),
    Example(
        label="Allscripts customer concentration",
        question="Does Allscripts depend heavily on any single customer?",
        answer=(
            "For each of the years ended December 31, 2021 and 2020, we had one client that "
            "accounted for 12% of our revenue. No other single client accounted for more "
            "than 10% of our revenue in the years ended December 31, 2021, 2020 and 2019."
        ),
        company="Allscripts Healthcare Solutions, Inc.",
        ticker="MDRX",
        year=2021,
        source_file="NASDAQ_MDRX_2021.pdf",
        pages=(10,),
    ),
    Example(
        label="Apple net sales",
        question=(
            "What was Apple's total net sales for fiscal year 2022, and how did it compare "
            "with fiscal year 2021?"
        ),
        answer=(
            "Total net sales were $394,328 million in fiscal year 2022, an increase of 8% "
            "compared to $365,817 million in fiscal year 2021, driven primarily by higher "
            "net sales of iPhone, Services and Mac."
        ),
        company="Apple Inc.",
        ticker="AAPL",
        year=2022,
        source_file="NASDAQ_AAPL_2022.pdf",
        pages=(24,),
    ),
    Example(
        label="Pegasystems headcount",
        question="How many employees total, and subdivided by countries?",
        answer=(
            "As of January 31, 2021, we had 5,776 employees, of which 2,476 were based in "
            "the Americas, 1,306 were based in Europe, 1,668 were based in India, and 326 "
            "were based elsewhere in Asia-Pacific."
        ),
        company="Pegasystems Inc.",
        ticker="PEGA",
        year=2020,
        source_file="NASDAQ_PEGA_2020.pdf",
    ),
)

EXAMPLE_QUESTIONS = tuple(example.question for example in EXAMPLES)


def _sources(example: Example) -> tuple[dict, ...]:
    return tuple(
        {
            "company": example.company,
            "ticker": example.ticker,
            "year": example.year,
            "page": page,
            "source_file": example.source_file,
        }
        for page in example.pages
    )


def ask(question: str) -> ChatResult:
    """Return the sample answer for an example question, refuse a request for advice, or say what demo mode can do."""
    for example in EXAMPLES:
        if question.strip().casefold() == example.question.casefold():
            return ChatResult(f"{DEMO_LABEL}\n\n{example.answer}", _sources(example), "grounded")
    if ADVICE_PATTERN.search(question):
        return ChatResult(ADVICE_REFUSAL, (), "out_of_scope")
    return ChatResult(
        f"{DEMO_LABEL}\n\nDemo mode only knows the {len(EXAMPLES)} example questions on the "
        "first screen. Turn it off to send your own question to the API."
    )


class DemoStream:
    """The demo's answer as a cancellable async stream."""

    def __init__(self, question: str, delay: float):
        self._closed = False
        self._events = self._read(question, delay)

    def __aiter__(self) -> "DemoStream":
        return self

    async def __anext__(self) -> StreamEvent:
        return await anext(self._events)

    async def aclose(self) -> None:
        self._closed = True
        await self._events.aclose()

    async def _read(self, question: str, delay: float) -> AsyncIterator[StreamEvent]:
        result = ask(question)
        yield StreamEvent("sources", list(result.sources))
        for piece in re.findall(r"\S+\s*", result.answer):
            await asyncio.sleep(delay)
            if self._closed:
                return
            yield StreamEvent("token", {"text": piece})
        done_data = {"answer_type": result.answer_type} if result.answer_type else {}
        yield StreamEvent("done", done_data)


def ask_stream(question: str, delay: float = WORD_DELAY_SECONDS) -> DemoStream:
    """The same answer as ask(), delivered as the API's stream: sources, a few words at a time, done."""
    return DemoStream(question, delay)
