"""
API entry point.

Creates the FastAPI application and wires in the routes defined in
`app/router.py`. Run locally with:

    uvicorn main:app --reload --port 8000

Owner: API role (see README "Role split").
"""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse

from app.router import router
from app.schemas import STREAM_EVENTS, ErrorEvent, ErrorResponse
from app.settings import get_settings

# Validate the configuration on import: a missing or invalid variable stops
# the API here, with an error that names it.
get_settings()

# The FastAPI() object is the application; it holds all routes/config.
app = FastAPI(
    title="Financial Advisor Chatbot API",
    description=(
        "RAG API that answers questions about NASDAQ companies. "
        "POST /chat streams the answer as Server-Sent Events; see docs/api.md."
    ),
    version="0.1.0",
)

# Register all endpoints declared in app/router.py.
app.include_router(router)


def _validation_message(error: RequestValidationError) -> str:
    """One readable line per problem, e.g. "question: Field required"."""
    parts = []
    for item in error.errors():
        location = ".".join(str(p) for p in item["loc"] if p != "body") or "body"
        parts.append(f"{location}: {item['msg']}")
    return "; ".join(parts)


@app.exception_handler(RequestValidationError)
async def invalid_request(_: Request, error: RequestValidationError) -> JSONResponse:
    """A request that breaks contract A answers 422 with code invalid_request."""
    body = ErrorResponse(
        error=ErrorEvent(code="invalid_request", message=_validation_message(error))
    )
    return JSONResponse(status_code=422, content=body.model_dump())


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
