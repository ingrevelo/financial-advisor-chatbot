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
import re
import threading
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
    data: Any  # sources list, token text, or optional done answer_type


class ChatError(Exception):
    """A failure that the UI can explain to the user."""


class ChatStream:
    """The events of one answer, as an iterator that close() can stop from another thread.

    The UI reads the stream in a worker thread. When the user presses Stop, the
    event loop calls close(): that closes the HTTP response, which frees the
    thread even while it waits for the next word, and tells the API to stop
    generating. A closed stream ends quietly instead of raising.
    """

    def __init__(self, question: str, session_id: str, api_url: str):
        self._question, self._session_id, self._api_url = question, session_id, api_url
        self._closed = threading.Event()
        self._response: httpx.Response | None = None
        self._events = self._read()

    def __iter__(self) -> "ChatStream":
        return self

    def __next__(self) -> StreamEvent:
        return next(self._events)

    def close(self) -> None:
        self._closed.set()
        response = self._response
        if response is not None:
            response.close()

    def _read(self) -> Iterator[StreamEvent]:
        """Yield the events up to "done". Raises ChatError for anything else, unless closed."""
        try:
            with httpx.stream(
                "POST",
                f"{self._api_url.rstrip('/')}/chat",
                json={"question": self._question, "session_id": self._session_id},
                headers={"Accept": "text/event-stream"},
                timeout=httpx.Timeout(CHAT_TIMEOUT_SECONDS),
            ) as response:
                self._response = response
                if response.is_error:
                    response.read()
                    raise ChatError(error_text(response))
                for event in parse_sse(iter_sse_lines(response.iter_text())):
                    if self._closed.is_set():
                        return
                    yield event
                    if event.kind == "done":
                        return
                if not self._closed.is_set():
                    raise ChatError("The answer was cut off before it finished. Try asking again.")
        except httpx.TimeoutException as error:
            if not self._closed.is_set():
                raise ChatError(
                    "The API took too long to answer. Please try again or ask a narrower question."
                ) from error
        except (httpx.HTTPError, httpx.StreamError) as error:
            if self._closed.is_set():
                return  # we closed the response ourselves, so the read failing is expected
            if self._response is None:
                raise ChatError(f"Cannot reach the API at {self._api_url}. Is it running?") from error
            raise ChatError("The connection to the API was lost while it was answering. Try again.") from error


def ask_stream(question: str, session_id: str, api_url: str) -> ChatStream:
    """Send one question and return its stream of events (see ChatStream).

    Iterating ends after "done". It raises ChatError for a refused request, an
    "error" event, a stream that stops before "done", or an unreachable API.
    """
    return ChatStream(question, session_id, api_url)


LINE_BREAK = re.compile(r"\r\n|\r|\n")


def iter_sse_lines(chunks: Iterable[str]) -> Iterator[str]:
    """Split decoded text into lines the way the SSE format defines them.

    Only CR, LF and CRLF end a line. str.splitlines (which httpx's iter_lines
    uses) also splits on U+2028, U+0085 and others, and those do appear in text
    taken from PDFs, so a token would be cut in the middle of its JSON.
    """
    buffer, first = "", True
    for chunk in chunks:
        if first:
            chunk, first = chunk.removeprefix("﻿"), False  # a byte order mark is not part of the first line
        buffer += chunk
        start = 0
        while match := LINE_BREAK.search(buffer, start):
            if match.group() == "\r" and match.end() == len(buffer):
                break  # may be the first half of a CRLF split between two chunks
            yield buffer[start : match.start()]
            start = match.end()
        buffer = buffer[start:]
    if buffer:
        yield buffer.removesuffix("\r")


def parse_sse(lines: Iterable[str]) -> Iterator[StreamEvent]:
    """Turn the lines of an event stream into events.

    Follows the SSE rules the contract relies on: "event:" names the event, "data:"
    lines are joined with a newline, a blank line ends the event, and lines that
    start with ":" are comments. Other fields (id, retry) and events of an unknown
    kind are skipped, and so is an event cut off before its blank line. An "error"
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
            kind = line[len("event:") :].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:") :].removeprefix(" "))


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
    if kind == "done" and not (
        isinstance(data, dict)
        and data.get("answer_type") in (None, "grounded", "not_found", "out_of_scope")
    ):
        raise ChatError("The API sent an invalid answer type.")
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
