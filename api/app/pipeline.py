"""
Entry point of the RAG pipeline for the API (contract B).

The API imports everything it needs from this module: the contract types,
re-exported from `app.rag.contract`, and `build_pipeline`, which the FastAPI
lifespan calls once at startup. docs/rag-contract.md describes the contract.

This is the composition root: the only pipeline module that may import the
API's configuration (`app.settings`). Everything under `app.rag` stays
framework-free.

Owner: RAG pipeline role.
"""

import openai
from psycopg_pool import AsyncConnectionPool

from app.embedding import QueryEmbedder
from app.mock_pipeline import MockPipeline
from app.rag import (
    RAG_ERROR_CODES,
    AnswerType,
    ConversationTurn,
    Done,
    PipelineEvent,
    RagError,
    RagErrorCode,
    RagPipeline,
    RetrievalFilters,
    RetrievedChunk,
    Source,
    Sources,
    Token,
)
from app.retriever import HybridRetriever
from app.settings import Settings

# Seconds a search waits for a free database connection before failing with
# "retrieval_error", like EMBEDDING_TIMEOUT_S for OpenAI.
POOL_TIMEOUT_S = 10.0

__all__ = [
    "RAG_ERROR_CODES",
    "AnswerType",
    "ConversationTurn",
    "Done",
    "PipelineEvent",
    "RagError",
    "RagErrorCode",
    "RagPipeline",
    "RetrievalFilters",
    "RetrievedChunk",
    "Source",
    "Sources",
    "Token",
    "build_pipeline",
    "build_retriever",
]


def build_pipeline(settings: Settings) -> RagPipeline:
    """Build the pipeline PIPELINE_MODE asks for. Called once at startup.

    "mock" returns the mock pipeline. "real" is not available yet: the retriever
    and the generator are still to be written.

    Raises:
        RagError: with code "pipeline_unavailable", in real mode.
    """
    if settings.pipeline_mode == "mock":
        return MockPipeline()
    raise RagError(
        "pipeline_unavailable",
        "The real RAG pipeline is not implemented yet: the retriever and the generator "
        "are still pending.",
    )


async def build_retriever(settings: Settings) -> HybridRetriever:
    """Build the hybrid retriever from the settings. Called once at startup.

    It opens a pool of connections to DATABASE_URL and an OpenAI client for
    the question's embedding. The pool connects in the background: a wrong
    DATABASE_URL shows up on the first search, as "retrieval_error". Call
    `aclose()` on the retriever at shutdown to close the connections.

    Not used by `build_pipeline` yet: the real pipeline needs the generator
    too (ING-7).
    """
    pool = AsyncConnectionPool(settings.database_url, open=False, timeout=POOL_TIMEOUT_S)
    await pool.open()
    embedder = QueryEmbedder(
        openai.AsyncOpenAI(api_key=settings.openai_api_key),
        settings.openai_embedding_model,
        settings.openai_embedding_dimensions,
    )
    return HybridRetriever(
        pool,
        embedder,
        top_k=settings.top_k,
        rrf_k=settings.rrf_k,
        table_boost=settings.table_boost_enabled,
    )
