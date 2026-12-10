"""Settings of the auth service, read from AUTH_* environment variables."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_SECRET_CHARS = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AUTH_", env_file=".env", extra="ignore")

    # No default on purpose: the service refuses to start without a real secret.
    jwt_secret: str = Field(min_length=MIN_SECRET_CHARS)
    database_url: str = "sqlite:///auth.db"
    token_minutes: int = Field(default=60, ge=1)
    allow_registration: bool = True
    max_failed_logins: int = Field(default=5, ge=1)
    lockout_minutes: int = Field(default=15, ge=1)
    # Optional demo account, created at startup when both are set.
    seed_username: str | None = None
    seed_password: str | None = None
