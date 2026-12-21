"""
Streams the chat model's reply for the real pipeline (ING-7).

OpenAI failures become `RagError` with the codes of docs/rag-contract.md. The
API sends `RagError.message` to the user, so the message says what happened and
what to do; the OpenAI error text goes to the log only.

This module imports `openai`, so it lives outside `app.rag` (standard library
only). The composition root (`app.pipeline`) builds it from the settings.

Owner: RAG pipeline role.
"""

import logging
from collections.abc import AsyncGenerator, Sequence

import openai

from app.rag import RagError
from app.rag.prompt import PromptMessage

logger = logging.getLogger(__name__)

# Seconds to wait for OpenAI to start answering, and between two parts of the
# reply. The whole answer has its own limit (REQUEST_TIMEOUT_S).
LLM_TIMEOUT_S = 30.0


class OpenAIChatModel:
    """The text of a chat completion, piece by piece.

    The client is passed in, so the app builds one at startup and tests pass a
    fake. `temperature=0`: the same question and passages give the same answer
    as far as the model allows. gpt-6 models accept it only with reasoning
    turned off, so they also get `reasoning_effort="none"`.
    """

    def __init__(self, client: openai.AsyncOpenAI, model: str, max_output_tokens: int) -> None:
        self._client = client
        self._model = model
        self._max_output_tokens = max_output_tokens

    async def stream(self, messages: Sequence[PromptMessage]) -> AsyncGenerator[str, None]:
        """Yield the reply to `messages`. Closing the iterator stops the request.

        Raises:
            RagError: "upstream_rate_limited", "upstream_timeout" or "llm_error",
                before the first piece or midstream.
        """
        reasoning = {"reasoning_effort": "none"} if self._model.startswith("gpt-6") else {}
        try:
            response = await self._client.chat.completions.create(
                model=self._model,
                messages=[{"role": m.role, "content": m.content} for m in messages],
                temperature=0,
                max_completion_tokens=self._max_output_tokens,
                stream=True,
                timeout=LLM_TIMEOUT_S,
                **reasoning,
            )
            try:
                async for part in response:
                    if part.choices and (text := part.choices[0].delta.content):
                        yield text
            finally:
                await response.close()
        except openai.RateLimitError as exc:
            logger.warning("Chat completion rate-limited by OpenAI: %s", exc)
            raise RagError(
                "upstream_rate_limited",
                "OpenAI is receiving too many requests. Wait a minute and ask again.",
            ) from exc
        # Checked before OpenAIError: APITimeoutError is one of its subclasses.
        except openai.APITimeoutError as exc:
            logger.warning("Chat completion timed out after %ss", LLM_TIMEOUT_S)
            raise RagError(
                "upstream_timeout",
                f"Writing the answer took longer than {LLM_TIMEOUT_S:g} seconds. Ask again.",
            ) from exc
        except openai.OpenAIError as exc:
            logger.error("Chat completion failed: %s", exc)
            raise RagError(
                "llm_error",
                "The answer could not be written right now. Ask again in a few minutes.",
            ) from exc

    async def aclose(self) -> None:
        await self._client.close()
