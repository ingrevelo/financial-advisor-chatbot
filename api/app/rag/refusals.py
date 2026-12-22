"""
Refusal gates: the deterministic checks that stop a request before retrieval, after
retrieval, and after generation, so that nothing unsupported reaches the user.

    Layer 1  check_scope       before retrieval: a ticker or year outside the corpus
    Layer 2  check_retrieval   after retrieval: no passage, or none similar enough
    Layer 4  check_answer      after generation: a grounded answer with invalid citations

Layer 3 is the system prompt (`app.rag.prompt`). Each check returns a `Refusal` to refuse
or `None` to let the request go on. `refusal_message` turns a refusal into the standard
text for the user. docs/rag-refusals.md explains the layers and the decisions behind them.

This module imports only the standard library and other `app.rag` modules, so offline
evaluation scripts can use it without the API's dependencies.

Owner: RAG pipeline role.
"""

import math
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Literal

from app.rag.contract import AnswerType, RetrievalFilters, RetrievedChunk
from app.rag.coverage import Coverage

# Why a request was refused. The first two are decided before retrieval, the next two after
# it, "invalid_citations" after generation, and "model_declared" is the model's own refusal.
RefusalReason = Literal[
    "ticker_not_covered",
    "year_not_covered",
    "company_not_named",
    "no_evidence",
    "low_similarity",
    "invalid_citations",
    "model_declared",
]


@dataclass(frozen=True, slots=True)
class Refusal:
    """A gate's decision to refuse: the answer type to report and why."""

    answer_type: Literal["not_found", "out_of_scope"]
    reason: RefusalReason


# ---- Layer 1: scope ---------------------------------------------------------

# The end of a range such as "2015-16", "2015/16" or "FY22-23": a separator and two digits that
# are not part of a longer number.
_RANGE_END = r"(?:[-\u2013/](\d{2})(?!\d|\.\d))?"

# A four-digit year from 1900 to 2099 standing alone, with an optional two-digit range end. It
# is not part of a larger number (a digit, or a digit and a dot, before; a digit or a decimal
# part after), not an amount ($2020) and not a decade ("2010s"). Letters before it are fine,
# so "FY2022" matches. A comma before it is fine: "2015,2016" holds two years.
_FOUR_DIGIT_YEAR = re.compile(
    r"(?<![\d$])(?<!\d\.)((?:19|20)\d{2})(?!\d|\.\d|['\u2019]?s\b)" + _RANGE_END, re.IGNORECASE
)

# The two-digit fiscal forms "FY22" and "FY'22", read as 2022, with an optional range end
# ("FY22-23"). The apostrophe may be the typographic one. Digits after it mean a longer number,
# so "FY222" and "FY22.5" do not match.
_TWO_DIGIT_FISCAL_YEAR = re.compile(r"\bFY['\u2019]?(\d{2})(?!\d|\.\d)" + _RANGE_END, re.IGNORECASE)


def _with_range_end(start: int, end: str | None) -> list[int]:
    """`start` and, when a two-digit range end is given and later than it, the end year."""
    if end is not None:
        end_year = start - start % 100 + int(end)
        if end_year > start:  # "2020-12-31" is a date, not a range
            return [start, end_year]
    return [start]


def extract_years(text: str) -> tuple[int, ...]:
    """The years `text` mentions, unique and ascending.

    Recognises four-digit years from 1900 to 2099 written as standalone numbers ("fiscal
    2020", "in 2021 and 2022", "FY2022", and "2015,2016", which holds two years) and the
    two-digit fiscal forms "FY22" and "FY'22", which are read as 2022. A range whose end has
    two digits yields both years: "2015-16", "2015\u201316", "2015/16" and "FY2015-16" give
    2015 and 2016, "FY22-23" gives 2022 and 2023. The end must be later than the start.

    A decade is not a year mention, because it may overlap the covered years: "2010s" and
    "mid-2010s" yield nothing. Digits inside larger numbers or amounts are not years:
    "$2,020", "$2020", "12020", "2020.5". When a phrasing is ambiguous the result leans
    towards not refusing (decision D2 in docs/rag-refusals.md).
    """
    years: set[int] = set()
    for match in _FOUR_DIGIT_YEAR.finditer(text):
        years.update(_with_range_end(int(match.group(1)), match.group(2)))
    for match in _TWO_DIGIT_FISCAL_YEAR.finditer(text):
        years.update(_with_range_end(2000 + int(match.group(1)), match.group(2)))
    return tuple(sorted(years))


def check_scope(
    question: str, filters: RetrievalFilters | None, coverage: Coverage
) -> Refusal | None:
    """Refuse a request that is certainly outside the corpus, before any retrieval.

    The rules, in order:

    - `filters.ticker` is given and not covered: `ticker_not_covered`.
    - `filters.year` is given and not covered: `year_not_covered`.
    - The question mentions at least one year and none of them is covered:
      `year_not_covered`.

    Otherwise returns `None` and the question goes on to retrieval. It does not refuse a
    question for not naming a covered company: many valid questions do not name one.
    """
    if filters is not None:
        if filters.ticker is not None and not coverage.covers_ticker(filters.ticker):
            return Refusal("out_of_scope", "ticker_not_covered")
        if filters.year is not None and not coverage.covers_year(filters.year):
            return Refusal("out_of_scope", "year_not_covered")
    years = extract_years(question)
    if years and not any(coverage.covers_year(year) for year in years):
        return Refusal("out_of_scope", "year_not_covered")
    return None


# ---- Layer 2: retrieval -----------------------------------------------------


def check_retrieval(chunks: Sequence[RetrievedChunk], *, threshold: float) -> Refusal | None:
    """Refuse when retrieval found no evidence good enough to answer from.

    No chunks: `no_evidence`. The best score (the highest, whatever the order of `chunks`)
    below `threshold`: `low_similarity`. A best score equal to the threshold passes.

    A chunk whose score is not finite (NaN or infinity) is not evidence: it is ignored when
    taking the best score, and when no chunk has a finite score the result is
    `low_similarity`. So the result never depends on the order of `chunks`.

    `threshold` is a cosine similarity and must be finite and between -1.0 and 1.0, else
    `ValueError`; it has no default because it is calibrated with the evaluation set.
    """
    if not -1.0 <= threshold <= 1.0:  # false for NaN too
        raise ValueError(f"threshold must be between -1.0 and 1.0, got {threshold!r}")
    if not chunks:
        return Refusal("not_found", "no_evidence")
    scores = [chunk.score for chunk in chunks if math.isfinite(chunk.score)]
    if not scores or max(scores) < threshold:
        return Refusal("not_found", "low_similarity")
    return None


# ---- Layer 4: output --------------------------------------------------------


def check_answer(
    answer_type: AnswerType, citations: Collection[int], chunk_count: int
) -> Refusal | None:
    """Refuse a grounded answer whose citations do not point to the retrieved passages.

    `citations` are the passage numbers found in the answer text (one-based, as in the
    prompt context) and `chunk_count` is how many passages the prompt contained. A grounded
    answer with no citations, or with any number outside 1..`chunk_count`, becomes
    `not_found` (`invalid_citations`). Answers that are already `not_found` or
    `out_of_scope` make no claims, so they always pass.
    """
    if answer_type != "grounded":
        return None
    if not citations or any(not 1 <= number <= chunk_count for number in citations):
        return Refusal("not_found", "invalid_citations")
    return None


# ---- Messages ---------------------------------------------------------------

# DRAFT texts: the team has not yet agreed the standard refusal message. Each text is one
# constant so it can be replaced in one place. The out-of-scope texts take `{min_year}` and
# `{max_year}` from the coverage.
OUT_OF_SCOPE_EN = (
    "I can only answer questions about the annual reports (Form 10-K) of the NASDAQ "
    "technology companies this assistant covers, for fiscal years {min_year}–{max_year}. "
    "I do not give investment advice."
)
OUT_OF_SCOPE_ES = (
    "Solo puedo responder preguntas sobre los informes anuales (Form 10-K) de las empresas "
    "tecnológicas del NASDAQ que cubre este asistente, para los años fiscales "
    "{min_year}–{max_year}. No ofrezco asesoría de inversión."
)
NOT_FOUND_EN = (
    "I could not find this information in the available annual reports, "
    "so I will not guess a figure."
)
NOT_FOUND_ES = (
    "No encontré esta información en los informes anuales disponibles, "
    "así que no voy a adivinar ninguna cifra."
)
# Asked when neither the question nor the conversation names a company: a search over every
# report would answer about the wrong one. It is reported as `not_found` (no contract change).
COMPANY_NOT_NAMED_EN = (
    "Which company is your question about? Name one of the companies this assistant covers, "
    "or pick it in the company selector, and I will answer from its annual reports."
)
COMPANY_NOT_NAMED_ES = (
    "¿Sobre qué empresa es la pregunta? Nombrá una de las empresas que cubre este asistente, "
    "o elegila en el selector de empresa, y te respondo con sus informes anuales."
)
COMPANY_NOT_NAMED_TEXTS = frozenset({COMPANY_NOT_NAMED_EN, COMPANY_NOT_NAMED_ES})

_MESSAGES = {
    ("out_of_scope", "en"): OUT_OF_SCOPE_EN,
    ("out_of_scope", "es"): OUT_OF_SCOPE_ES,
    ("not_found", "en"): NOT_FOUND_EN,
    ("not_found", "es"): NOT_FOUND_ES,
}

# Characters that only Spanish uses among the languages of the questions.
_SPANISH_CHARACTERS = frozenset("¿¡ñáéíóúü")
# Spanish function words that are not common English words. Accented spellings are not
# listed: they already count through `_SPANISH_CHARACTERS`. "y" and "a" are left out on
# purpose: both are common in English financial text ("Y/Y growth", "a decline").
# fmt: off
_SPANISH_STOPWORDS = frozenset({
    "el", "la", "los", "las", "de", "del", "al", "en", "que", "por", "para", "con", "un", "una",
    "es", "su", "sus", "fue", "fueron", "como", "cual", "cuales", "cuanto", "cuantos",
})
# fmt: on
_WORD = re.compile(r"[^\W\d_]+")


def detect_language(text: str) -> Literal["en", "es"]:
    """Guess whether `text` is Spanish or English, for choosing the language of a refusal.

    Returns "es" when the text has a Spanish-only character (¿ ¡ ñ á é í ó ú ü)
    or at least two Spanish stopwords, and "en" otherwise, including for an empty text.
    """
    lowered = text.lower()
    if any(character in _SPANISH_CHARACTERS for character in lowered):
        return "es"
    if sum(word in _SPANISH_STOPWORDS for word in _WORD.findall(lowered)) >= 2:
        return "es"
    return "en"


def refusal_message(refusal: Refusal, *, language: Literal["en", "es"], coverage: Coverage) -> str:
    """The standard text shown to the user for `refusal`, in English or Spanish.

    The text depends on the answer type only: `out_of_scope` states what the assistant
    answers (annual reports of the covered companies for the covered fiscal years, taken
    from `coverage`) and that it gives no investment advice; `not_found` says the
    information is not in the available reports and that no figure is guessed. The one
    exception is the reason `company_not_named`, which asks which company the question is
    about.
    """
    if refusal.reason == "company_not_named":
        return COMPANY_NOT_NAMED_ES if language == "es" else COMPANY_NOT_NAMED_EN
    text = _MESSAGES[(refusal.answer_type, language)]
    return text.format(min_year=coverage.min_year, max_year=coverage.max_year)
