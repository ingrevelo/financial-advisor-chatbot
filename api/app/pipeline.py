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
from app.settings import Settings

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
]


def build_pipeline(settings: Settings) -> RagPipeline:
    """Build the real RAG pipeline from the API's settings. Called once at startup.

    Not available yet: the retriever and the generator are still to be written,
    so for now it always raises. Until then, use a mock
    that satisfies `RagPipeline`.

    Raises:
        RagError: with code "pipeline_unavailable".
    """
    raise RagError(
        "pipeline_unavailable",
        "The real RAG pipeline is not implemented yet: the retriever and the generator "
        "are still pending.",
    )
