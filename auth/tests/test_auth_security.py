"""Password hashing, tokens and the login lockout."""

import time

import jwt
import pytest

from auth_app.limiter import LoginLimiter
from auth_app.security import DUMMY_HASH, create_token, decode_token, hash_password, verify_password

SECRET = "test-secret-" + "x" * 32


def test_a_password_is_hashed_with_a_random_salt():
    first, second = hash_password("correct horse"), hash_password("correct horse")

    assert first != second
    assert "correct horse" not in first


def test_verify_password_accepts_only_the_right_password():
    stored = hash_password("correct horse")

    assert verify_password(stored, "correct horse") is True
    assert verify_password(stored, "wrong horse") is False
    assert verify_password(stored, "") is False


def test_verify_password_says_no_to_a_malformed_hash():
    assert verify_password("not-a-hash", "anything") is False


def test_the_dummy_hash_never_matches():
    assert verify_password(DUMMY_HASH, "anything") is False


def test_a_token_carries_the_user_and_can_be_read_back():
    token = create_token("user-1", "ana", SECRET, minutes=5)

    claims = decode_token(token, SECRET)

    assert claims["sub"] == "user-1" and claims["username"] == "ana"


@pytest.mark.parametrize("secret", ["another-secret-" + "y" * 32])
def test_a_token_signed_with_another_secret_is_rejected(secret):
    assert decode_token(create_token("user-1", "ana", secret, minutes=5), SECRET) is None


def test_an_expired_token_is_rejected():
    assert decode_token(create_token("user-1", "ana", SECRET, minutes=-1), SECRET) is None


def test_a_tampered_or_unsigned_token_is_rejected():
    token = create_token("user-1", "ana", SECRET, minutes=5)
    unsigned = jwt.encode({"sub": "user-1", "exp": int(time.time()) + 300}, key=None, algorithm="none")

    assert decode_token(token[:-2] + "xx", SECRET) is None
    assert decode_token(unsigned, SECRET) is None
    assert decode_token("garbage", SECRET) is None


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_the_limiter_locks_a_key_after_too_many_failures():
    limiter = LoginLimiter(max_failures=3, lockout_seconds=60, clock=FakeClock())

    for _ in range(2):
        limiter.record_failure("ana")
    assert limiter.retry_after("ana") == 0

    limiter.record_failure("ana")
    assert limiter.retry_after("ana") == 60
    assert limiter.retry_after("luis") == 0


def test_the_lock_expires_and_a_success_clears_the_count():
    clock = FakeClock()
    limiter = LoginLimiter(max_failures=2, lockout_seconds=60, clock=clock)
    limiter.record_failure("ana")
    limiter.record_failure("ana")
    clock.now += 61

    assert limiter.retry_after("ana") == 0

    limiter.record_failure("ana")
    limiter.reset("ana")
    limiter.record_failure("ana")
    assert limiter.retry_after("ana") == 0
