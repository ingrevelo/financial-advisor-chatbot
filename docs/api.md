# API reference

How the UI talks to the API. The source of truth is the code: the models live in
[`api/app/schemas.py`](../api/app/schemas.py), and FastAPI publishes them at
`/docs` (Swagger UI) and `/openapi.json` while the API runs. A copy of the spec is
committed in [`openapi.json`](openapi.json) so it can be read without running
anything.

**Browse it online:** [https://ingrevelo.github.io/financial-advisor-chatbot/api/](https://ingrevelo.github.io/financial-advisor-chatbot/api/) (Swagger UI on GitHub Pages, built from
`docs/openapi.json` on `main`). The page is read-only: it documents the API but
cannot send requests, because there is no API behind it. To try requests, run
the API and open `http://localhost:8000/docs`.

The Pages site is published by `.github/workflows/deploy-deck.yml`: the deck at
the root and the API docs under `/api/` (page source:
[`swagger/index.html`](swagger/index.html)). It redeploys when either changes on
`main`.

After changing a model, regenerate the copy and commit it. `api/tests/test_contract.py`
fails while the committed file is out of date.

```bash
python scripts/export_openapi.py
```

---

## Contract A: `POST /chat`

The UI sends a question as JSON. The API answers with a stream of
[Server-Sent Events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events)
(`Content-Type: text/event-stream`).

> **Status:** live. With `PIPELINE_MODE=mock` the stream answers
> with the [mock pipeline](#mock-mode).

### Request

```http
POST /chat
Content-Type: application/json
Accept: text/event-stream
```

```json
{
  "question": "What was Apple's total net sales in fiscal year 2022?",
  "session_id": "3f1c2a9e-7d4b-4e0a-9b51-2c6f8d0e4a17"
}
```

| Field | Type | Required | Rules |
|---|---|---|---|
| `question` | string | yes | 1 to `MAX_QUESTION_CHARS` characters (4000 by default). Leading and trailing spaces are removed first, so a question of only spaces is empty. |
| `session_id` | string | yes | Any non-empty string. The UI sends Chainlit's `thread_id`. The API keys the chat history on it. |
| `ticker` | string | no | Search only this company's reports: capital letters, digits, `.` or `-`, up to 10. A ticker outside the assistant's list is answered as `out_of_scope`. |
| `year` | integer | no | Search only the report of this fiscal year. |

The mock pipeline ignores `ticker` and `year`.

The smallest valid request:

```json
{ "question": "What share of its net revenue did Intel's three largest customers account for in 2021 and in 2020?", "session_id": "abc" }
```

### Stream events

Each event is an `event:` line, a `data:` line with JSON, and a blank line. They
come in this order:

| Event | When | `data` | Model |
|---|---|---|---|
| `token` | Once per piece of the answer | `{"text": string}`, to append to the text so far | `TokenEvent` |
| `sources` | Once, after the last `token`, right before `done` | The passages the answer cites, one per report page; empty on a refusal | `SourcesEvent` (list of `Source`) |
| `done` | Once, last, when the answer is complete | `{"answer_type": string}`, one of `grounded`, `not_found`, `out_of_scope`. Unless `grounded`, discard the sources | `DoneEvent` |
| `error` | Instead of `done`, if something fails after the stream started | `{"code": string, "message": string}` | `ErrorEvent` |

`Source`:

| Field | Type | Notes |
|---|---|---|
| `company` | string | `"Apple Inc."` |
| `ticker` | string | `"AAPL"` |
| `year` | int | Fiscal year of the report |
| `page` | int or null | Page number in the PDF; null when unknown |
| `source_file` | string | `"NASDAQ_AAPL_2022.pdf"` |
| `score` | float or null | Retriever similarity, higher is more relevant; null in mock mode |
| `marks` | list of int | The `[n]` numbers the answer cites this page with, ascending; empty in mock mode |

A complete answer:

```text
event: token
data: {"text": "Total net sales were"}

event: token
data: {"text": " $394,328 million in fiscal year 2022,"}

event: token
data: {"text": " up 8% from fiscal year 2021 [1]."}

event: sources
data: [{"company": "Apple Inc.", "ticker": "AAPL", "year": 2022, "page": 24, "source_file": "NASDAQ_AAPL_2022.pdf", "score": 0.83, "marks": [1]}]

event: done
data: {"answer_type": "grounded"}

```

An answer that fails halfway (the status is already 200, so the error travels as
an event and the stream ends there):

```text
event: token
data: {"text": "Total net sales were"}

event: error
data: {"code": "upstream_timeout", "message": "The answer took longer than 60 seconds."}

```

### Invalid requests: `422 invalid_request`

A request that breaks the rules above never opens a stream. It answers 422 with
the API's error body, `{"error": {"code", "message"}}`. The message names the
field.

| Case | Body sent | `message` |
|---|---|---|
| Empty question | `{"question": "", "session_id": "abc"}` | `question: String should have at least 1 character` |
| Only spaces | `{"question": "   ", "session_id": "abc"}` | `question: Value error, question must not be empty` |
| Too long | `{"question": "<4001 characters>", "session_id": "abc"}` | `question: Value error, question must be at most 4000 characters` |
| No `session_id` | `{"question": "Revenue?"}` | `session_id: Field required` |
| Not JSON | `hello` | `0: JSON decode error` |

```json
{
  "error": {
    "code": "invalid_request",
    "message": "session_id: Field required"
  }
}
```

### Errors

Every error leaves the API in one format, `{"error": {"code", "message"}}`, and
never with a stack trace. The code is in
[`api/app/errors.py`](../api/app/errors.py).

- **Before the stream starts**, the error is a normal HTTP response with the
  status of its code and the body above.
- **Once the stream has started**, the status is already 200, so the error is
  the last event of the stream: `event: error` with `data: {"code", "message"}`.
  No `done` follows it.
- If the event iterator ends before its first event, the API returns a 500
  `internal_error` response instead of opening an empty stream.

| Status | `code` | When |
|---|---|---|
| 401 | `unauthorized` | `AUTH_REQUIRED=true` and the bearer token is missing, invalid or expired. |
| 422 | `invalid_request` | The request breaks the rules above: empty or too long question, a missing field, a body that is not JSON. |
| 503 | `pipeline_unavailable` | The pipeline is not built or not ready. |
| 503 | `upstream_rate_limited` | OpenAI rejected a call because of rate limits. |
| 502 | `llm_error` | The chat model call failed, or returned something the pipeline cannot use. |
| 502 | `retrieval_error` | Retrieval failed: embedding the question or querying the vector store. |
| 504 | `upstream_timeout` | A call to OpenAI or to the database took longer than its limit. |
| 500 | `internal_error` | Anything else. The message is fixed (`Something failed inside the API.`); the details go to the API's log. |

The five codes in the middle come from the RAG pipeline, which raises
`RagError(code, message)` (see [`rag-contract.md`](rag-contract.md#errors)); the
API passes its `code` and `message` on unchanged. A route that does not exist or
a wrong method keeps its status (404, 405) with code `invalid_request`. Other
HTTP 4xx errors likewise keep their status and detail. HTTP 5xx errors are
normalized to status 500 with code `internal_error` and the fixed message above;
their original details are not returned to the client.

```json
{
  "error": {
    "code": "upstream_timeout",
    "message": "The answer took longer than 60 seconds."
  }
}
```

The UI's wording for each code is in [`ui/api_client.py`](../ui/api_client.py),
and a test checks that both lists match.

### Mock mode

`PIPELINE_MODE=mock` (opt in; the default is `real`) answers every question with
the same sample sources and tokens, with a short pause between them. It needs no
OpenAI key and no database (`DATABASE_URL` must still be set, as in
`.env.example`, but nothing connects to it). `PIPELINE_MODE=real` switches to the real pipeline.

To simulate a failure, put a marker anywhere in the question:

| Marker | What happens |
|---|---|
| `mock:<code>` | Fails before the first event |
| `mock:<code>:midstream` | Fails after one `token` |
| `mock:out_of_scope`, `mock:not_found` | Refuses: the refusal text, empty `sources`, and that `answer_type` in `done` |

`<code>` is `pipeline_unavailable`, `upstream_rate_limited`, `llm_error`,
`retrieval_error`, `upstream_timeout` or `internal_error`. For example:
`What were Apple's net sales? mock:upstream_timeout:midstream`.
`invalid_request` needs no marker: send an empty question.

The markers act on the pipeline; how each failure looks over HTTP (status code
or `error` event) is API-5 and API-3.

### Streaming behaviour

- The answer is generated by a **background task**, independent of the
  connection. If the client disconnects (the user closes the window), the task
  still runs to its end.
- If the answer takes longer than `REQUEST_TIMEOUT_S` seconds (60 by default),
  it is cut with `upstream_timeout`: an HTTP 504 if nothing was sent yet, an
  `event: error` otherwise.
- If the pipeline could not be built at startup, `/chat` answers
  `503 pipeline_unavailable`.
- The disconnected client does not get the answer back yet. The turn is kept
  in the chat history (`rag.chat_turns`), which the next question of the same
  session reads, but there is no endpoint to fetch it.

### Stop an answer: `POST /sessions/{session_id}/cancel`

Closing the connection does not stop the generation; this does. It cancels the
answer being generated for that `session_id`, so no more tokens are asked from
OpenAI. It always answers `204` with no body, also when nothing is running. The
UI calls it from Chainlit's Stop button.

```bash
curl -i -X POST localhost:8000/sessions/abc/cancel
```

```text
HTTP/1.1 204 No Content
```

The `/chat` stream of the cancelled answer ends without `done` or `error`, after
an SSE comment (`: cancelled`), which clients ignore. The running answers are
tracked in memory, so this assumes a single API process. With
[`AUTH_REQUIRED=true`](#sessions-auth_required), it only cancels the answers of
the person whose token it carries; for another person's `session_id` it also
answers `204` and does nothing.

### Sessions: `AUTH_REQUIRED`

With `AUTH_REQUIRED=true`, `POST /chat`, `POST /chat/sync` and
`POST /sessions/{session_id}/cancel` need the token the auth service returns at
login:

```bash
curl -N -X POST localhost:8000/chat \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"question": "What was Apple'"'"'s revenue in 2022?", "session_id": "abc"}'
```

The API checks the signature (HS256, with `AUTH_JWT_SECRET`) and the expiry
(`exp`), and does not call the auth service. A token that is missing, invalid
or expired gets `401 unauthorized` with a `WWW-Authenticate: Bearer` header.
`GET /health` stays open.

| Variable | Default | Purpose |
|---|---|---|
| `AUTH_REQUIRED` | `false` | `true` turns the check on. The base stack and the demo run without it. |
| `AUTH_JWT_SECRET` | empty | The auth service's secret. Required when `AUTH_REQUIRED=true`, or the API does not start. |

`docker-compose.accounts.yml` turns it on for the API. A token lasts
`AUTH_TOKEN_MINUTES` of the auth service (60 by default) and is not renewed.

**What the UI does.** At login it keeps the token in memory, by username, and
sends it as `Authorization: Bearer` on each question and each cancel. It does not
put it in the Chainlit user, because Chainlit saves that in Postgres and in its
cookie. On a 401 it shows "Session expired" and asks the person to log out and sign
in again. That also happens after a UI restart, which empties the memory while
the cookie (15 days) keeps the person signed in. This assumes one UI process.

### Try it

```bash
uvicorn main:app --reload --port 8000     # from api/
curl -i -X POST localhost:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"question": "", "session_id": "abc"}'
```

Stream the answer (`-N` turns off curl's buffering, so the tokens show up as
they arrive):

```bash
curl -N -X POST localhost:8000/chat \
  -H 'Content-Type: application/json' \
  -H 'Accept: text/event-stream' \
  -d '{"question": "What was Apple'"'"'s total net sales in fiscal year 2022?", "session_id": "abc"}'
```

Then open <http://localhost:8000/docs>: `ChatRequest`, `Source` and the four
events are listed under **Schemas**.

---

## `GET /companies`

The companies and fiscal years that have been indexed, for the UI's pickers.

```json
[{ "ticker": "NTAP", "company": "NetApp, Inc.", "years": [2021, 2022] }]
```

The indexing job writes this list to `data/companies.json`
(`COMPANIES_PATH` changes where the API looks). The API reads it once at
startup, so restart it after indexing. Without the file, or if it cannot be
read, the answer is `[]` and the log has a warning.

## `GET /documents/{file_name}`

The annual report PDF a source points to, for the UI's File column. The UI
links it as `/documents/NASDAQ_NTAP_2022.pdf#page=35`: the browser's PDF viewer
opens the report on that page.

- The PDF answers with `Content-Type: application/pdf`, shown inline. Range
  requests work, so a page far into a large report opens without downloading it all.
- Only names like `NASDAQ_<ticker>_<year>.pdf` are served, from the folder in
  `DOCUMENTS_DIR` (default `data/tech`, where the download job puts them).
  Any other name, including a path, answers `404`, whatever the folder holds.
- A report that is not in the folder answers `404` with the usual error body
  (`invalid_request`).
- It needs no token, also with `AUTH_REQUIRED=true`: a link opens in a new tab,
  which sends no `Authorization` header. The reports are public SEC filings.
- In Compose the folder is `data/tech` under the mounted `./data`. A deployment
  without the PDFs answers `404`, and the UI link then shows that error.

## `POST /chat/sync`

The answer of `/chat` as a single JSON body, to try the API by hand or from
scripts. It takes the same [request](#request) and runs the same pipeline, with
the same `REQUEST_TIMEOUT_S`. The UI uses `/chat`.

```bash
curl -X POST localhost:8000/chat/sync \
  -H 'Content-Type: application/json' \
  -d '{"question": "What was Apple'"'"'s total net sales in fiscal year 2022?", "session_id": "abc"}'
```

```json
{
  "answer": "Total net sales were $394,328 million in fiscal year 2022, up 8% from fiscal year 2021.",
  "sources": [
    {"company": "Apple Inc.", "ticker": "AAPL", "year": 2022, "page": 24, "source_file": "NASDAQ_AAPL_2022.pdf", "score": null, "marks": []}
  ]
}
```

`answer` is the text of every `token` joined, and `sources` is the data of the
`sources` event. [Errors](#errors) have the same codes and body as in `/chat`,
always as an HTTP status: nothing is sent until the answer is complete, so a
failure midway returns no partial answer.
