"""
HTTP routes for the API.

Defines the contract the UI depends on (contract A, see app/schemas.py and
docs/api.md). Agreeing on this contract early lets the UI and the RAG
pipeline be developed in parallel (see README "Role split").

Owner: API role.
"""

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.schemas import STREAM_EVENTS, ChatRequest, ErrorResponse

router = APIRouter()


class EventStreamResponse(StreamingResponse):
    """A StreamingResponse that declares text/event-stream, also in the OpenAPI spec."""

    media_type = "text/event-stream"


def _ref(model: type) -> dict:
    return {"$ref": f"#/components/schemas/{model.__name__}"}


# The stream has no response_model, so its events are described here. main.py
# adds the event models to components/schemas so these $refs resolve.
SSE_DESCRIPTION = (
    "Server-Sent Events, in this order: one `sources` event, one `token` event "
    "per piece of the answer, then `done`. A failure after the stream has "
    "started ends it with an `error` event instead of `done`. Each event's "
    "`data:` line is JSON in the schema of the same name below."
)
SSE_EXAMPLE = (
    "event: sources\n"
    'data: [{"company": "Apple Inc.", "ticker": "AAPL", "year": 2022, "page": 24, '
    '"source_file": "NASDAQ_AAPL_2022.pdf", "score": 0.83}]\n\n'
    "event: token\n"
    'data: {"text": "Total net sales were"}\n\n'
    "event: token\n"
    'data: {"text": " $394,328 million."}\n\n'
    "event: done\n"
    "data: {}\n\n"
)

CHAT_RESPONSES = {
    200: {
        "description": SSE_DESCRIPTION,
        "content": {
            "text/event-stream": {
                "schema": {
                    "type": "string",
                    "x-sse-events": {name: _ref(model) for name, model in STREAM_EVENTS.items()},
                },
                "example": SSE_EXAMPLE,
            }
        },
    },
    422: {
        "description": "Invalid request: empty or too long question, or a missing field. Code `invalid_request`.",
        "content": {"application/json": {"schema": _ref(ErrorResponse)}},
    },
}


@router.post(
    "/chat",
    response_class=EventStreamResponse,
    responses=CHAT_RESPONSES,
    summary="Ask a question and stream the answer",
)
async def chat(request: ChatRequest):
    """Main endpoint: a question in, a stream of sources and answer tokens out.

    NOTE: Placeholder. The SSE stream is built in API-5, on top of the mock
    pipeline (API-4). The request validation of contract A already applies.
    """
    raise NotImplementedError("/chat streaming is not implemented yet (API-5).")
