"""
Citations: the sources shown with an answer, and the passage numbers an answer cites.

`to_sources` turns the retrieved chunks into contract B `Source` values, one per report page,
for the `Sources` event. `extract_citations` reads the `[n]` markers the model writes (see
`app.rag.prompt`), so the output check can compare them with the passages that were sent.
docs/rag-prompting.md explains both.

Owner: RAG pipeline role.
"""

import math
import re
from collections.abc import Sequence

from app.rag.contract import RetrievedChunk, Source

# A pair of square brackets with no brackets inside. Inside, items are separated by commas or
# semicolons, and each item is a positive integer ("3", "03") or a range of them written with a
# hyphen or an en dash ("1-3", "1–3").
_BRACKETED = re.compile(r"\[([^\[\]]*)\]")
_SEPARATOR = re.compile(r"[,;]")
_ITEM = re.compile(r"(0*[1-9][0-9]*)(?:\s*[-–]\s*(0*[1-9][0-9]*))?")
# A range spanning more numbers than this is not a citation.
_MAX_RANGE_SIZE = 50


def to_sources(
    chunks: Sequence[RetrievedChunk], marks: Sequence[int] = ()
) -> tuple[Source, ...]:
    """The citations for `chunks`: one `Source` per distinct `(source_file, page)`.

    Among chunks of the same page, the source keeps the highest score. A non-finite score (NaN
    or infinity) is never the best score, and a source left with one reports `score=None`, so a
    `Source` never carries a value that is not valid JSON. Sources are ordered by the first
    appearance of their page in `chunks`. Chunks with an unknown page (`None`) of the same file
    count as one page.

    `marks[i]` is the number the answer cites `chunks[i]` with; each source gets those of its
    page, in the order given.
    """
    best: dict[tuple[str, int | None], RetrievedChunk] = {}
    for chunk in chunks:
        key = (chunk.source_file, chunk.page)
        # Replacing the value of an existing key keeps the key's original position.
        if key not in best or _beats(chunk.score, best[key].score):
            best[key] = chunk
    cited_as: dict[tuple[str, int | None], list[int]] = {}
    for chunk, mark in zip(chunks, marks, strict=bool(marks)):
        cited_as.setdefault((chunk.source_file, chunk.page), []).append(mark)
    return tuple(
        Source(
            company=chunk.company,
            ticker=chunk.ticker,
            year=chunk.year,
            page=chunk.page,
            source_file=chunk.source_file,
            score=chunk.score if math.isfinite(chunk.score) else None,
            marks=tuple(cited_as.get(key, ())),
        )
        for key, chunk in best.items()
    )


def _beats(score: float, current: float) -> bool:
    """Whether `score` is a better score than `current`; a non-finite score never is."""
    return math.isfinite(score) and (not math.isfinite(current) or score > current)


def extract_citations(text: str) -> tuple[int, ...]:
    """The passage numbers cited in `text`, unique and in ascending order.

    Recognises `[1]`, `[1][3]`, `[1, 3]`, `[1,3]`, `[1; 3]`, and ranges written with a hyphen
    or an en dash, `[1-3]` and `[1–3]`, which expand to 1, 2, 3. A bracket whose content is not
    a list of positive integers or ranges, such as `[0]`, `[1.5]` or `[10-K]`, is ignored as a
    whole, and so is one holding a range whose end is lower than its start or that spans more
    than 50 numbers. Whether a number matches a passage that was sent is not checked here.
    """
    cited: set[int] = set()
    for match in _BRACKETED.finditer(text):
        numbers = _bracket_numbers(match.group(1))
        if numbers is not None:
            cited.update(numbers)
    return tuple(sorted(cited))


def _bracket_numbers(content: str) -> list[int] | None:
    """The numbers a bracket's content cites, or `None` when it is not a citation."""
    numbers: list[int] = []
    for part in _SEPARATOR.split(content):
        item = _ITEM.fullmatch(part.strip())
        if item is None:
            return None
        start = int(item.group(1))
        end = start if item.group(2) is None else int(item.group(2))
        if end < start or end - start + 1 > _MAX_RANGE_SIZE:
            return None
        numbers.extend(range(start, end + 1))
    return numbers
