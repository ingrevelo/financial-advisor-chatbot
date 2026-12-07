"""
API entry point.

Creates the FastAPI application and wires in the routes defined in
`app/router.py`. Run locally with:

    uvicorn main:app --reload --port 8000

Owner: API role (see README "Role split").
"""

from fastapi import FastAPI

from app.router import router
from app.settings import get_settings

# Validate the configuration on import: a missing or invalid variable stops
# the API here, with an error that names it.
get_settings()

# The FastAPI() object is the application; it holds all routes/config.
app = FastAPI(
    title="Financial Advisor Chatbot API",
    description="RAG API that answers questions about NASDAQ companies.",
    version="0.1.0",
)

# Register all endpoints declared in app/router.py.
app.include_router(router)


@app.get("/health")
def health() -> dict:
    """Liveness probe — returns 200 so Docker/monitoring knows the API is up."""
    return {"status": "ok"}
