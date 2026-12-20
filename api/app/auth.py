"""
Session check for the API: the bearer token the auth service issues at login.

With AUTH_REQUIRED on, `current_user` returns the token's user id (`sub`), or
raises `Unauthorized`, which answers 401. With it off it returns None, so the
mock stack and the demo work without an auth service.

Owner: API role.
"""

import jwt
from fastapi import Request

from app.settings import get_settings

# Must match auth/auth_app/security.py, which signs the tokens.
ALGORITHM = "HS256"


class Unauthorized(Exception):
    """The request has no valid session. The message is what the client sees."""


def current_user(request: Request) -> str | None:
    settings = get_settings()
    if not settings.auth_required:
        return None
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise Unauthorized("Log in to ask questions.")
    try:
        claims = jwt.decode(
            token.strip(),
            settings.auth_jwt_secret,
            algorithms=[ALGORITHM],
            options={"require": ["exp", "sub"]},
        )
    except jwt.ExpiredSignatureError:
        raise Unauthorized("Your session expired. Log in again.") from None
    except jwt.PyJWTError:
        raise Unauthorized("Log in to ask questions.") from None
    return claims["sub"]
