"""
HTTP routes for the API.

Defines the contract the UI depends on (contract A, see app/schemas.py and
docs/api.md).

Owner: API role.
"""

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.schemas import CHAT_RESPONSES, ChatRequest

router = APIRouter()


class EventStreamResponse(StreamingResponse):
    """A StreamingResponse that declares text/event-stream, also in the OpenAPI spec."""

    media_type = "text/event-stream"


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
