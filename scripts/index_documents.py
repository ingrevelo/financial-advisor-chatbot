"""
Milestone 4 — embed chunks and upsert them into the vector store.

Generates embeddings (text-embedding-3-small) for every chunk and writes them
to the vector DB (Pinecone or ElasticSearch). Must batch requests and handle
OpenAI rate limits (RPM/TPM) with retries/backoff.

Owner: Ingestion role.
"""

# TODO (Milestone 4): implement batched embedding + upsert.
