"""Password hashing, tokens and the login lockout."""

import time
from types import SimpleNamespace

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


def test_the_limiter_counts_an_attempt_before_the_password_is_checked_and_locks_at_the_limit():
    limiter = LoginLimiter(max_attempts=3, lockout_seconds=60, clock=FakeClock())

    assert [limiter.begin_attempt("ana") for _ in range(3)] == [0, 0, 0]  # the third still gets checked
    assert limiter.begin_attempt("ana") == 60  # but it locked the key, so the fourth waits
    assert limiter.begin_attempt("luis") == 0


def test_parallel_guesses_cannot_get_past_the_limit():
    import threading

    limiter = LoginLimiter(max_attempts=5, lockout_seconds=60, clock=FakeClock())
    allowed = []

    def guess():
        allowed.append(limiter.begin_attempt("ana") == 0)

    threads = [threading.Thread(target=guess) for _ in range(40)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sum(allowed) == 5


def test_the_lock_expires_and_a_success_clears_the_count():
    clock = FakeClock()
    limiter = LoginLimiter(max_attempts=2, lockout_seconds=60, clock=clock)
    limiter.begin_attempt("ana")
    limiter.begin_attempt("ana")
    assert limiter.begin_attempt("ana") == 60
    clock.now += 61

    assert limiter.begin_attempt("ana") == 0  # the lock ran out and counting starts over

    limiter.reset("ana")  # a correct password
    assert [limiter.begin_attempt("ana") for _ in range(2)] == [0, 0]


def test_a_flood_of_new_usernames_does_not_wipe_an_active_lock(monkeypatch):
    from auth_app import limiter as limiter_module

    monkeypatch.setattr(limiter_module, "MAX_TRACKED_KEYS", 50)
    limiter = LoginLimiter(max_attempts=1, lockout_seconds=900, clock=FakeClock())
    limiter.begin_attempt("victim")
    assert limiter.begin_attempt("victim") == 900

    for number in range(500):
        limiter.begin_attempt(f"junk-{number}")

    assert limiter.begin_attempt("victim") == 900
    assert len(limiter._attempts) <= 50  # memory stays bounded


def test_at_most_a_few_passwords_are_hashed_at_the_same_time(monkeypatch):
    import threading
    import time

    from auth_app import security

    running, peak, mutex = 0, 0, threading.Lock()

    def slow_hash(password):
        nonlocal running, peak
        with mutex:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with mutex:
            running -= 1
        return "hash"

    monkeypatch.setattr(security, "_hasher", SimpleNamespace(hash=slow_hash))
    threads = [threading.Thread(target=security.hash_password, args=("secret-pass",)) for _ in range(3 * security.MAX_CONCURRENT_HASHES)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert peak <= security.MAX_CONCURRENT_HASHES
