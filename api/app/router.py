"""
HTTP routes for the API.

Defines the contract the UI depends on. Agreeing on this contract early lets
the UI and the RAG pipeline be developed in parallel (see README "Role split").

Owner: API role.
"""

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()


# ---- Request/response schemas (Pydantic validates the JSON automatically) ----
class ChatRequest(BaseModel):
    question: str
    session_id: str | None = None


class Source(BaseModel):
    company: str | None = None
    ticker: str | None = None
    year: int | None = None
    page: int | None = None
    source_file: str | None = None


class ChatResponse(BaseModel):
    answer: str
    sources: list[Source] = []


@router.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    """Main endpoint: a question in, an answer + sources out.

    NOTE: Placeholder. Call app.pipeline.answer_question() here (Milestone 6).
    """
    raise NotImplementedError("/chat not wired to the RAG pipeline yet (Milestone 6).")
