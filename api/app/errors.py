"""
The API's errors: one format, {"error": {"code", "message"}}, for every failure.

- Before the stream starts, the error is an HTTP response with the status of
  its code (STATUS_BY_CODE) and the ErrorResponse body.
- Once the stream has started (the status is already 200), it is the last
  event of the stream: `event: error` with the same {"code", "message"}.

`register_error_handlers` installs the handlers that produce the first case;
`stream_events` builds a /chat response that produces both. No error leaves
the API in another format or with a stack trace: unexpected exceptions become
`internal_error` with a fixed message, and their details go to the log.

Owner: API role. docs/api.md has the table of codes.
"""

import logging
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.auth import Unauthorized
from app.pipeline import RagError
from app.schemas import ErrorCode, ErrorEvent, ErrorResponse

logger = logging.getLogger(__name__)

# The HTTP status of each code, when the error comes before the stream.
STATUS_BY_CODE: dict[ErrorCode, int] = {
    "invalid_request": 422,
    "unauthorized": 401,
    "pipeline_unavailable": 503,
    "upstream_rate_limited": 503,
    "llm_error": 502,
    "retrieval_error": 502,
    "upstream_timeout": 504,
    "internal_error": 500,
}

# What the client sees for an unexpected exception. Its details stay in the log.
INTERNAL_ERROR_MESSAGE = "Something failed inside the API."


def error_response(code: ErrorCode, message: str, status: int | None = None) -> JSONResponse:
    """The ErrorResponse body, with the code's status unless another is given."""
    body = ErrorResponse(error=ErrorEvent(code=code, message=message))
    return JSONResponse(status_code=status or STATUS_BY_CODE[code], content=body.model_dump())


def sse_error(code: ErrorCode, message: str) -> str:
    """The `event: error` that ends a stream that has already started."""
    data = ErrorEvent(code=code, message=message).model_dump_json()
    return f"event: error\ndata: {data}\n\n"


def _validation_message(error: RequestValidationError) -> str:
    """One readable line per problem, e.g. "question: Field required"."""
    parts = []
    for item in error.errors():
        location = ".".join(str(p) for p in item["loc"] if p != "body") or "body"
        parts.append(f"{location}: {item['msg']}")
    return "; ".join(parts)


async def _invalid_request(_: Request, error: RequestValidationError) -> JSONResponse:
    """A request that breaks contract A answers 422 with code invalid_request."""
    return error_response("invalid_request", _validation_message(error))


async def _http_error(_: Request, error: StarletteHTTPException) -> JSONResponse:
    """Keep 4xx details; normalize 5xx errors to a generic internal error."""
    if error.status_code >= 500:
        return error_response("internal_error", INTERNAL_ERROR_MESSAGE)
    return error_response("invalid_request", str(error.detail), status=error.status_code)


async def _rag_error(_: Request, error: RagError) -> JSONResponse:
    """A pipeline failure keeps its code and message, with the code's status."""
    return error_response(error.code, error.message)


async def _unauthorized(_: Request, error: Unauthorized) -> JSONResponse:
    response = error_response("unauthorized", str(error))
    response.headers["WWW-Authenticate"] = "Bearer"
    return response


async def _internal_error(_: Request, error: Exception) -> JSONResponse:
    """Any other exception is a bug: a fixed message, never the exception.

    Starlette re-raises the exception after this response is sent, so the
    server logs it with its traceback.
    """
    return error_response("internal_error", INTERNAL_ERROR_MESSAGE)


def register_error_handlers(app: FastAPI) -> None:
    """Make every error before the stream answer in the API's format."""
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RagError, _rag_error)
    app.add_exception_handler(Unauthorized, _unauthorized)
    app.add_exception_handler(Exception, _internal_error)


async def stream_events(events: AsyncIterator[str]) -> JSONResponse | StreamingResponse:
    """A text/event-stream response for `events`, already formatted as SSE.

    The first event is read before the response is built, so a failure there
    still answers with an HTTP status (through the handlers above). A failure
    after it ends the stream with `event: error`.
    """
    try:
        first = await anext(events)
    except StopAsyncIteration:
        logger.error("Event stream ended before producing its first event")
        return error_response("internal_error", INTERNAL_ERROR_MESSAGE)

    async def body() -> AsyncIterator[str]:
        yield first
        try:
            async for event in events:
                yield event
        except RagError as error:
            yield sse_error(error.code, error.message)
        except Exception:
            logger.exception("Unexpected error while streaming the answer")
            yield sse_error("internal_error", INTERNAL_ERROR_MESSAGE)

    return StreamingResponse(body(), media_type="text/event-stream")
