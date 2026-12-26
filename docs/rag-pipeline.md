# The real pipeline (ING-7)

With `PIPELINE_MODE=real`, `POST /chat` answers from the indexed reports. This page says how the parts are connected and what is still open.

| Module | What it holds |
|---|---|
| [`api/app/rag/answer.py`](../api/app/rag/answer.py) | `AnswerPipeline`: the order of the steps and the events of contract B |
| [`api/app/generator.py`](../api/app/generator.py) | `OpenAIChatModel`: the streamed chat completion and its errors |
| [`api/app/pipeline.py`](../api/app/pipeline.py) | `build_pipeline`: builds everything from the settings |

## Steps

0. `resolve_filters` ([`mentions.py`](../api/app/rag/mentions.py)) reads the company and the year out of the question and, when it names none, takes them from the last earlier question that named one. "Pega", "pegasystems-inc" and "APPL" all become `ticker=PEGA`/`AAPL`, and "and its net sales?" keeps the company and the year of the question before it. A filter the user picked in the interface is kept, with one exception: a question that names exactly one company, and not the picked one, searches that company and drops the picked year too. With "PEGA, 2020" picked, "What were Apple's net sales in 2022?" searches Apple 2022. Two companies set no company filter. Several years named within three of each other ("2022 compared with 2021") search the report of the latest one, which also holds the earlier ones; years further apart set no year filter. A range of up to five years ("between 2015 and 2020", "de 2018 a 2021") searches the report of its last year when that year is covered, because the five-year tables of a 10-K end in the report's year. A relative question ("the previous year") does not keep the old year. A year taken from an earlier question is dropped when the company has no report of it: after "Apple's net sales in 2022", "and Pegasystems' revenues?" searches every Pegasystems report, because its reports end in 2020. The years of each company come from `data/companies.json`, which the indexing job writes; without that file no year is dropped.
1. `check_scope` refuses a year outside 2016–2022 (or a `filters.ticker` outside the company list). Nothing is searched.
   With no company in the question, the selector or the conversation, nothing is searched: the model refuses an off-topic request as `out_of_scope`, and for any other the assistant asks which company it is about, once ([why and when](rag-refusals.md#asking-for-the-company)).
2. The [hybrid retriever](rag-retriever.md) returns the best `TOP_K` passages.
3. `check_retrieval` answers `not_found` if there is no passage, or the best one is below `SIM_THRESHOLD`.
4. `OPENAI_CHAT_MODEL` answers from the passages ([prompt](rag-prompting.md)), with `temperature=0` (gpt-6 models also get `reasoning_effort=none`, which they need to accept it).
5. `check_answer` turns a grounded answer with missing or invalid citations into `not_found`.

A refusal, from a gate or from the model, shows the [standard text](rag-refusals.md) in Spanish or English and no sources.

## When the user sees the first words

The pipeline holds the answer back until it cites a passage that was sent. From then on it streams token by token.

- An answer with no citation, or whose first citation is invalid, is never shown.
- An invalid citation that comes after a valid one cannot be taken back. The text stays on screen, `Done` says `not_found`, and the consumer drops the sources.
- The wait is about one sentence.

## Run it

It needs indexed chunks ([indexing](indexing.md)) and an OpenAI key.

```bash
# .env: PIPELINE_MODE=real and OPENAI_API_KEY=...
docker compose up
```

On Windows, run the real mode in Docker. psycopg's async mode does not work with the event loop that uvicorn uses on Windows.

## Still open

- No measurement with a real OpenAI key yet. The ticket asks for the LLM judge to reach about 0.77 end to end.
- `SIM_THRESHOLD` is `-1` (off) until it is calibrated.
- The API sends no history and no filters, so each question searches every report on its own.
- There is no rule-based advice filter (issue #47). The prompt refuses advice.
