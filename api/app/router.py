"""
HTTP routes for the API.

Defines the contract the UI depends on (contract A, see app/schemas.py and
docs/api.md).

Owner: API role.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import asdict

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse

from app.auth import current_user
from app.errors import INTERNAL_ERROR_MESSAGE, error_response, stream_events
from app.history import ChatHistory, PgChatHistory
from app.pipeline import (
    ConversationTurn,
    Done,
    PipelineEvent,
    RagError,
    RagPipeline,
    RetrievalFilters,
    Sources,
    Token,
)
from app.schemas import (
    CHAT_RESPONSES,
    ChatRequest,
    ChatResponse,
    Company,
    DoneEvent,
    Source,
    SourcesEvent,
    TokenEvent,
)
from app.settings import get_settings

logger = logging.getLogger(__name__)

router = APIRouter()

# The running generations, with their session_id and the user who asked (None
# when AUTH_REQUIRED is off). This also keeps a strong
# reference to each: the event loop only keeps weak ones, so a task nobody
# references can be garbage-collected mid-answer.
_generations: dict[asyncio.Task, tuple[str, str | None]] = {}

# An SSE comment: clients ignore it. It lets an answer cancelled before its
# first event close as an empty stream instead of failing as internal_error.
CANCELLED_COMMENT = ": cancelled\n\n"


class EventStreamResponse(StreamingResponse):
    """A StreamingResponse that declares text/event-stream, also in the OpenAPI spec."""

    media_type = "text/event-stream"


def to_sse(event: PipelineEvent | str) -> str:
    """A pipeline event as the SSE event of the same name in contract A.

    A string is already SSE (CANCELLED_COMMENT) and passes through.
    """
    match event:
        case str():
            return event
        case Sources():
            name, data = "sources", SourcesEvent([Source(**asdict(s)) for s in event.sources])
        case Token():
            name, data = "token", TokenEvent(text=event.text)
        case Done():
            name, data = "done", DoneEvent(answer_type=event.answer_type)
    return f"event: {name}\ndata: {data.model_dump_json()}\n\n"


async def _generate(
    pipeline: RagPipeline,
    body: ChatRequest,
    queue: asyncio.Queue,
    timeout_s: int,
    history: ChatHistory | PgChatHistory | None,
    user: str | None,
) -> None:
    """Run the pipeline to its end and put each event in `queue`.

    It never reads from the connection, so it keeps going if the client leaves.
    A failure goes into the queue as the exception. The pipeline gets the earlier turns of
    the session, and a turn that ends with `Done` becomes part of them.
    """
    filters = None
    if body.ticker is not None or body.year is not None:
        filters = RetrievalFilters(ticker=body.ticker, year=body.year)
    earlier = await history.turns(user, body.session_id) if history is not None else ()
    answer: list[str] = []
    finished = False
    try:
        async with asyncio.timeout(timeout_s):
            async for event in pipeline.stream_answer(body.question, earlier, filters):
                queue.put_nowait(event)
                if isinstance(event, Token):
                    answer.append(event.text)
                elif isinstance(event, Done):
                    finished = True
    except TimeoutError:
        queue.put_nowait(
            RagError("upstream_timeout", f"The answer took longer than {timeout_s} seconds.")
        )
    except Exception as error:
        if not isinstance(error, RagError):
            logger.exception("Unexpected error while generating the answer")
        queue.put_nowait(error)
    else:
        if finished and history is not None:
            await history.add(
                user, body.session_id, ConversationTurn(body.question, "".join(answer))
            )


def start_generation(
    pipeline: RagPipeline,
    body: ChatRequest,
    timeout_s: int,
    user: str | None = None,
    history: ChatHistory | PgChatHistory | None = None,
) -> AsyncIterator[PipelineEvent | str]:
    """Start the answer as a background task; return its events as they arrive.
"""
    # Unbounded on purpose: an answer is a few KB, so the task never waits for a reader.
    queue: asyncio.Queue = asyncio.Queue()
    task = asyncio.create_task(_generate(pipeline, body, queue, timeout_s, history, user))
    _generations[task] = (body.session_id, user)

    # A done callback, not a `finally` in the task: a task cancelled before its
    # first step never runs its body, and `None` must always close the queue.
    def close(task: asyncio.Task) -> None:
        del _generations[task]
        if task.cancelled():
            queue.put_nowait(CANCELLED_COMMENT)
        queue.put_nowait(None)

    task.add_done_callback(close)

    async def events() -> AsyncIterator[PipelineEvent]:
        while (item := await queue.get()) is not None:
            if isinstance(item, Exception):
                raise item
            yield item

    return events()


def _history(request: Request) -> ChatHistory | PgChatHistory | None:
    """The conversation store built at startup; `None` when the app has none."""
    return getattr(request.app.state, "history", None)


def _ready_pipeline(request: Request) -> RagPipeline:
    """The pipeline built at startup, or `pipeline_unavailable`."""
    pipeline = request.app.state.pipeline
    if pipeline is None:
        raise RagError("pipeline_unavailable", request.app.state.pipeline_error)
    return pipeline


@router.post(
    "/chat",
    response_class=EventStreamResponse,
    responses=CHAT_RESPONSES,
    summary="Ask a question and stream the answer",
)
async def chat(body: ChatRequest, request: Request, user: str | None = Depends(current_user)):
    """Main endpoint: a question in, a stream of sources and answer tokens out.

    The answer is generated by a background task, so it finishes even if the
    client disconnects. It is cut with `upstream_timeout` after
    REQUEST_TIMEOUT_S seconds, and by POST /sessions/{session_id}/cancel.
    """
    pipeline = _ready_pipeline(request)
    events = start_generation(
        pipeline, body, get_settings().request_timeout_s, user, _history(request)
    )
    return await stream_events(to_sse(e) async for e in events)


@router.post(
    "/chat/sync",
    response_model=ChatResponse,
    # Same errors as /chat.
    responses={status: doc for status, doc in CHAT_RESPONSES.items() if status != 200},
    summary="Ask a question and get the whole answer",
)
async def chat_sync(
    body: ChatRequest, request: Request, user: str | None = Depends(current_user)
):
    """/chat for scripts and manual tests: the same answer as one JSON body.

    Any failure is an HTTP error, even one that /chat would report midstream.
    """
    events = start_generation(
        _ready_pipeline(request), body, get_settings().request_timeout_s, user, _history(request)
    )
    sources, tokens, done = [], [], False
    async for event in events:
        match event:
            case Sources():
                sources = [asdict(s) for s in event.sources]
            case Token():
                tokens.append(event.text)
            case Done():
                done = True
                if event.answer_type != "grounded":
                    sources = []  # a refusal shows no sources (contract B, I4)
    if not done:
        logger.error("Pipeline ended without a Done event")
        return error_response("internal_error", INTERNAL_ERROR_MESSAGE)
    return {"answer": "".join(tokens), "sources": sources}


@router.get("/companies", summary="List the indexed companies")
async def companies(request: Request) -> list[Company]:
    """The companies and fiscal years that can be asked about. Empty before indexing."""
    return request.app.state.companies


@router.post(
    "/sessions/{session_id:path}/cancel",  # any non-empty string, "/" too
    status_code=204,
    response_class=Response,
    # Declared so the spec shows the API's error body, not FastAPI's default 422.
    responses={
        401: CHAT_RESPONSES[401],
        422: CHAT_RESPONSES[422] | {"description": "Code `invalid_request`."},
    },
    summary="Stop the answer being generated",
)
async def cancel(session_id: str, user: str | None = Depends(current_user)) -> None:
    """Cancel the generations of this conversation, so no more tokens are asked for.

    Their streams end without `done`. Answers 204 also when nothing is running,
    or when the conversation belongs to another user.
    """
    for task, (session, owner) in list(_generations.items()):
        if session == session_id and owner == user:
            task.cancel()
