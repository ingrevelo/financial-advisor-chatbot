# RAG pipeline contract (contract B)

Contract B is the interface between the API and the RAG pipeline: how the API
asks the pipeline a question and the stream of events it gets back. It sits one
step behind contract A ([`api.md`](api.md)), the wire format between the UI and
the API. The API turns contract B's events into contract A's Server-Sent Events.

The source of truth is the code, written as a Python `Protocol` with docstrings
(issue #37, API-12):

| Module | What it holds |
|---|---|
| [`api/app/rag/contract.py`](../api/app/rag/contract.py) | The types, the `RagPipeline` Protocol and `RagError` |
| [`api/app/rag/conformance.py`](../api/app/rag/conformance.py) | Helpers to check a pipeline or a mock against the contract |
| [`api/app/pipeline.py`](../api/app/pipeline.py) | The entry point the API imports: the contract names and `build_pipeline` |
| [`api/tests/test_rag_contract.py`](../api/tests/test_rag_contract.py) | The tests of all of the above |

Who consumes it:

- **The API role.** The FastAPI lifespan builds the pipeline once at startup;
  `/chat` iterates the stream in a background task and forwards each event as
  SSE; a cancel endpoint stops generation. The API's mock pipeline must satisfy
  the same contract.
- **Offline evaluation scripts.** Everything under `api/app/rag/` imports only
  the Python standard library and other `app.rag` modules, so scripts can use
  the pipeline types without FastAPI, pydantic or the API settings. A test
  enforces this rule.

## Entry point

```python
from app.pipeline import RagError, build_pipeline

pipeline = build_pipeline(settings)  # once, at startup
...
await pipeline.aclose()              # once, at shutdown
```

| Name | Signature |
|---|---|
| `build_pipeline` | `build_pipeline(settings: Settings) -> RagPipeline` |
| `RagPipeline.stream_answer` | `stream_answer(question: str, history: Sequence[ConversationTurn], filters: RetrievalFilters \| None = None) -> AsyncGenerator[PipelineEvent, None]` |
| `RagPipeline.aclose` | `async aclose() -> None`: releases resources at shutdown; idempotent |

> **Status:** with `PIPELINE_MODE=mock`, `build_pipeline` returns the mock
> pipeline ([`api.md`](api.md#mock-mode)). With `real`, it returns the pipeline
> over `rag.chunks` and OpenAI ([`rag-pipeline.md`](rag-pipeline.md)).

Implement `stream_answer` as an async generator function (`async def` with
`yield`): the iterator it returns then also has `aclose()`, which the consumer
may call to cancel.

## Types

The value and event types are frozen dataclasses with `slots=True`; `AnswerType`
and `PipelineEvent` are type aliases. All are importable from `app.pipeline` or
`app.rag`.

| Type | Fields | Notes |
|---|---|---|
| `AnswerType` | `"grounded"`, `"not_found"`, `"out_of_scope"` | A `Literal`: answered from the reports, not found in them, or refused |
| `ConversationTurn` | `question: str`, `answer: str` | One finished turn of the conversation |
| `RetrievalFilters` | `ticker: str \| None = None`, `year: int \| None = None` | `None` means no restriction on that field |
| `RetrievedChunk` | `content`, `company`, `ticker`, `year`, `source_file`, `page: int \| None`, `score: float` | One passage from the retriever (a row of `rag.chunks`); `score` is cosine similarity, higher is more relevant |
| `Source` | `company`, `ticker`, `year`, `page: int \| None`, `source_file`, `score: float \| None`, `marks: tuple[int, ...] = ()` | One citation; field for field the same as contract A's `Source` |
| `Sources` | `sources: tuple[Source, ...]` | Event: the passages the answer cites, sent after the last `Token` |
| `Token` | `text: str` | Event: one piece of the answer |
| `Done` | `answer_type: AnswerType` | Event: the answer is complete |
| `PipelineEvent` | `Sources \| Token \| Done` | The type of every event in the stream |

A pipeline `Source` converts to contract A's model with
`schemas.Source(**dataclasses.asdict(source))`; a test checks this.

## The stream: event order

```text
Token(text="...")                  zero or more
Sources(sources=(Source, ...))     exactly once, right before Done (the tuple may be empty)
Done(answer_type="grounded")       exactly once, last
```

- **I1.** Exactly one `Sources`, right before `Done`. It holds only the passages
  the answer cites, so it can be built only once the answer is complete. Its
  tuple may be empty.
- **I2.** Before it, zero or more `Token` events. Concatenating their `text` gives the
  full answer.
- **I3.** The last event is exactly one `Done`, carrying the authoritative
  `answer_type`. Nothing follows it.
- **I4.** When `Done.answer_type` is not `"grounded"`, the consumer must discard
  the sources it received: a refusal shows no sources. Refusals send the
  refusal text as a `Token` and an empty `Sources`.

How each event maps to contract A:

| Contract B | Contract A |
|---|---|
| `Sources(sources)` | `event: sources`, `data: [Source, ...]` |
| `Token(text)` | `event: token`, `data: {"text": "..."}` |
| `Done(answer_type)` | `event: done`, `data: {"answer_type": "..."}` |
| `RagError` raised | contract A's error with the same `code` and `message` |

## Errors

A failure raises `RagError(code, message)` from the iterator, either before the
first event or mid-stream. After raising, the iterator produces no more events.
`error.code` is one of the five codes below (`RAG_ERROR_CODES`), `error.message`
explains the failure, and `str(error)` returns the message. Any other code
raises `ValueError` when the error is built. Every code is also a contract A
`ErrorCode`, and a test checks it.

| Code | When the pipeline raises it |
|---|---|
| `pipeline_unavailable` | The pipeline cannot answer at all: it is not built or not ready. |
| `upstream_rate_limited` | OpenAI rejects a request (embedding or chat completion) because of rate limits. |
| `llm_error` | The chat model call fails for any other reason, or returns a response the pipeline cannot use. |
| `retrieval_error` | Retrieval fails for any other reason: embedding the question or querying `rag.chunks`. |
| `upstream_timeout` | A call to OpenAI or to the database takes longer than its time limit. |

The pipeline never raises contract A's `invalid_request` (request validation
belongs to the API) or `internal_error`. An exception from the stream that is
not a `RagError` is a bug in the pipeline; how to report it is the API's
decision.

## Cancellation

The consumer cancels in one of two ways:

- cancel the task that iterates the stream (`task.cancel()`), or
- call `aclose()` on the iterator returned by `stream_answer`.

Either way the pipeline must stop requesting tokens upstream, release what the
request holds (the open model stream, connections) in a `finally` block, and
never swallow `asyncio.CancelledError`: let it propagate. A generator shaped
like this meets all three:

```python
async def stream_answer(self, question, history, filters=None):
    chunks = await self._retrieve(question, filters)
    stream = await self._start_generation(question, history, chunks)
    try:
        async for text in stream:
            yield Token(text=text)
    finally:
        await stream.close()  # stop requesting tokens upstream
    yield Sources(sources=self._sources(chunks))
    yield Done(answer_type="grounded")
```

`RagPipeline.aclose()` is different: it releases the pipeline's own resources
(connection pools, clients) once, at application shutdown.

## History

`history` holds the previous turns of the conversation as `ConversationTurn`
values, ordered oldest first. It contains only finished turns: the question
being answered is never in it. The API passes the last `HISTORY_TURNS` turns
(5 by default, `0` for none). The pipeline reads `history` and never mutates it.

The API keeps the turns by user and `session_id`. In real mode it stores each finished turn in
the table `rag.chat_turns` of the same Postgres the retriever reads, so a restart of the API or a
second API process keeps the conversations. In mock mode it keeps them in memory. If the
database fails, the API logs a warning and goes on from memory. A turn that ended in an error
is not stored.

## Examples

Consuming the stream, as the API does:

```python
from app.pipeline import Done, RagError, Sources, Token


async def answer(pipeline, question, history, filters):
    sources, pieces = (), []
    try:
        async for event in pipeline.stream_answer(question, history, filters):
            if isinstance(event, Sources):
                sources = event.sources          # forward as `event: sources`
            elif isinstance(event, Token):
                pieces.append(event.text)        # forward as `event: token`
            elif isinstance(event, Done):
                if event.answer_type != "grounded":
                    sources = ()                 # I4: a refusal shows no sources
    except RagError as error:
        ...  # send contract A's error with error.code and error.message
    return "".join(pieces), sources
```

Checking a mock pipeline with the conformance helpers:

```python
import asyncio

from app.pipeline import RagPipeline
from app.rag.conformance import collect_events, validate_event_stream


def test_mock_pipeline_follows_contract_b():
    mock = MockPipeline()
    assert isinstance(mock, RagPipeline)
    events = asyncio.run(collect_events(mock, "What were Apple's net sales in 2022?"))
    validate_event_stream(events)
```

`collect_events(pipeline, question, history=(), filters=None)` iterates the
stream to the end and returns the events in order; a `RagError` propagates
unchanged. `validate_event_stream(events)` returns `None` for a valid stream and
otherwise raises `ContractViolation` (a subclass of `AssertionError`) whose
message starts with the broken invariant, for example
`I3 violated: the stream has no Done event; ...`. It checks I1, I2 and I3,
including that every `Token.text` is a `str` and that `Done.answer_type` is one
of the three allowed values; I4 is a rule for the consumer.

## Open points for the API role

- **(a) Import `RagError` from here.** `RagError` and its codes are defined in
  `app.rag.contract` and re-exported by `app.pipeline`. The API should import it
  instead of declaring its own, so there is a single list of pipeline error
  codes.
- **(b) Chunks always carry `company`, `ticker` and `year`.** `RetrievedChunk`
  and `Source` require them (no defaults), because every citation shows them.
  Every row of `rag.chunks` must have them filled.
