"""Entry point: `uvicorn main:app`. Settings come from AUTH_* environment variables."""

from auth_app.api import create_app

app = create_app()
