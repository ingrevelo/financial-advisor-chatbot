"""
API entry point.

Creates the FastAPI application and wires in the routes defined in
`app/router.py`. Run locally with:

    uvicorn main:app --reload --port 8000

Owner: API role (see README "Role split").
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from app import db
from app.errors import register_error_handlers
from app.pipeline import RagError, build_pipeline
from app.router import router
from app.schemas import STREAM_EVENTS, ErrorResponse
from app.settings import get_settings

# Validate the configuration on import: a missing or invalid variable stops
# the API here, with an error that names it.
get_settings()

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Build the pipeline and the database pool at startup, close them at shutdown.

    If the pipeline cannot be built, the API still starts and /chat answers
    503 pipeline_unavailable, instead of the whole API being down. A database
    that is not available is logged and leaves app.state.db as None.
    """
    try:
        app.state.pipeline = build_pipeline(get_settings())
        app.state.pipeline_error = ""
    except RagError as error:
        logger.error("RAG pipeline not available: %s", error)
        app.state.pipeline = None
        app.state.pipeline_error = error.message
    # ponytail: one attempt at startup; retry here if the database can come up
    # after the API (compose already waits for it to be healthy).
    try:
        app.state.db = await db.connect(get_settings().database_url)
    except Exception as error:
        # Only the error's type: its message can quote parts of the URL.
        logger.error(
            "Database not available (%s). Check DATABASE_URL and that the db "
            "service is up.",
            type(error).__name__,
        )
        app.state.db = None
    try:
        yield
    finally:
        if app.state.db is not None:
            await app.state.db.close()
        if app.state.pipeline is not None:
            await app.state.pipeline.aclose()


# The FastAPI() object is the application; it holds all routes/config.
app = FastAPI(
    lifespan=lifespan,
    title="Financial Advisor Chatbot API",
    description=(
        "RAG API that answers questions about NASDAQ companies. "
        "POST /chat streams the answer as Server-Sent Events; see docs/api.md."
    ),
    version="0.1.0",
)

# Register all endpoints declared in app/router.py.
app.include_router(router)

# Every error answers {"error": {"code", "message"}}; see app/errors.py.
register_error_handlers(app)


def custom_openapi() -> dict:
    """The generated spec, plus the models that /chat's responses refer to.

    FastAPI only publishes models it sees as a request body or response_model.
    The SSE events and the error body are not, so they are added to
    components/schemas here.
    """
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title, version=app.version, description=app.description, routes=app.routes
    )
    components = schema.setdefault("components", {}).setdefault("schemas", {})
    for model in (*STREAM_EVENTS.values(), ErrorResponse):
        model_schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
        components.update(model_schema.pop("$defs", {}))
        components[model.__name__] = model_schema
    # FastAPI's default validation error models are unused: 422 is ErrorResponse.
    for unused in ("HTTPValidationError", "ValidationError"):
        components.pop(unused, None)
    app.openapi_schema = schema
    return schema


app.openapi = custom_openapi


@app.get("/health")
def health() -> dict:
    """Liveness probe — returns 200 so Docker/monitoring knows the API is up."""
    return {"status": "ok"}
