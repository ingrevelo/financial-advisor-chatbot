"""
HTTP client for the API's /chat contract A (see api/app/schemas.py and docs/api.md):

    request : {"question": str, "session_id": str}
    response: a Server-Sent Events stream: one "sources" event (a list of
              {company, ticker, year, page, source_file, score}), then one "token"
              event per piece of the answer ({"text": str}), then "done".
              A failure after the stream started arrives as an "error" event.

Every failure is turned into a ChatError with a message that can be shown to the user.

Owner: UI role.
"""

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

import httpx

# Retrieval + generation can take a while; the demo target is ~10 s per answer.
CHAT_TIMEOUT_SECONDS = 60.0
HEALTH_TIMEOUT_SECONDS = 2.0


# Wording for each error code the API sends as {"error": {"code", "message"}} (ticket API-3).
ERROR_MESSAGES = {
    "invalid_request": "The question is not valid. Check that it is not empty or too long.",
    "pipeline_unavailable": "The assistant is not ready yet. Wait a minute and try again.",
    "upstream_rate_limited": "The language model is getting too many requests. Wait a few seconds and try again.",
    "llm_error": "The language model returned an error. Try again.",
    "retrieval_error": "The search over the reports failed. Try again.",
    "upstream_timeout": "The answer took too long. Try a narrower question.",
    "internal_error": "Something failed inside the API. Try again, and tell the team if it keeps happening.",
}


@dataclass(frozen=True)
class ChatResult:
    answer: str
    sources: tuple[dict, ...] = ()


@dataclass(frozen=True)
class StreamEvent:
    kind: str  # "sources", "token" or "done"
    data: Any  # the event's JSON: a list of sources, {"text": str} or {}


class ChatError(Exception):
    """A failure that the UI can explain to the user."""


def ask_stream(question: str, session_id: str, api_url: str) -> Iterator[StreamEvent]:
    """Send one question and yield the stream's events as they arrive.

    Ends after "done". Raises ChatError for anything else: a refused request, an
    "error" event, a stream that stops before "done", or an unreachable API.
    """
    try:
        with httpx.stream(
            "POST",
            f"{api_url.rstrip('/')}/chat",
            json={"question": question, "session_id": session_id},
            headers={"Accept": "text/event-stream"},
            timeout=httpx.Timeout(CHAT_TIMEOUT_SECONDS),
        ) as response:
            if response.is_error:
                response.read()
                raise ChatError(error_text(response))
            for event in parse_sse(response.iter_lines()):
                yield event
                if event.kind == "done":
                    return
            raise ChatError("The answer was cut off before it finished. Try asking again.")
    except httpx.TimeoutException as error:
        raise ChatError(
            "The API took too long to answer. Please try again or ask a narrower question."
        ) from error
    except httpx.HTTPError as error:
        raise ChatError(f"Cannot reach the API at {api_url}. Is it running?") from error


def parse_sse(lines: Iterable[str]) -> Iterator[StreamEvent]:
    """Turn the lines of an event stream into events.

    Follows the SSE rules the contract relies on: "event:" names the event, "data:"
    lines are joined with a newline, a blank line ends the event, and lines that
    start with ":" are comments. Events of an unknown kind are skipped. An "error"
    event is raised as ChatError, with our wording for its code.
    """
    kind, data_lines = None, []
    for line in lines:
        if line == "":
            event = _build_event(kind, data_lines)
            kind, data_lines = None, []
            if event:
                yield event
        elif line.startswith("event:"):
            kind = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:"):].removeprefix(" "))
    event = _build_event(kind, data_lines)  # a stream may end without its final blank line
    if event:
        yield event


def _build_event(kind: str | None, data_lines: list[str]) -> StreamEvent | None:
    if kind not in ("sources", "token", "done", "error"):
        return None
    try:
        data = json.loads("\n".join(data_lines))
    except ValueError as error:
        raise ChatError("The API sent an event that is not valid JSON.") from error
    if kind == "error":
        raise ChatError(_stream_error_text(data))
    if kind == "sources" and not (isinstance(data, list) and all(isinstance(s, dict) for s in data)):
        raise ChatError("The API sent an invalid list of sources.")
    if kind == "token" and not (isinstance(data, dict) and isinstance(data.get("text"), str)):
        raise ChatError("The API sent an invalid piece of the answer.")
    return StreamEvent(kind, data)


def _stream_error_text(data: Any) -> str:
    code = data.get("code") if isinstance(data, dict) else None
    message = data.get("message") if isinstance(data, dict) else None
    if isinstance(code, str) and code in ERROR_MESSAGES:
        return ERROR_MESSAGES[code]
    return message if isinstance(message, str) and message else "The API stopped the answer with an error."


def error_text(response: httpx.Response) -> str:
    """Wording for an error response: ours for a known code, the API's message for another code."""
    generic = f"The API returned an error (HTTP {response.status_code}). Check the API logs."
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):  # not JSON, or JSON that is not an object
        return generic
    if not isinstance(error, dict):
        return generic
    code, message = error.get("code"), error.get("message")
    if isinstance(code, str) and code in ERROR_MESSAGES:
        return ERROR_MESSAGES[code]
    return message if isinstance(message, str) and message else generic


def is_api_up(api_url: str) -> bool:
    """True when GET /health answers 200."""
    try:
        response = httpx.get(
            f"{api_url.rstrip('/')}/health", timeout=HEALTH_TIMEOUT_SECONDS
        )
    except httpx.HTTPError:
        return False
    return response.status_code == 200
