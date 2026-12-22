"""
Centralized configuration.

Every tunable comes from environment variables (or the repo-root `.env`),
validated by pydantic-settings. A missing required variable or a value of
the wrong type stops the API at startup with a message naming the variable.

Owner: API role (shared with Ingestion role for the shared keys).
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, NonNegativeInt, PositiveFloat, PositiveInt, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Repo root (.env lives there). Inside Docker the file is absent and the
# variables come from docker-compose's `env_file` instead.
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    # The shared .env also holds UI and ingestion variables: ignore them.
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    # ---- Required ----
    database_url: str

    # ---- API behaviour ----
    pipeline_mode: Literal["mock", "real"] = "mock"
    max_question_chars: PositiveInt = 4000
    max_output_tokens: PositiveInt = 1000
    request_timeout_s: PositiveInt = 60
    history_turns: NonNegativeInt = 5  # 0 = no history

    # ---- Companies ----
    # Written by the indexing job; GET /companies serves it.
    companies_path: Path = Path("data/companies.json")

    # ---- Reports ----
    # The folder with the annual report PDFs; GET /documents/{file_name} serves them.
    # The ingestion job downloads them to data/tech.
    documents_dir: Path = Path("data/tech")

    # ---- Sessions ----
    # true: /chat and /sessions/{id}/cancel need the bearer token of the auth service.
    auth_required: bool = False
    auth_jwt_secret: str = ""  # the auth service's AUTH_JWT_SECRET

    # ---- OpenAI ----
    openai_api_key: str = ""
    openai_embedding_model: str = "text-embedding-3-small"
    openai_embedding_dimensions: PositiveInt = 1536
    openai_chat_model: str = "gpt-6-luna"

    # ---- AWS S3 ----
    aws_s3_bucket: str = "anyoneai-datasets"
    aws_s3_prefix: str = "nasdaq_annual_reports/"

    # ---- Retrieval ----
    top_k: PositiveInt = 5
    # Reciprocal Rank Fusion constant for the hybrid (BM25 + dense) retriever.
    # Smaller k sharpens the weight of the top ranks. The Part-3 PoC eval over the
    # 61-question gold set found k=20 lifts recall@5 from 0.820 (k>=40) to 0.836
    # (0.869 combined with a routed statement boost), so 20 is the default the
    # hybrid retriever should read once it is built. See docs/poc-parte3/.
    rrf_k: PositiveInt = 20
    rrf_dense_weight: PositiveFloat = 2.0  # how much more the dense ranking counts than full text
    # Adds app.rag.table_boost.TABLE_BOOST to the financial statement tables a
    # question asks about. Off until it is measured with the real index.
    table_boost_enabled: bool = False
    # Below this cosine similarity the best passage is not evidence, and the
    # answer is not_found. -1 turns the gate off until the team calibrates it
    # with the evaluation set (docs/rag-refusals.md, D4).
    sim_threshold: float = Field(default=-1.0, ge=-1.0, le=1.0)

    @model_validator(mode="after")
    def _real_mode_needs_openai(self) -> "Settings":
        if self.pipeline_mode == "real" and not self.openai_api_key:
            raise ValueError("OPENAI_API_KEY is required when PIPELINE_MODE=real")
        return self

    @model_validator(mode="after")
    def _auth_needs_secret(self) -> "Settings":
        if self.auth_required and not self.auth_jwt_secret:
            raise ValueError("AUTH_JWT_SECRET is required when AUTH_REQUIRED=true")
        return self


@lru_cache
def get_settings() -> Settings:
    """The process-wide settings, loaded once on first use."""
    return Settings()
