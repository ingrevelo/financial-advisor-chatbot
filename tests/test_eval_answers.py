"""The scoring of scripts/eval_answers.py. No model, database or network needed."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import eval_answers as ev

DOC = "NASDAQ_INTC_2021.pdf"


def source(page, doc=DOC):
    return {"source_file": doc, "page": page}


@pytest.mark.parametrize(
    "sources, expected",
    [
        ([source(42), source(3)], True),
        ([source(3), source(77)], True),
        ([source(3), source(4)], False),
        ([source(42, "NASDAQ_AMD_2021.pdf")], False),  # right page, other report
        ([], False),
    ],
)
def test_retrieval_hit_needs_an_evidence_page_of_the_same_report(sources, expected):
    assert ev.retrieval_hit(sources, DOC, [42, 77]) is expected


def row(company, verdict, hit=True, answer_type="grounded", cited=True):
    return {
        "id": f"{company}_q",
        "company": company,
        "judge_verdict": verdict,
        "retrieval_hit": hit,
        "cited_hit": cited,
        "answer_type": answer_type,
    }


def test_summary_scores_the_verdicts_and_counts_refusals_and_hits():
    rows = [
        row("INTC", "correct"),
        row("INTC", "partially_correct", cited=False),
        row("ADBE", "incorrect", hit=False),
        row("ADBE", "over_refusal", hit=False, answer_type="not_found"),
    ]

    summary = ev.summarize(rows)

    assert summary["n_questions"] == 4
    assert summary["verdicts"] == {
        "correct": 1,
        "partially_correct": 1,
        "incorrect": 1,
        "over_refusal": 1,
    }
    assert summary["judge_accuracy"] == pytest.approx(0.375)  # (1 + 0.5 + 0 + 0) / 4
    assert summary["retrieval_hit_rate"] == pytest.approx(0.5)
    assert summary["cited_hit_rate"] == pytest.approx(0.75)
    assert summary["refused"] == 1
    assert summary["by_company"] == {
        "INTC": {"n": 2, "judge_accuracy": 0.75},
        "ADBE": {"n": 2, "judge_accuracy": 0.0},
    }


def test_summary_of_nothing_does_not_divide_by_zero():
    assert ev.summarize([])["n_questions"] == 0


def test_the_recording_retriever_keeps_the_chunks_of_each_question_even_if_asked_together():
    import asyncio
    from types import SimpleNamespace

    class Fake:
        async def retrieve(self, question, filters, keywords=None):
            await asyncio.sleep(0)  # lets the other question run in between
            return [SimpleNamespace(source_file=DOC, page=int(question), content="x")]

    recorder = ev.RecordingRetriever(Fake())

    async def ask(question_id, question):
        recorder.current.set(question_id)
        return await recorder.retrieve(question, None)

    async def both():
        # the same text under two ids: only the id tells them apart
        return await asyncio.gather(ask("a", "42"), ask("b", "42"), ask("c", "7"))

    chunks = asyncio.run(both())

    assert [len(c) for c in chunks] == [1, 1, 1]  # the pipeline still gets the chunks
    assert recorder.seen == {
        "a": [{"source_file": DOC, "page": 42}],
        "b": [{"source_file": DOC, "page": 42}],
        "c": [{"source_file": DOC, "page": 7}],
    }
