"""
Centralized configuration.

Reads all tunables from environment variables (loaded from `.env`) so that
no secret or hard-coded value ever lives in the source code.

Owner: API role (shared with Ingestion role for the shared keys).
"""

import os

from dotenv import load_dotenv

# Load variables from a local .env file into the process environment.
load_dotenv()

# ---- OpenAI ----
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_EMBEDDING_MODEL = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
OPENAI_EMBEDDING_DIMENSIONS = int(os.getenv("OPENAI_EMBEDDING_DIMENSIONS", "1536"))
OPENAI_CHAT_MODEL = os.getenv("OPENAI_CHAT_MODEL", "gpt-4o-mini")

# ---- Pinecone ----
PINECONE_API_KEY = os.getenv("PINECONE_API_KEY", "")
PINECONE_ENVIRONMENT = os.getenv("PINECONE_ENVIRONMENT", "")
PINECONE_INDEX = os.getenv("PINECONE_INDEX", "financial-advisor")

# ---- AWS S3 ----
AWS_S3_BUCKET = os.getenv("AWS_S3_BUCKET", "anyoneai-datasets")
AWS_S3_PREFIX = os.getenv("AWS_S3_PREFIX", "nasdaq_annual_reports/")

# ---- Retrieval ----
TOP_K = int(os.getenv("TOP_K", "5"))
