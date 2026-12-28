"""
The company and the year a question is about, read from its text and from the conversation.

The retriever only filters by `ticker` and `year` when the user picks them in the interface.
Most users type the company instead ("Pega", "pegasystems-inc", "APPL") and follow up without
repeating it ("and its net sales?"). `resolve_filters` turns both into the same filters the
interface would send, before the scope gate and the retrieval, so a follow-up searches the
same company and year as the question before it.

Rules, kept deliberately narrow so a wrong filter is rarer than a missing one:

- A filter the user already chose is never changed.
- A question that names exactly one company (or one year) sets it. Two or more set nothing:
  the question compares them.
- A question that names none takes the company (and the year) of the most recent earlier
  question that named exactly one. Only the user's questions are read, never the answers.
- A year is not carried over when the question asks relative to it ("the previous year",
  "compared to last year"): the old year would be the wrong one.
- A year is not carried over to a company that has no report of it ("Apple's sales in 2022",
  then "and Pegasystems?", whose reports end in 2020): the search would find nothing.
- A range of up to five years ("between 2015 and 2020") sets its last year, when that year is
  covered: the report of the last year holds the five-year series.

The text is matched on whole words. A company is found by its name without the legal suffix
("Pegasystems", "Western Digital"), by a short alias ("Pega", "Facebook"), or by its ticker.
Tickers that are also words ("TEAM", "EA") count only in capitals, and a capitalised word one
letter away from exactly one ticker is read as a typo of it ("APPL" is "AAPL").

This module imports only the standard library and other `app.rag` modules, so offline
evaluation scripts can use it without the API's dependencies.

Owner: RAG pipeline role.
"""

import csv
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Self, TypeVar

from app.rag.contract import ConversationTurn, RetrievalFilters
from app.rag.coverage import Coverage
from app.rag.refusals import extract_years

T = TypeVar("T")

# Words that end a company's legal name and are dropped from the name that is searched.
_LEGAL_WORDS = frozenset(
    {"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc",
     "nv", "sa", "ag", "holding", "holdings"}
)  # fmt: skip

# What people call a company when it is not the start of its legal name, by ticker.
_NAME_ALIASES: dict[str, tuple[str, ...]] = {
    "AMZN": ("amazon",),
    "CSCO": ("cisco",),
    "FB": ("facebook", "meta"),
    "ZM": ("zoom",),
    "TTWO": ("take two",),
    "ATVI": ("activision",),
    "STX": ("seagate",),
    "LOGI": ("logitech",),
    "CTSH": ("cognizant",),
    "ERIC": ("ericsson",),
    "PEGA": ("pega",),
    "NXPI": ("nxp",),
    "MELI": ("mercado libre",),
}

# Tickers that are ordinary words: they count only when written in capitals.
_WORD_TICKERS = frozenset({"TEAM", "ERIC"})
# Shortest ticker that still counts when written in lower case ("amd", "ebay").
_MIN_LOWER_TICKER = 3
# Shortest capitalised word that can be a typo of a ticker.
_MIN_TYPO_LENGTH = 4

# Years a question can name and still be answered by one report: a 10-K has the income statement
# of three years, so the report of the latest year holds the others.
_YEARS_IN_ONE_REPORT = 2

# Longest range of years ("between 2015 and 2020") one report can answer: the performance graph
# and the selected financial data of a 10-K cover five years back from the report's year.
_YEARS_IN_ONE_RANGE = 5

# Two years written as a range, in English or Spanish: "between 2015 and 2020", "from 2018 to
# 2021", "2018-2021", "entre 2018 y 2021", "de 2018 a 2021", "desde 2018 hasta 2021".
_YEAR = r"(?:FY\s?)?((?:19|20)\d{2})"
_YEAR_RANGE = re.compile(
    rf"\b(?:between|entre)\s+{_YEAR}\s+(?:and|y)\s+{_YEAR}\b"
    rf"|\b{_YEAR}\s*(?:[-\u2013\u2014]|\b(?:to|through|thru|until|till|a|al|hasta)\b)\s*{_YEAR}\b",
    re.IGNORECASE,
)

# A word that is a year, for `without_mentions`.
_YEAR_WORD = re.compile(r"(?:19|20)\d{2}")

# A question that asks relative to a year, so the year of the last question does not carry over.
_RELATIVE_YEAR = re.compile(
    r"\b(previous|prior|last|next|earlier|later|compared?|versus|vs|since|trend|changed?)\b"
    r"|anterior|pasado|siguiente|compar|desde",
    re.IGNORECASE,
)


def _tokens(text: str) -> list[str]:
    """The words of `text`, case kept. "Apple's" is "Apple" and "Amazon.com" is "Amazoncom"."""
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"['\u2019]s\b", "", text).replace(".", "")
    return re.findall(r"[A-Za-z0-9]+", text)


def _within_one_edit(a: str, b: str) -> bool:
    """Whether `a` and `b` differ by one inserted, deleted or replaced letter."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        return a[i + 1 :] == b[i + 1 :]
    return a[i:] == b[i + 1 :]


@dataclass(frozen=True, slots=True)
class CompanyDirectory:
    """The covered companies, to find which of them a text names.

    `names` holds each searched name as a tuple of lower-case words with its ticker.
    `tickers` maps every ticker, and every old ticker in the CSV's `aliases` column, to the
    current ticker.
    """

    names: tuple[tuple[tuple[str, ...], str], ...]
    tickers: dict[str, str]

    @classmethod
    def from_csv(cls, path: Path) -> Self:
        """Read a CSV shaped like `scripts/tech_companies.csv` (`ticker`, `company`, `aliases`)."""
        names: list[tuple[tuple[str, ...], str]] = []
        tickers: dict[str, str] = {}
        with path.open(newline="", encoding="utf-8") as file:
            for row in csv.DictReader(file):
                ticker = row["ticker"].strip().upper()
                tickers[ticker] = ticker
                for old in (row.get("aliases") or "").split():
                    tickers[old.upper()] = ticker
                words = [w.lower() for w in _tokens(row["company"])]
                core = [w for w in words if w not in _LEGAL_WORDS] or words
                spellings = [" ".join(core), *_NAME_ALIASES.get(ticker, ())]
                names.extend((tuple(spelling.split()), ticker) for spelling in spellings)
        return cls(names=tuple(names), tickers=tickers)

    def find_tickers(self, text: str) -> tuple[str, ...]:
        """The tickers of the companies `text` names, each once, in order of appearance."""
        spans = self._spans(_tokens(text))
        return tuple(dict.fromkeys(ticker for _, ticker in spans.values()))

    def without_mentions(self, text: str) -> str:
        """`text` without the companies it names (with a legal suffix such as \"Inc\") and its years.

        What is left is what the question asks about, for a full-text search that already
        filters by company and year: those words match too much to help ranking.
        """
        words = _tokens(text)
        hidden: set[int] = set()
        for start, (length, _) in self._spans(words).items():
            hidden.update(range(start, start + length))
        return " ".join(
            word
            for index, word in enumerate(words)
            if index not in hidden and not _YEAR_WORD.fullmatch(word)
        )

    def _spans(self, words: list[str]) -> dict[int, tuple[int, str]]:
        """Where each company is named: first word index -> (number of words, ticker)."""
        lower = [w.lower() for w in words]
        found: dict[int, tuple[int, str]] = {}
        for phrase, ticker in self.names:
            for start in range(len(lower) - len(phrase) + 1):
                if tuple(lower[start : start + len(phrase)]) == phrase:
                    end = start + len(phrase)
                    while end < len(lower) and lower[end] in _LEGAL_WORDS:
                        end += 1  # "Pegasystems Inc" is one mention
                    found.setdefault(start, (end - start, ticker))
        for index, word in enumerate(words):
            ticker = self._ticker_of(word)
            if ticker is not None:
                found.setdefault(index, (1, ticker))
        return dict(sorted(found.items()))

    def _ticker_of(self, word: str) -> str | None:
        upper = word.upper()
        if upper in self.tickers:
            lower_ok = len(word) >= _MIN_LOWER_TICKER and upper not in _WORD_TICKERS
            return self.tickers[upper] if word == upper or lower_ok else None
        if word.isupper() and word.isalpha() and len(word) >= _MIN_TYPO_LENGTH:
            close = {t for known, t in self.tickers.items() if _within_one_edit(word, known)}
            if len(close) == 1:
                return close.pop()
        return None


def resolve_filters(
    question: str,
    history: Sequence[ConversationTurn],
    filters: RetrievalFilters | None,
    directory: CompanyDirectory,
    coverage: Coverage | None = None,
) -> RetrievalFilters:
    """The filters to search with: what the user chose, then the question, then the history.

    One exception: a question that names exactly one company, and not the chosen one, is about
    that company. The chosen company and year describe another report, so both are dropped.
    With "PEGA, 2020" picked, "What were Apple's net sales in 2022?" searches Apple 2022:
    searching Pegasystems would end in a refusal for a question the reports can answer.

    `coverage` is used for a range of years, whose last year becomes the filter when the
    assistant has that report, and for a year taken from the history, which is dropped when
    the company has no report of it. Without `coverage` neither is checked.
    """
    chosen = filters or RetrievalFilters()
    named = directory.find_tickers(question)
    if chosen.ticker is not None and len(named) == 1 and named[0] != chosen.ticker:
        chosen = RetrievalFilters()  # the question left the chosen report
    ticker, year = chosen.ticker, chosen.year
    if ticker is None:
        ticker = _one_or_carried(
            named,
            (directory.find_tickers(turn.question) for turn in reversed(history)),
        )
    if year is None:
        years = extract_years(question)
        year = (
            _latest_year_of_one_report(years)
            or _last_year_of_a_range(question, years, coverage)
            or (years[0] if len(years) == 1 else None)
        )
        if not years and _RELATIVE_YEAR.search(question) is None:
            year = _carried_year(ticker, history, coverage)
    return RetrievalFilters(ticker=ticker, year=year)


def _carried_year(
    ticker: str | None, history: Sequence[ConversationTurn], coverage: Coverage | None
) -> int | None:
    """The year of the latest earlier question that named exactly one, else None.

    None too when the company searched has no report of that year. "Apple's sales in 2022",
    then "and Pegasystems' revenues?": Pegasystems has no 2022 report, and searching it would
    find nothing. Without the year, the search runs over the reports the company has.
    """
    year = _one_or_carried((), (extract_years(turn.question) for turn in reversed(history)))
    if year is None or ticker is None or coverage is None:
        return year
    return year if coverage.has_report(ticker, year) else None


def _last_year_of_a_range(
    question: str, years: Sequence[int], coverage: Coverage | None
) -> int | None:
    """The last year of a range the question names ("between 2015 and 2020"), else None.

    Only when the range is all the question names, spans at most `_YEARS_IN_ONE_RANGE` years
    and its last year is covered: otherwise no single report holds the answer, or the scope
    gate would refuse a question that today is searched without a year.
    """
    match = _YEAR_RANGE.search(question)
    if match is None:
        return None
    start, end = (int(group) for group in match.groups() if group is not None)
    if set(years) != {start, end} or not 0 < end - start <= _YEARS_IN_ONE_RANGE:
        return None
    if coverage is not None and not coverage.covers_year(end):
        return None
    return end


def names_a_company(
    question: str, history: Sequence[ConversationTurn], directory: CompanyDirectory
) -> bool:
    """Whether the question, or any earlier question of the conversation, names a company.

    It is true for two or more companies too: `resolve_filters` sets no company filter for a
    comparison, but the question still says which reports it is about.
    """
    return any(
        directory.find_tickers(text)
        for text in (question, *(turn.question for turn in history))
    )


def _latest_year_of_one_report(years: Sequence[int]) -> int | None:
    """The latest of several years named close together ("2022 compared with 2021"), else None."""
    if len(years) > 1 and years[-1] - years[0] <= _YEARS_IN_ONE_REPORT:
        return years[-1]
    return None


def _one_or_carried(
    mentioned: Sequence[T], earlier: Iterable[Sequence[T]], *, carry: bool = True
) -> T | None:
    """The only item `mentioned` holds; with none, that of the latest earlier text with one."""
    if len(mentioned) == 1:
        return mentioned[0]
    if mentioned or not carry:
        return None
    for items in earlier:
        if len(items) == 1:
            return items[0]
    return None
