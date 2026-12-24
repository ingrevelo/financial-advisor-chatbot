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

import asyncio
from pathlib import Path

import openai
from psycopg_pool import AsyncConnectionPool

from app.companies import load_companies
from app.embedding import QueryEmbedder
from app.generator import OpenAIChatModel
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
from app.rag.answer import AnswerPipeline
from app.rag.coverage import Coverage
from app.rag.mentions import CompanyDirectory
from app.retriever import HybridRetriever
from app.settings import Settings

# Seconds a search waits for a free database connection before failing with
# "retrieval_error", like EMBEDDING_TIMEOUT_S for OpenAI.
POOL_TIMEOUT_S = 10.0

# The tickers the assistant covers: a copy of scripts/tech_companies.csv, which
# the API image (built from api/) does not contain. A test keeps them equal.
COMPANIES_CSV = Path(__file__).resolve().parent / "rag" / "tech_companies.csv"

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

    "mock" returns the mock pipeline. "real" returns the pipeline over
    `rag.chunks` and OpenAI. It connects to neither here: a wrong DATABASE_URL
    or API key shows up on the first question, as a `RagError`.
    """
    if settings.pipeline_mode == "mock":
        return MockPipeline()
    client = openai.AsyncOpenAI(api_key=settings.openai_api_key)
    # The years each company has a report for, from the catalog the indexing job writes.
    # With no catalog the mapping is empty and no year is ruled out.
    reports = {c.ticker: c.years for c in load_companies(settings.companies_path)}
    return AnswerPipeline(
        _LazyRetriever(settings),
        OpenAIChatModel(client, settings.openai_chat_model, settings.max_output_tokens),
        Coverage.from_csv(COMPANIES_CSV, reports=reports),
        sim_threshold=settings.sim_threshold,
        max_history_turns=settings.history_turns,
        directory=CompanyDirectory.from_csv(COMPANIES_CSV),
    )


class _LazyRetriever:
    """Builds the retriever on the first search.

    `build_pipeline` is synchronous (contract B), and opening the connection
    pool has to happen inside the event loop.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._retriever: HybridRetriever | None = None
        self._lock = asyncio.Lock()

    async def retrieve(
        self, question: str, filters: RetrievalFilters, keywords: str | None = None
    ) -> list[RetrievedChunk]:
        async with self._lock:  # two first questions must not open two pools
            if self._retriever is None:
                self._retriever = await build_retriever(self._settings)
        return await self._retriever.retrieve(question, filters, keywords)

    async def aclose(self) -> None:
        if self._retriever is not None:
            await self._retriever.aclose()


async def build_retriever(settings: Settings) -> HybridRetriever:
    """Build the hybrid retriever from the settings. Called once at startup.

    It opens a pool of connections to DATABASE_URL and an OpenAI client for
    the question's embedding. The pool connects in the background: a wrong
    DATABASE_URL shows up on the first search, as "retrieval_error". Call
    `aclose()` on the retriever at shutdown to close the connections.

    The real pipeline calls it on its first question.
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
        dense_weight=settings.rrf_dense_weight,
    )
