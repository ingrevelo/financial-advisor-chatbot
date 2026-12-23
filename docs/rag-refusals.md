# RAG refusal gates

FACT answers questions about the annual reports (10-K) of 49 NASDAQ technology
companies, and it refuses what it cannot answer: investment advice, companies
or years outside the corpus, off-topic requests, and facts that are not in the
reports. The evaluation plan ([§3.4.1](FACT-RAG-Evaluation-Plan.md)) says that a
correct refusal is a property of the system, not a virtue of the model, and
builds it as four layers. This document describes the layers that are plain
code and the rules they apply.

| Module | What it holds |
|---|---|
| [`api/app/rag/coverage.py`](../api/app/rag/coverage.py) | `Coverage`: the covered tickers and fiscal years |
| [`api/app/rag/refusals.py`](../api/app/rag/refusals.py) | `Refusal`, the three gates, `refusal_message` and `detect_language` |
| [`api/tests/test_rag_refusals.py`](../api/tests/test_rag_refusals.py) | The tests of all of the above |

Both modules import only the Python standard library and other `app.rag`
modules, like the rest of the package ([`rag-contract.md`](rag-contract.md)).

## The four layers

| Layer | Evaluation plan | Implemented here |
|---|---|---|
| 1. Scope | Gate before retrieval: advice-intent classifier and an allowlist of the 49 companies and the year range | The allowlist and the year range: `check_scope`. The advice classifier is not built here (decision D1) |
| 2. Retrieval | If the best passage is below `SIM_THRESHOLD`, answer `not_found` | `check_retrieval` |
| 3. Generation | Strict system prompt, one few-shot refusal per category, structured `answer_type`, `temperature=0` | Not here: the system prompt is RAG-2 ([`rag-prompting.md`](rag-prompting.md)) |
| 4. Output | If `grounded` but the citations do not match what was retrieved, degrade to `not_found`; check for recommendation language | The citation check: `check_answer`. The recommendation-language check is deferred (decision D3) |

Each gate returns a `Refusal` to refuse, or `None` to let the request go on. A
gate never raises for a refusal; it raises `ValueError` only for a programming
error (a threshold outside `[-1.0, 1.0]`).

## The rules

`Refusal(answer_type, reason)` is a frozen dataclass. `answer_type` is what the
pipeline reports in `Done` (`"out_of_scope"` or `"not_found"`). `reason` says
which rule fired; it is for logs and for the evaluation, and the user never
sees it.

| Gate | Rule | `answer_type` | `reason` |
|---|---|---|---|
| `check_scope` | `filters.ticker` is given and not covered | `out_of_scope` | `ticker_not_covered` |
| `check_scope` | `filters.year` is given and not covered | `out_of_scope` | `year_not_covered` |
| `check_scope` | The question mentions at least one year and none of them is covered | `out_of_scope` | `year_not_covered` |
| `AnswerPipeline` | No company in the question, the selector or the conversation, the assistant has not just asked for it, and the model does not call the question out of scope | `not_found` | `company_not_named` |
| `check_retrieval` | No chunks were retrieved | `not_found` | `no_evidence` |
| `check_retrieval` | The best score is below the threshold (equal passes), or no chunk has a finite score | `not_found` | `low_similarity` |
| `check_answer` | A `grounded` answer has no citations, or cites a number outside `1..chunk_count` | `not_found` | `invalid_citations` |

The rules of `check_scope` are checked in the order of the table, so a request
with both a bad ticker and a bad year reports `ticker_not_covered`.

### Coverage

`Coverage(tickers, years)` holds what is covered. `Coverage.from_csv(path,
years=DEFAULT_COVERED_YEARS)` reads the `ticker` column of a CSV shaped like
[`scripts/tech_companies.csv`](../scripts/tech_companies.csv) (columns
`folder,ticker,group,company,aliases`, 49 rows) and `DEFAULT_COVERED_YEARS` is
`range(2016, 2023)`. Tickers are stored stripped and upper-case, so
`covers_ticker("aapl")` is true; `min_year` and `max_year` give the range for
the refusal text. An empty ticker set or an empty year set raises `ValueError`,
because a gate that covers nothing would refuse every question.

### Years in a question

`extract_years(text)` returns the years a question mentions, unique and
ascending:

| Written as | Result |
|---|---|
| `fiscal 2020`, `in 2021 and 2022`, `FY2022` | The four-digit years, from 1900 to 2099 |
| `2015,2016` | Both years: a comma without a space does not glue them into one number |
| `FY22`, `FY'22` | 2022: the two-digit fiscal forms are read as 20yy |
| `2015-16`, `2015–16`, `2015/16`, `FY2015-16` | 2015 and 2016: a range whose end has two digits yields both years |
| `FY22-23` | 2022 and 2023 |
| `2010s`, `mid-2010s` | Nothing: a decade is not a year mention, because it may overlap the covered years |
| `$2,020`, `$2020`, `12020`, `2020.5` | Nothing: digits inside a larger number or an amount are not a year |

The end of a range must be later than its start, so a date such as
`2020-12-31` is read as the year 2020 and not as a range. A range end followed
by more digits (`2015-161`, `2015-16.5`) is not read.

`check_scope` refuses only when the question has years and none of them is
covered, so `between 2015 and 2020` goes on to retrieval: one covered year is
enough. The same holds for `fiscal 2015-16` (2016 is covered), `2015,2016` and
`the 2010s` (no year at all), while `fiscal 2014-15` is refused. This matches
how the gold questions are written (`fiscal 2020 compared with fiscal 2019`,
`between 2015 and 2020`), and it follows decision D2: when a phrasing is
ambiguous, the gate does not refuse.

### Retrieval gate

`check_retrieval(chunks, *, threshold)` compares the highest `score` of the
chunks (cosine similarity, higher is more relevant, whatever the order) with the
threshold. A chunk whose score is not finite (NaN or infinity) is not evidence:
it is ignored when taking the best score, and if no chunk has a finite score the
result is `low_similarity`. Because of this the result never depends on the
order of `chunks`. The threshold is a required argument with no default
(decision D4); a threshold outside `[-1.0, 1.0]`, or not finite, raises
`ValueError`.

### Output validation

`check_answer(answer_type, citations, chunk_count)` receives the passage
numbers cited in the answer as plain integers (RAG-2's `extract_citations`
produces them) and the number of passages in the prompt. Answers that are
already `not_found` or `out_of_scope` make no claims, so they always pass.

### Refusal messages

`refusal_message(refusal, *, language, coverage)` returns the standard text for
the user, in `"en"` or `"es"`, chosen by the answer type only:

- `out_of_scope` says that the assistant answers questions about the annual
  reports of the covered NASDAQ technology companies for fiscal years
  `{min_year}`–`{max_year}` (taken from the `Coverage`), and that it gives no
  investment advice.
- `not_found` says the information was not found in the available reports and
  that no figure is being guessed.

The reason `company_not_named` has its own text (`COMPANY_NOT_NAMED_EN`,
`COMPANY_NOT_NAMED_ES`): it asks which company the question is about. It is
reported as `not_found`, so the API contract does not change.

### Asking for the company

A question that names no company used to be searched in the reports of every
company. In the evaluation of 2026-12-21 without filters, four gold questions
about Pegasystems were answered, with citations, from the reports of Tesla,
Electronic Arts, Amazon and JD.com. Now `AnswerPipeline` asks for the company
and searches nothing. The rules:

- It asks only when no company is in the question, in the selector, or in any
  earlier question of the conversation.
- Two or more companies in the question are a comparison: it is searched
  without a company filter, as before.
- Before asking, the model sorts the question with a prompt of its own,
  `SCOPE_CHECK_PROMPT`, and no passages. The reply is one header line. An
  off-topic request or one for investment advice ("tell me a joke", "which stock
  should I buy") stays `out_of_scope`. Any other reply becomes the question
  about the company. Nothing is searched either way.
- The check first used the answer prompt. Read with no passages, that prompt
  declared valid report questions out of scope ("Where is headquarters going to
  be moved to?"). Measured on 2026-12-23, five runs per question: of the 17 gold
  questions that name no company, 4 were `out_of_scope` every time and 4 more
  some of the time. With `SCOPE_CHECK_PROMPT` all 17 got the question about the
  company in the five runs, and the 12 off-topic and advice questions of
  `adversarial_questions.json` that reach the check stayed `out_of_scope`.
- A company outside the list is not recognized by name, so the model decides:
  of the 7 in `adversarial_questions.json`, 5 were `out_of_scope` ("JPMorgan's
  2021 revenues") and 2 got the question about the company (Netflix, Oracle).
- It asks once. If the next message still names no covered company, the search
  runs over every report, as before.
- A short reply ("Pegasystems", "for Pega in 2020") is joined to the question
  that was left unanswered: `How much cash sits outside the US? (Pegasystems)`.
  A reply with more than three words besides the company and the year is a new
  question.
- A year outside the coverage is refused first, as `out_of_scope`.
- A pipeline built without a `CompanyDirectory` never asks.

Cost: a question that names a product but no company ("Azure revenue in fiscal
2021") now gets the question back. Of the 65 gold questions, 17 name no company.
In the run without filters, 4 of them were answered correctly (`csco_2020_q2`,
`csco_2020_q7`, `msft_2021_q3`, `msft_2021_q6`), 9 were not found and 4 were
answered from another company. With the company selector the rule never fires.

`detect_language(text)` returns `"es"` when the text contains a Spanish-only
character (`¿ ¡ ñ á é í ó ú ü`) or at least two words from a small Spanish
stopword set, and `"en"` otherwise (also for an empty text). The stopword set
leaves out words that are common in English financial text (`y`, as in "Y/Y").

The four texts are **drafts**: the team has not agreed the standard refusal
message yet. Each is one constant (`OUT_OF_SCOPE_EN`, `OUT_OF_SCOPE_ES`,
`NOT_FOUND_EN`, `NOT_FOUND_ES`) in `refusals.py`, so replacing them touches one
place.

## Decisions

These are assumptions made while building this layer. They are open to review by the
team.

| | Decision | Evidence |
|---|---|---|
| D1 | The advice-intent classifier is not built here | The API role owns the regex guard that runs before the pipeline (issue #47), and the system prompt of RAG-2 is the safety net, with its own "no investment advice" line |
| D2 | The scope gate refuses only on unambiguous signals (explicit filters and years). It does **not** refuse a question for not naming a covered company | 14 of the 61 gold questions in `tests/eval/all_questions.json` do not name their company (for example `Why did diluted earnings per share rise even though net income fell in fiscal 2020?`), so such a rule would refuse valid questions. A regression test checks that the scope gate refuses none of the 61 |
| D3 | The check for recommendation language in the answer is deferred | Issue #47 lists output checks as optional improvements |
| D4 | The similarity threshold has no default | It has to be calibrated with the evaluation set (plan §3.4.1, layer 2); a guessed default would hide that it is still open |

## Known limits

- **Only future years.** A question whose only years are future dates, such as
  debt maturities (`When do the notes due 2030 mature?`), is refused as
  `year_not_covered`, because 2030 is not covered.
- **Uncovered companies are not detected here.** `What were JPMorgan's 2021
  revenues?` passes the scope gate, because 2021 is covered and no ticker filter
  is set. Only the generation layer (RAG-2's `out_of_scope` category) and the
  retrieval gate can stop it. The gate refuses by ticker only when the API sends
  a ticker in `filters`.
- **A covered year filter does not protect an uncovered year in the question.**
  With `filters.year=2021`, `What was revenue in 2010?` is still refused: the
  rule reads the question's years independently of the filter.
- **Other ways to write a year are not recognised**: `FY 22`, `the '22
  report`, `last year`, and a range written with a month or a quarter in between.
  They are not refused; the question goes on to retrieval.
- **Decades are not year mentions.** `What was revenue in the 2010s?` goes on to
  retrieval, and so does `the 2000s`, which does not overlap the covered years
  at all. The generation layer and the retrieval gate handle it. A year followed
  by `'s` (`2010's`) is read as a decade too, so a possessive such as `2010's
  revenue` is not refused either.
- **Years on both sides of the covered range.** `How did revenue change between
  2015 and 2023?` is refused as `year_not_covered`: neither year is covered,
  although the years in between are.
- **Earlier years that a covered report restates.** An annual report also gives
  comparative figures for earlier fiscal years, so the fiscal 2016 reports hold
  some 2015 and 2014 figures. Questions about those years are refused anyway,
  because the evaluation plan sets the covered years to 2016–2022. The years are
  an argument of `Coverage`, so the team can widen them without changing the gate.
- **Language detection is a heuristic.** A question in English that contains an
  accented name, such as `What's the weather in Bogotá today?`, is detected as
  Spanish, so its refusal would be shown in Spanish.

## How the pieces will be wired

The pipeline assembly (RAG-4, RAG-5) will call the gates in this order. A
refusal decided before generation sends an empty `Sources`, one `Token` with the
refusal text and `Done` with the refusal's `answer_type` (contract B, I4).

```python
coverage = Coverage.from_csv(companies_csv)          # once, at startup

async def stream_answer(question, history, filters=None):
    language = detect_language(question)

    refusal = check_scope(question, filters, coverage)           # layer 1
    if refusal is None:
        chunks = await retrieve(question, filters)
        refusal = check_retrieval(chunks, threshold=SIM_THRESHOLD)   # layer 2
    if refusal is not None:
        yield Sources(sources=())
        yield Token(text=refusal_message(refusal, language=language, coverage=coverage))
        yield Done(answer_type=refusal.answer_type)
        return

    ...  # layer 3: generate, forwarding tokens; this gives `answer_type` and `answer`
    refusal = check_answer(answer_type, extract_citations(answer), len(chunks))  # layer 4
```

Layer 4 needs the complete answer, but tokens are forwarded to the user as they
arrive. The pipeline therefore holds the answer back until it cites a passage
([`rag-pipeline.md`](rag-pipeline.md#when-the-user-sees-the-first-words)).

## Data inconsistencies found

1. **Tesla.** `TSLA` is in `scripts/tech_companies.csv` (`tesla-inc`), so the
   allowlist treats it as covered, but the evaluation plan's adversarial example
   `adv_cov_03` (`What was Tesla's gross margin in 2021?`) expects Tesla to be
   out of scope. Either Tesla leaves the CSV (if it has no reports in the
   corpus) or the example changes. Today the scope gate returns `None` for that
   question either way, because it does not read company names (decision D2).
2. **Gold questions for companies outside the CSV.** Solved on 2026-12-21: the 13
   questions of `1-800-flowerscom` and `allscripts-healthcare-solutions-inc`, which
   are not among the 49, left the gold bank. Intel, Adobe, NVIDIA and Qualcomm
   2021 replace them, and all four are in the CSV and in the index.
