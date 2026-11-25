"""
RAG pipeline — the core of the inference phase.

Responsibilities (to be implemented in Milestone 5):
  1. Embed the user's question with the same model used at ingestion time.
  2. Retrieve the top-K most similar chunks from the vector store (retriever).
  3. Build a grounded prompt (system instructions + question + chunks).
  4. Call the generator (GPT) and return the answer together with its sources.

Owner: RAG pipeline role (see README "Role split").
"""

from dataclasses import dataclass, field


@dataclass
class Answer:
    """Structured result returned to the API layer."""

    answer: str
    sources: list[dict] = field(default_factory=list)  # [{company, year, page, ...}]


def answer_question(question: str, session_id: str | None = None) -> Answer:
    """Run the RAG pipeline for a single question.

    NOTE: Placeholder. Wire up retriever + generator here (Milestone 5).
    """
    raise NotImplementedError("RAG pipeline not implemented yet (Milestone 5).")
