"""Password hashing (argon2id) and signed tokens (JWT, HS256)."""

import threading
import time
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()
ALGORITHM = "HS256"

# Verified against when the username does not exist, so an unknown user costs the
# same time as a wrong password and the two cannot be told apart by timing.
DUMMY_HASH = _hasher.hash("dummy-password-for-constant-time-checks")


# Each argon2 hash takes about 64 MiB. Without a cap, many logins at once (the
# lockout does not stop rotating usernames) could exhaust the container's memory.
MAX_CONCURRENT_HASHES = 4
_hash_slots = threading.BoundedSemaphore(MAX_CONCURRENT_HASHES)


def hash_password(password: str) -> str:
    with _hash_slots:
        return _hasher.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    with _hash_slots:
        try:
            return _hasher.verify(stored_hash, password)
        except (VerificationError, InvalidHashError):
            return False


def create_token(user_id: str, username: str, secret: str, minutes: int) -> str:
    now = int(time.time())
    claims = {"sub": user_id, "username": username, "iat": now, "exp": now + minutes * 60}
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def decode_token(token: str, secret: str) -> dict[str, Any] | None:
    """The token's claims, or None when it is malformed, tampered with, unsigned or expired."""
    try:
        return jwt.decode(token, secret, algorithms=[ALGORITHM], options={"require": ["exp", "sub"]})
    except jwt.PyJWTError:
        return None
