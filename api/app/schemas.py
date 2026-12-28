"""
Contract A: what the UI sends to POST /chat and the events it gets back.

The request is JSON. The answer is a Server-Sent Events (SSE) stream, in this
order:

    event: token     data: {"text": "..."}                one per token
    event: sources   data: [Source, ...]                  once, after the last token
    event: done      data: {"answer_type": "grounded"}     once, last

If something fails after the stream has started (the status is already 200),
the stream ends with:

    event: error     data: {"code": "...", "message": "..."}

Before the stream starts, an error is a normal HTTP response with the body
{"error": {"code": "...", "message": "..."}}.

FastAPI publishes these models in the OpenAPI spec (/docs, /openapi.json).
Examples for every case live in docs/api.md.

Owner: API role. Agreed with the UI role (rol 7).
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel, field_validator

from app.rag.contract import AnswerType
from app.settings import get_settings

# ---- Companies ---------------------------------------------------------------


class Company(BaseModel):
    """One entry of GET /companies."""

    ticker: str
    company: str
    years: list[int]


# ---- Request ----------------------------------------------------------------


class ChatRequest(BaseModel):
    """Body of POST /chat."""

    question: str = Field(
        min_length=1,
        description=(
            "The user's question, from 1 to MAX_QUESTION_CHARS characters "
            "(4000 by default). Leading and trailing spaces are removed, so a "
            "question made only of spaces counts as empty."
        ),
        examples=["What was Apple's total net sales in fiscal year 2022?"],
    )
    session_id: str = Field(
        min_length=1,
        description=(
            "Any non-empty string that identifies the conversation. The UI "
            "sends Chainlit's thread_id. The API keys the chat history on it."
        ),
        examples=["3f1c2a9e-7d4b-4e0a-9b51-2c6f8d0e4a17"],
    )
    ticker: str | None = Field(
        default=None,
        pattern=r"^[A-Z][A-Z0-9.-]{0,9}$",
        description="Search only this company's reports. See GET /companies.",
        examples=["AAPL"],
    )
    year: int | None = Field(
        default=None,
        ge=1990,
        le=2100,
        description="Search only the report of this fiscal year.",
        examples=[2022],
    )
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "question": "What was Apple's total net sales in fiscal year 2022?",
                    "session_id": "3f1c2a9e-7d4b-4e0a-9b51-2c6f8d0e4a17",
                }
            ]
        }
    )

    @field_validator("question")
    @classmethod
    def _question_length(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("question must not be empty")
        limit = get_settings().max_question_chars
        if len(value) > limit:
            raise ValueError(f"question must be at most {limit} characters")
        return value


# ---- Stream events ----------------------------------------------------------


class Source(BaseModel):
    """One citation: a page of an annual report that the answer is based on."""

    company: str = Field(examples=["Apple Inc."])
    ticker: str = Field(examples=["AAPL"])
    year: int = Field(examples=[2022])
    page: int | None = Field(
        default=None, description="Page number in the PDF, null when unknown.", examples=[24]
    )
    source_file: str = Field(examples=["NASDAQ_AAPL_2022.pdf"])
    score: float | None = Field(
        default=None,
        description="Retriever similarity, higher is more relevant. Null in mock mode.",
        examples=[0.83],
    )
    marks: tuple[int, ...] = Field(
        default=(),
        description="The [n] numbers the answer cites this page with, ascending. Can be empty.",
        examples=[[3, 4]],
    )


class SourcesEvent(RootModel[list[Source]]):
    """`event: sources`. Sent once, after the last token. The list can be empty."""


class TokenEvent(BaseModel):
    """`event: token`. One piece of the answer, to append to what came before."""

    text: str = Field(examples=["Apple"])


class DoneEvent(BaseModel):
    """`event: done`. Sent once, last, when the answer is complete."""

    model_config = ConfigDict(extra="forbid")

    answer_type: AnswerType = Field(
        description="Outcome of the answer. Unless `grounded`, show no sources.",
        examples=["grounded"],
    )


ErrorCode = Literal[
    "invalid_request",
    "unauthorized",
    "pipeline_unavailable",
    "upstream_rate_limited",
    "llm_error",
    "retrieval_error",
    "upstream_timeout",
    "internal_error",
]


class ErrorEvent(BaseModel):
    """`event: error`. Ends the stream when something fails after it started."""

    code: ErrorCode = Field(examples=["upstream_timeout"])
    message: str = Field(examples=["The answer took longer than 60 seconds."])


# Event name -> model of its `data:` line. The order is the order on the wire.
STREAM_EVENTS: dict[str, type[BaseModel]] = {
    "sources": SourcesEvent,
    "token": TokenEvent,
    "done": DoneEvent,
    "error": ErrorEvent,
}


# ---- Errors before the stream starts ----------------------------------------


class ErrorResponse(BaseModel):
    """Body of every non-200 response: {"error": {"code", "message"}}."""

    error: ErrorEvent

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "error": {
                        "code": "invalid_request",
                        "message": "question: Value error, question must not be empty",
                    }
                }
            ]
        }
    )


# ---- POST /chat/sync --------------------------------------------------------


class ChatResponse(BaseModel):
    """Body of POST /chat/sync: the whole answer of /chat."""

    answer: str = Field(examples=["Total net sales were $394,328 million."])
    sources: list[Source]


# ---- OpenAPI description of /chat's responses ------------------------------


def _ref(model: type) -> dict:
    return {"$ref": f"#/components/schemas/{model.__name__}"}


# /chat streams, so FastAPI cannot infer its responses from a response_model.
# They are described here for the OpenAPI spec; main.py adds the models to
# components/schemas so these $refs resolve.
SSE_DESCRIPTION = (
    "Server-Sent Events, in this order: one `token` event per piece of the "
    "answer, one `sources` event with the passages it cites, then `done`. A failure after the stream has "
    "started ends it with an `error` event instead of `done`. Each event's "
    "`data:` line is JSON in the schema of the same name below."
)
SSE_EXAMPLE = (
    "event: token\n"
    'data: {"text": "Total net sales were"}\n\n'
    "event: token\n"
    'data: {"text": " $394,328 million."}\n\n'
    "event: sources\n"
    'data: [{"company": "Apple Inc.", "ticker": "AAPL", "year": 2022, "page": 24, '
    '"source_file": "NASDAQ_AAPL_2022.pdf", "score": 0.83}]\n\n'
    "event: done\n"
    'data: {"answer_type": "grounded"}\n\n'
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
    401: {
        "description": "Missing, invalid or expired bearer token. Only when `AUTH_REQUIRED=true`. Code `unauthorized`.",
        "content": {"application/json": {"schema": _ref(ErrorResponse)}},
    },
    422: {
        "description": "Invalid request: empty or too long question, or a missing field. Code `invalid_request`.",
        "content": {"application/json": {"schema": _ref(ErrorResponse)}},
    },
    # The status of each code is in app/errors.py (STATUS_BY_CODE).
    500: {
        "description": "Unexpected failure inside the API. Code `internal_error`.",
        "content": {"application/json": {"schema": _ref(ErrorResponse)}},
    },
    502: {
        "description": "The chat model or the retrieval failed. Code `llm_error` or `retrieval_error`.",
        "content": {"application/json": {"schema": _ref(ErrorResponse)}},
    },
    503: {
        "description": "The pipeline is not available, or OpenAI rate-limited it. Code `pipeline_unavailable` or `upstream_rate_limited`.",
        "content": {"application/json": {"schema": _ref(ErrorResponse)}},
    },
    504: {
        "description": "OpenAI or the database took too long. Code `upstream_timeout`.",
        "content": {"application/json": {"schema": _ref(ErrorResponse)}},
    },
}
