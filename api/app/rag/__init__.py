"""
The RAG pipeline package. It exposes contract B (see `app.rag.contract`).

Everything under `app.rag` is framework-free: its modules import only the
standard library and other `app.rag` modules, so offline evaluation scripts can
import them without the API's dependencies. The API imports the pipeline
through `app.pipeline`, which re-exports these names.

Owner: RAG pipeline role.
"""

from app.rag.contract import (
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
]
