"""
Tests for the question embedder (api/app/embedding.py). OpenAI is faked: no
network calls and no API key needed.

    pip install -r api/requirements.txt pytest
    pytest api/tests/test_embedding.py
"""

import asyncio
from types import SimpleNamespace

import httpx
import openai
import pytest
from app.embedding import EMBEDDING_TIMEOUT_S, QueryEmbedder
from app.rag import RagError

MODEL = "text-embedding-3-small"
DIMS = 4
REQUEST = httpx.Request("POST", "https://api.openai.com/v1/embeddings")


class FakeEmbeddings:
    """Stands in for `AsyncOpenAI().embeddings`: returns `vectors` or raises `error`."""

    def __init__(self, vectors=None, error=None):
        self.vectors = vectors if vectors is not None else [[0.1, 0.2, 0.3, 0.4]]
        self.error = error
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(data=[SimpleNamespace(embedding=v) for v in self.vectors])


def embedder(fake):
    return QueryEmbedder(SimpleNamespace(embeddings=fake), MODEL, DIMS)


def embed(fake, question="What were NetApp's revenues in 2022?"):
    return asyncio.run(embedder(fake).embed(question))


def test_returns_the_vector():
    assert embed(FakeEmbeddings()) == [0.1, 0.2, 0.3, 0.4]


def test_sends_question_model_dimensions_and_timeout():
    fake = FakeEmbeddings()
    embed(fake, "Apple net sales 2022")
    assert fake.calls == [
        {
            "model": MODEL,
            "input": "Apple net sales 2022",
            "dimensions": DIMS,
            "timeout": EMBEDDING_TIMEOUT_S,
        }
    ]


@pytest.mark.parametrize(
    "error, code",
    [
        (
            openai.RateLimitError("slow down", response=httpx.Response(429, request=REQUEST), body=None),
            "upstream_rate_limited",
        ),
        (openai.APITimeoutError(request=REQUEST), "upstream_timeout"),
        (openai.APIConnectionError(request=REQUEST), "retrieval_error"),
        (
            openai.AuthenticationError("bad key", response=httpx.Response(401, request=REQUEST), body=None),
            "retrieval_error",
        ),
    ],
)
def test_openai_errors_become_rag_errors(error, code):
    with pytest.raises(RagError) as exc:
        embed(FakeEmbeddings(error=error))
    assert exc.value.code == code
    assert exc.value.__cause__ is error


def test_error_message_does_not_leak_openai_details():
    error = openai.AuthenticationError(
        "Incorrect API key provided: sk-secret", response=httpx.Response(401, request=REQUEST), body=None
    )
    with pytest.raises(RagError) as exc:
        embed(FakeEmbeddings(error=error))
    assert "sk-secret" not in exc.value.message
    assert "Ask again" in exc.value.message


def test_wrong_dimensions_is_a_retrieval_error():
    with pytest.raises(RagError) as exc:
        embed(FakeEmbeddings(vectors=[[0.1, 0.2]]))
    assert exc.value.code == "retrieval_error"


def test_empty_response_is_a_retrieval_error():
    with pytest.raises(RagError) as exc:
        embed(FakeEmbeddings(vectors=[]))
    assert exc.value.code == "retrieval_error"
