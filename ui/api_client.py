"""
HTTP client for the API's /chat contract (see api/app/router.py):

    request : {"question": str, "session_id": str | None}
    response: {"answer": str, "sources": [{company, ticker, year, page, source_file}]}

Every failure is turned into a ChatError with a message that can be shown to the user.

Owner: UI role.
"""

from dataclasses import dataclass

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


class ChatError(Exception):
    """A failure that the UI can explain to the user."""


def ask(question: str, session_id: str, api_url: str) -> ChatResult:
    """Send one question to the API and return the answer with its sources."""
    try:
        response = httpx.post(
            f"{api_url.rstrip('/')}/chat",
            json={"question": question, "session_id": session_id},
            timeout=CHAT_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
    except httpx.TimeoutException as error:
        raise ChatError(
            "The API took too long to answer. Please try again or ask a narrower question."
        ) from error
    except httpx.HTTPStatusError as error:
        raise ChatError(error_text(error.response)) from error
    except httpx.HTTPError as error:
        raise ChatError(
            f"Cannot reach the API at {api_url}. Is it running?"
        ) from error
    except ValueError as error:  # the body is not valid JSON
        raise ChatError("The API sent a response that is not valid JSON.") from error

    return parse_response(payload)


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


def parse_response(payload: object) -> ChatResult:
    """Validate the response body against the contract."""
    if not isinstance(payload, dict) or not isinstance(payload.get("answer"), str):
        raise ChatError("The API response does not contain an answer.")
    sources = payload.get("sources") or []
    if not isinstance(sources, list) or not all(isinstance(s, dict) for s in sources):
        raise ChatError("The API response has an invalid list of sources.")
    return ChatResult(answer=payload["answer"], sources=tuple(sources))


def is_api_up(api_url: str) -> bool:
    """True when GET /health answers 200."""
    try:
        response = httpx.get(
            f"{api_url.rstrip('/')}/health", timeout=HEALTH_TIMEOUT_SECONDS
        )
    except httpx.HTTPError:
        return False
    return response.status_code == 200
