"""
Embeds the user's question for the hybrid retriever (ING-6).

The question must be embedded with the same model and dimensions used to index
`rag.chunks` (scripts/index_documents.py): otherwise the vectors are not
comparable. Both sides read them from OPENAI_EMBEDDING_MODEL and
OPENAI_EMBEDDING_DIMENSIONS.

OpenAI failures become `RagError` with the codes of docs/rag-contract.md. The
API sends `RagError.message` to the user, so the message says what happened and
what to do; the OpenAI error text goes to the log only.

This module imports `openai`, so it lives outside `app.rag` (standard library
only). The composition root (`app.pipeline`) builds it from the settings.

Owner: RAG pipeline role.
"""

import logging

import openai

from app.rag import RagError

logger = logging.getLogger(__name__)

# Seconds to wait for one embeddings call. A single question embeds in well
# under a second; the whole answer has its own limit (REQUEST_TIMEOUT_S).
EMBEDDING_TIMEOUT_S = 10.0


class QueryEmbedder:
    """Turns a question into a vector with the OpenAI embeddings API.

    The client is passed in, so the app builds one at startup and reuses it,
    and tests pass a fake. The OpenAI SDK retries rate limits, timeouts and
    server errors on its own (`max_retries`, 2 by default) before raising.
    """

    def __init__(self, client: openai.AsyncOpenAI, model: str, dimensions: int) -> None:
        self._client = client
        self._model = model
        self._dimensions = dimensions

    async def embed(self, question: str) -> list[float]:
        """Return the embedding of `question`.

        Raises:
            RagError: "upstream_rate_limited" if OpenAI rate-limits the call,
                "upstream_timeout" if it takes longer than EMBEDDING_TIMEOUT_S,
                "retrieval_error" for any other failure, including a vector of
                the wrong size.
        """
        try:
            response = await self._client.embeddings.create(
                model=self._model,
                input=question,
                dimensions=self._dimensions,
                timeout=EMBEDDING_TIMEOUT_S,
            )
        except openai.RateLimitError as exc:
            logger.warning("Embedding rate-limited by OpenAI: %s", exc)
            raise RagError(
                "upstream_rate_limited",
                "OpenAI is receiving too many requests. Wait a minute and ask again.",
            ) from exc
        # Checked before OpenAIError: APITimeoutError is one of its subclasses.
        except openai.APITimeoutError as exc:
            logger.warning("Embedding timed out after %ss", EMBEDDING_TIMEOUT_S)
            raise RagError(
                "upstream_timeout",
                f"Searching the reports took longer than {EMBEDDING_TIMEOUT_S:g} seconds. Ask again.",
            ) from exc
        except openai.OpenAIError as exc:
            logger.error("Embedding failed: %s", exc)
            raise _search_failed() from exc

        if not response.data:
            logger.error("Embedding response has no vectors")
            raise _search_failed()
        vector = response.data[0].embedding
        if len(vector) != self._dimensions:
            # A mismatch means the settings differ from the ones used to index.
            logger.error("Embedding has %d dimensions, expected %d", len(vector), self._dimensions)
            raise _search_failed()
        return vector


def _search_failed() -> RagError:
    return RagError(
        "retrieval_error",
        "The reports could not be searched right now. Ask again in a few minutes.",
    )
