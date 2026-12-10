"""HTTP routes of the auth service.

POST /register  create an account
POST /login     exchange username + password for a signed token
GET  /me        who the bearer token belongs to
GET  /health    liveness

Errors use the same body as the chat API: {"error": {"code", "message"}}.
"""

import logging
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from auth_app.limiter import LoginLimiter
from auth_app.security import DUMMY_HASH, create_token, decode_token, hash_password, verify_password
from auth_app.settings import Settings
from auth_app.store import User, UsernameTaken, UserStore

logger = logging.getLogger("auth")

USERNAME_PATTERN = re.compile(r"^[a-z0-9_.-]{3,32}$")
MIN_PASSWORD_CHARS = 8
MAX_PASSWORD_CHARS = 128  # argon2 cost grows with length, so cap what an anonymous caller can send


class AuthError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict[str, str] | None = None):
        self.status, self.code, self.message, self.headers = status, code, message, headers or {}


def _normalize(value):
    return value.strip().lower() if isinstance(value, str) else value


class RegisterRequest(BaseModel):
    username: str
    password: str = Field(min_length=MIN_PASSWORD_CHARS, max_length=MAX_PASSWORD_CHARS)
    display_name: str | None = Field(default=None, max_length=64)

    _normalize_username = field_validator("username", mode="before")(_normalize)

    @field_validator("username")
    @classmethod
    def _check_username(cls, value: str) -> str:
        if not USERNAME_PATTERN.match(value):
            raise ValueError("use 3 to 32 letters, digits, dots, dashes or underscores")
        return value


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_CHARS)

    _normalize_username = field_validator("username", mode="before")(_normalize)


class UserOut(BaseModel):
    id: str
    username: str
    display_name: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


def _public(user: User) -> UserOut:
    return UserOut(id=user.id, username=user.username, display_name=user.display_name)


def _error_response(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=headers)


def _seed_user(store: UserStore, settings: Settings) -> None:
    if not (settings.seed_username and settings.seed_password):
        return
    username = settings.seed_username.strip().lower()
    if store.get_by_username(username):
        return
    store.create_user(username, username, hash_password(settings.seed_password))
    logger.info("Created the seed user %s", username)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    store = UserStore(settings.database_url)
    limiter = LoginLimiter(settings.max_failed_logins, settings.lockout_minutes * 60)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        store.create_tables()
        _seed_user(store, settings)
        yield
        store.close()

    app = FastAPI(title="FACT auth service", lifespan=lifespan)

    @app.exception_handler(AuthError)
    async def on_auth_error(_: Request, error: AuthError):
        return _error_response(error.status, error.code, error.message, error.headers)

    @app.exception_handler(RequestValidationError)
    async def on_invalid_request(_: Request, error: RequestValidationError):
        first = error.errors()[0]
        # Only the field and the rule, never the submitted value: it may be a password.
        return _error_response(422, "invalid_request", f"{first['loc'][-1]}: {first['msg']}")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/register", status_code=201, response_model=UserOut)
    def register(body: RegisterRequest):
        if not settings.allow_registration:
            raise AuthError(403, "registration_disabled", "New accounts are not open on this server.")
        try:
            user = store.create_user(body.username, body.display_name or body.username, hash_password(body.password))
        except UsernameTaken:
            raise AuthError(409, "username_taken", "That username is already taken.") from None
        return _public(user)

    @app.post("/login", response_model=TokenOut)
    def login(body: LoginRequest):
        wait = limiter.retry_after(body.username)
        if wait:
            raise AuthError(
                429, "too_many_attempts", "Too many failed attempts. Try again later.", {"Retry-After": str(wait)}
            )
        user = store.get_by_username(body.username)
        password_ok = verify_password(user.password_hash if user else DUMMY_HASH, body.password)
        if not (user and password_ok):
            limiter.record_failure(body.username)
            raise AuthError(401, "invalid_credentials", "Wrong username or password.")
        limiter.reset(body.username)
        token = create_token(user.id, user.username, settings.jwt_secret, settings.token_minutes)
        return TokenOut(access_token=token, user=_public(user))

    @app.get("/me", response_model=UserOut)
    def me(authorization: str | None = Header(default=None)):
        scheme, _, token = (authorization or "").partition(" ")
        claims = decode_token(token.strip(), settings.jwt_secret) if scheme.lower() == "bearer" else None
        user = store.get_by_id(claims["sub"]) if claims else None
        if not user:
            raise AuthError(401, "unauthorized", "Log in again.", {"WWW-Authenticate": "Bearer"})
        return _public(user)

    return app
