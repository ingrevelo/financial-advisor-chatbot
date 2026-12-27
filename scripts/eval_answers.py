"""
Ask the real RAG pipeline every gold question and grade the answers with an LLM judge.

For each question of tests/eval/all_questions.json it runs `stream_answer` (the same call as
POST /chat), then asks a stronger model whether the answer matches the verified `expected_answer`.
It also records two hits per question: `retrieval_hit`, whether the retriever brought an evidence
page of the question, and `cited_hit`, whether the answer cites one (the sources the API shows).

The judge rubric is the one of docs/poc-parte3/llm_judge.py, so the numbers are comparable with
the earlier measurements. It needs the index in Postgres and the OpenAI key of the repo `.env`;
run it from a checkout that has both (the `api/` folder of that checkout is the pipeline tested):

    python scripts/eval_answers.py --database-url postgresql://fact:fact@127.0.0.1:5432/fact
    python scripts/eval_answers.py --filters ui --limit 5

--filters none (default) sends the bare question, so the company and the year come from its
words, as when someone types in the chat. --filters ui also sends the ticker and the year of the
report, as the selector of the UI does.

Only public 10-K text (question, reference, answer) goes to the judge. No secrets.
"""

import argparse
import asyncio
import json
import os
import sys
from collections import Counter, defaultdict
from contextvars import ContextVar
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = ROOT / "tests" / "eval" / "all_questions.json"
DEFAULT_OUT = ROOT / "tests" / "eval" / "results" / "answers.json"

JUDGE_MODELS = ["gpt-6-sol", "gpt-6.1-terra"]  # a stronger model than the one that answers
VERDICTS = ["correct", "partially_correct", "incorrect", "over_refusal"]
SCORE = {"correct": 1.0, "partially_correct": 0.5, "incorrect": 0.0, "over_refusal": 0.0}

SYSTEM = (
    "You are a strict but fair grader of answers about a company's 10-K annual report. "
    "You are given the QUESTION, a verified REFERENCE answer (ground truth), and a "
    "CANDIDATE answer produced by a RAG system. Decide how well the CANDIDATE answers "
    "the QUESTION, judged against the REFERENCE.\n\n"
    'Return STRICT JSON: {"verdict": <one of '
    'correct|partially_correct|incorrect|over_refusal>, "rationale": <<=25 words>}.\n\n'
    "Rules:\n"
    "- correct: the candidate conveys the facts/figures the question asks for, consistent "
    "with the reference. Omitting figures the question did NOT ask for is still correct. "
    "Small rounding or wording differences are fine.\n"
    "- partially_correct: answers part of the question but misses a material part it asked "
    "for, or gets one requested figure wrong while the rest is right.\n"
    "- incorrect: states wrong facts/figures, or answers something other than what was asked.\n"
    "- over_refusal: the candidate declines, says it cannot find / cannot determine / is not "
    "in the context, even though the reference shows the question IS answerable. This is the "
    "key failure mode to catch.\n"
    "Judge only against the reference and the question; do not invent requirements."
)


def retrieval_hit(sources, doc: str, evidence_pages) -> bool:
    """True if one of `sources` is an evidence page of the question's own report."""
    pages = set(evidence_pages)
    return any(s["source_file"] == doc and s["page"] in pages for s in sources)


class RecordingRetriever:
    """Wraps a retriever and keeps the chunks it returned for each question id.

    The pipeline only sends the cited sources, so this is the way to see what was retrieved.
    Set `current` to the question's id in the task that asks it: each task has its own value,
    so questions asked at the same time do not mix.
    """

    def __init__(self, retriever):
        self._retriever = retriever
        self.current: ContextVar[str | None] = ContextVar("current_question", default=None)
        self.seen: dict[str, list[dict]] = {}

    async def retrieve(self, question, filters, keywords=None):
        chunks = await self._retriever.retrieve(question, filters, keywords)
        self.seen[self.current.get()] = [
            {"source_file": c.source_file, "page": c.page} for c in chunks
        ]
        return chunks

    async def aclose(self):
        await self._retriever.aclose()


def _accuracy(rows) -> float:
    return sum(SCORE[r["judge_verdict"]] for r in rows) / len(rows) if rows else 0.0


def summarize(rows) -> dict:
    """Counts and scores of the graded rows, in total and by company."""
    by_company = defaultdict(list)
    for r in rows:
        by_company[r["company"]].append(r)
    verdicts = Counter(r["judge_verdict"] for r in rows)
    return {
        "n_questions": len(rows),
        "verdicts": {v: verdicts.get(v, 0) for v in VERDICTS},
        "judge_accuracy": _accuracy(rows),
        "retrieval_hit_rate": sum(r["retrieval_hit"] for r in rows) / len(rows) if rows else 0.0,
        "cited_hit_rate": sum(r["cited_hit"] for r in rows) / len(rows) if rows else 0.0,
        "refused": sum(r["answer_type"] != "grounded" for r in rows),
        "by_company": {
            c: {"n": len(rs), "judge_accuracy": _accuracy(rs)} for c, rs in by_company.items()
        },
    }


def load_questions(path: Path):
    """The grounded questions of the bank as flat records, with the report they belong to."""
    items = []
    for block in json.loads(path.read_text(encoding="utf-8")):
        _, ticker, year = block["doc"].removesuffix(".pdf").split("_")
        for q in block["questions"]:
            items.append({**q, "doc": block["doc"], "ticker": ticker.upper(), "year": int(year)})
    return items


async def ask(pipeline, item, use_filters: bool):
    """Run one question to its end: the answer text, its type and the sources it showed."""
    from app.pipeline import Done, Sources, Token
    from app.rag import RetrievalFilters

    filters = RetrievalFilters(ticker=item["ticker"], year=item["year"]) if use_filters else None
    text, sources, answer_type = [], [], None
    async for event in pipeline.stream_answer(item["question"], (), filters):
        if isinstance(event, Token):
            text.append(event.text)
        elif isinstance(event, Sources):
            sources = [
                {"source_file": s.source_file, "page": s.page, "ticker": s.ticker, "year": s.year}
                for s in event.sources
            ]
        elif isinstance(event, Done):
            answer_type = event.answer_type
    return {"answer": "".join(text).strip(), "answer_type": answer_type, "sources": sources}


async def pick_judge(client) -> str:
    import openai

    for model in JUDGE_MODELS:
        try:
            await client.chat.completions.create(
                model=model,
                temperature=0,
                reasoning_effort="none",
                max_completion_tokens=16,
                messages=[{"role": "user", "content": "ping"}],
            )
            return model
        except openai.APIStatusError as error:  # the key cannot call this model
            print(f"  judge model {model} unavailable: {type(error).__name__}", file=sys.stderr)
    raise SystemExit("No judge model available.")


async def judge(client, model: str, item, answer: str) -> dict:
    user = (
        f"QUESTION:\n{item['question']}\n\n"
        f"REFERENCE (ground truth):\n{item['expected_answer']}\n\n"
        f"CANDIDATE answer to grade:\n{answer}"
    )
    reply = await client.chat.completions.create(
        model=model,
        temperature=0,
        reasoning_effort="none",
        response_format={"type": "json_object"},
        messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
    )
    data = json.loads(reply.choices[0].message.content)
    verdict = data.get("verdict", "").strip().lower()
    return {
        "judge_verdict": verdict if verdict in VERDICTS else "incorrect",
        "judge_rationale": data.get("rationale", "")[:200],
    }


async def run(args) -> None:
    sys.path.insert(0, str(ROOT / "api"))
    import openai
    from app.pipeline import build_pipeline
    from app.settings import get_settings

    items = load_questions(args.questions)[: args.limit]
    pipeline = build_pipeline(get_settings())
    recorder = pipeline._retriever = RecordingRetriever(pipeline._retriever)
    client = openai.AsyncOpenAI(api_key=get_settings().openai_api_key)
    model = await pick_judge(client)
    print(f"judge model: {model}; {len(items)} questions; filters: {args.filters}")

    gate = asyncio.Semaphore(args.concurrency)

    async def one(item):
        async with gate:
            recorder.current.set(item["id"])
            result = await ask(pipeline, item, args.filters == "ui")
            graded = await judge(client, model, item, result["answer"])
        pages = item["evidence_pages"]
        hit = retrieval_hit(recorder.seen.get(item["id"], []), item["doc"], pages)
        cited = retrieval_hit(result["sources"], item["doc"], pages)
        return {
            "id": item["id"],
            "company": item["ticker"],
            "difficulty": item.get("difficulty"),
            "question": item["question"],
            "answer": result["answer"],
            "answer_type": result["answer_type"],
            "retrieval_hit": hit,
            "cited_hit": cited,
            **graded,
        }

    try:
        rows = await asyncio.gather(*(one(i) for i in items))
    finally:
        await pipeline.aclose()
        await client.close()

    for r in rows:
        print(f"  {r['id']:14s} hit={int(r['retrieval_hit'])} cited={int(r['cited_hit'])} {r['answer_type']:9s} -> {r['judge_verdict']}")
    summary = {"judge_model": model, "filters": args.filters, **summarize(rows)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"-> {args.out}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--questions", type=Path, default=QUESTIONS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--filters", choices=["none", "ui"], default="none")
    parser.add_argument("--limit", type=int, default=None, help="only the first N questions")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--database-url", help="overrides DATABASE_URL of the .env")
    args = parser.parse_args()
    if args.database_url:
        os.environ["DATABASE_URL"] = args.database_url
    if sys.platform == "win32":
        # psycopg's async mode does not run on Windows' default (proactor) event loop.
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
