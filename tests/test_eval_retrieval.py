"""The scoring and chunking of scripts/eval_retrieval.py. No model, database or PDF needed."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import eval_retrieval as ev  # noqa: E402


@pytest.mark.parametrize(
    "value, unit, text, expected",
    [
        (394328, "USD_millions", "Total net sales $ 394,328", True),
        (394328, "USD_millions", "sales of $394,328,000 thousand", True),
        (6300, "USD_millions", "revenues were $6.3 billion", True),
        (-41, "USD_millions", "a loss of $(41) million", True),
        (8, "percent", "an increase of 8%", True),
        (8, "percent", "8,000 employees", False),
        (394328, "USD_millions", "Total net sales $ 394,329", False),
    ],
)
def test_has_figure(value, unit, text, expected):
    figure = {"value": value, "unit": unit, "tolerance": 0}

    assert ev.has_figure(figure, ev.numbers(text)) is expected


def test_score_counts_only_the_top_k():
    results = [(3, "nothing"), (24, "net sales 394,328"), (7, "also 8%")]
    figures = [{"value": 394328, "unit": "USD_millions"}, {"value": 8, "unit": "percent"}]

    assert ev.score(results, {24, 25}, figures, 2) == (1, 0.5, 1)
    assert ev.score(results, {99}, figures, 3) == (0, 0.0, 2)


def fake_embed(texts):
    """[1, 0] for text about revenue, [0, 1] for the rest, so the cut is predictable."""
    np = pytest.importorskip("numpy")
    return np.array([[1.0, 0.0] if t.count("Revenue") >= 2 else [0.0, 1.0] for t in texts])


def test_semantic_pieces_cuts_where_the_topic_changes():
    text = " ".join(["Revenue grew a lot this year."] * 4 + ["The offices are in Boston."] * 4)

    pieces = ev.semantic_pieces(text, fake_embed, percentile=80, min_words=5)

    assert len(pieces) == 2
    assert " ".join(pieces) == text


def test_semantic_pieces_never_exceed_the_maximum():
    text = " ".join(["The offices are in Boston."] * 40)

    pieces = ev.semantic_pieces(text, fake_embed, percentile=95, max_words=30)

    assert max(len(p.split()) for p in pieces) <= 30
    assert " ".join(pieces) == text


@pytest.mark.parametrize("chunking", ["fixed-300", "semantic-p95"])
def test_chunks_keep_their_page_and_have_unique_ids(chunking):
    document = {
        "ticker": "NTAP", "company": "NetApp, Inc.", "year": 2022, "source_file": "NASDAQ_NTAP_2022.pdf",
        "pages": [{"page": n, "text": "Revenue grew a lot. " * 200} for n in (1, 2)],
    }

    chunks = ev.chunk(document, chunking, fake_embed)

    assert {c["page"] for c in chunks} == {1, 2}
    assert len({c["chunk_id"] for c in chunks}) == len(chunks) > 2


def test_every_spanish_question_matches_a_gold_question():
    gold = {q["id"] for group in json.loads(ev.QUESTIONS.read_text(encoding="utf-8")) for q in group["questions"]}
    spanish = json.loads(ev.QUESTIONS_ES.read_text(encoding="utf-8"))

    assert set(spanish) - {"_note"} <= gold
