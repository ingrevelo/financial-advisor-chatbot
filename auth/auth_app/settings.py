"""Settings of the auth service, read from AUTH_* environment variables."""

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from auth_app.rules import MAX_PASSWORD_CHARS, MIN_PASSWORD_CHARS, USERNAME_PATTERN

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

    @field_validator("jwt_secret")
    @classmethod
    def _reject_placeholders(cls, value: str) -> str:
        # .env.example ships values like "<random_string_...>" that are long enough to pass the length check.
        if value.startswith("<") or "changeme" in value.lower():
            raise ValueError("jwt_secret looks like a placeholder: generate a random one")
        return value

    @model_validator(mode="after")
    def _check_seed_account(self) -> "Settings":
        if (self.seed_username is None) != (self.seed_password is None):
            raise ValueError("set both seed_username and seed_password, or neither")
        if self.seed_username is not None:
            if not USERNAME_PATTERN.match(self.seed_username.strip().lower()):
                raise ValueError("seed_username must be 3 to 32 letters, digits, dots, dashes or underscores")
            if not MIN_PASSWORD_CHARS <= len(self.seed_password) <= MAX_PASSWORD_CHARS:
                raise ValueError(f"seed_password must have {MIN_PASSWORD_CHARS} to {MAX_PASSWORD_CHARS} characters")
        return self
