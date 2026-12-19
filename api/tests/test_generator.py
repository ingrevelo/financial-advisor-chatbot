"""
Tests for the chat model (api/app/generator.py). OpenAI is faked: no network
calls and no API key needed.

    pytest api/tests/test_generator.py
"""

import asyncio
from types import SimpleNamespace

import httpx
import openai
import pytest
from app.generator import LLM_TIMEOUT_S, OpenAIChatModel
from app.rag import RagError
from app.rag.prompt import PromptMessage

REQUEST = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
MESSAGES = [PromptMessage("system", "rules"), PromptMessage("user", "Revenue?")]


def part(text):
    return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])


class FakeStream:
    def __init__(self, parts, error=None):
        self.parts = parts
        self.error = error
        self.closed = False

    async def __aiter__(self):
        for item in self.parts:
            yield item
        if self.error is not None:
            raise self.error

    async def close(self):
        self.closed = True


class FakeClient:
    """Stands in for `AsyncOpenAI()`: `chat.completions.create` returns `stream` or raises."""

    def __init__(self, stream=None, error=None):
        self.stream = stream
        self.error = error
        self.calls = []
        self.closed = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.stream

    async def close(self):
        self.closed += 1


def collect(client, model_name="gpt-6-luna"):
    async def run():
        model = OpenAIChatModel(client, model_name, max_output_tokens=1000)
        return [text async for text in model.stream(MESSAGES)]

    return asyncio.run(run())


def test_streams_the_text_of_each_part_and_closes_the_response():
    # The last parts of a real stream carry no choices, or a delta without content.
    stream = FakeStream([part("Revenue "), part(None), SimpleNamespace(choices=[]), part("grew.")])

    assert collect(FakeClient(stream)) == ["Revenue ", "grew."]
    assert stream.closed


# gpt-6 models reason by default and then reject temperature; gpt-4 models do not
# know the reasoning_effort argument.
@pytest.mark.parametrize(
    "model_name, extra",
    [("gpt-6-luna", {"reasoning_effort": "none"}), ("gpt-4o-mini", {})],
)
def test_asks_for_a_deterministic_streamed_answer(model_name, extra):
    client = FakeClient(FakeStream([]))

    collect(client, model_name)

    assert client.calls == [
        {
            "model": model_name,
            "messages": [
                {"role": "system", "content": "rules"},
                {"role": "user", "content": "Revenue?"},
            ],
            "temperature": 0,
            "max_completion_tokens": 1000,
            "stream": True,
            "timeout": LLM_TIMEOUT_S,
            **extra,
        }
    ]


ERRORS = [
    (
        openai.RateLimitError("slow down", response=httpx.Response(429, request=REQUEST), body=None),
        "upstream_rate_limited",
    ),
    (openai.APITimeoutError(request=REQUEST), "upstream_timeout"),
    (openai.APIConnectionError(request=REQUEST), "llm_error"),
    (
        openai.AuthenticationError("bad key sk-123", response=httpx.Response(401, request=REQUEST), body=None),
        "llm_error",
    ),
]


@pytest.mark.parametrize("error, code", ERRORS)
def test_a_failed_request_becomes_a_rag_error(error, code):
    with pytest.raises(RagError) as caught:
        collect(FakeClient(error=error))

    assert caught.value.code == code
    assert "sk-123" not in caught.value.message


@pytest.mark.parametrize("error, code", ERRORS)
def test_a_failure_midstream_becomes_a_rag_error_and_closes_the_response(error, code):
    stream = FakeStream([part("Revenue ")], error=error)

    with pytest.raises(RagError) as caught:
        collect(FakeClient(stream))

    assert caught.value.code == code
    assert stream.closed


def test_stopping_early_closes_the_response():
    stream = FakeStream([part("a"), part("b")])

    async def read_one():
        texts = OpenAIChatModel(FakeClient(stream), "gpt-4o-mini", 1000).stream(MESSAGES)
        await anext(texts)
        await texts.aclose()

    asyncio.run(read_one())

    assert stream.closed


def test_aclose_closes_the_client():
    client = FakeClient()

    asyncio.run(OpenAIChatModel(client, "gpt-4o-mini", 1000).aclose())

    assert client.closed == 1
