"""Lockout after repeated login attempts. In memory: one lock table per process."""

import math
import threading
import time
from collections.abc import Callable

MAX_TRACKED_KEYS = 10_000  # bounds memory, since anyone can send any username


class LoginLimiter:
    """Counts an attempt before the password is checked, so parallel guesses cannot slip past the limit.

    The attempt that reaches the limit is still checked, and locks the key if it
    fails. A correct password calls reset(), which clears the count and the lock.
    """

    def __init__(self, max_attempts: int, lockout_seconds: float, clock: Callable[[], float] = time.monotonic):
        self._max_attempts = max_attempts
        self._lockout_seconds = lockout_seconds
        self._clock = clock
        self._attempts: dict[str, int] = {}
        self._locked_until: dict[str, float] = {}
        self._mutex = threading.Lock()

    def begin_attempt(self, key: str) -> int:
        """0 when this attempt may go ahead, otherwise the seconds to wait (the attempt is not counted)."""
        with self._mutex:
            until = self._locked_until.get(key)
            if until is not None:
                remaining = until - self._clock()
                if remaining > 0:
                    return math.ceil(remaining)
                self._forget(key)
            if key not in self._attempts and len(self._attempts) >= MAX_TRACKED_KEYS:
                self._prune()
                if len(self._attempts) >= MAX_TRACKED_KEYS:
                    return 0  # full of live locks: new keys go untracked rather than evict one
            count = self._attempts.get(key, 0) + 1
            self._attempts[key] = count
            if count >= self._max_attempts:
                self._locked_until[key] = self._clock() + self._lockout_seconds
            return 0

    def reset(self, key: str) -> None:
        with self._mutex:
            self._forget(key)

    def _forget(self, key: str) -> None:
        self._attempts.pop(key, None)
        self._locked_until.pop(key, None)

    def _prune(self) -> None:
        """Make room without lifting a lock that is still running."""
        now = self._clock()
        for key in [k for k, until in self._locked_until.items() if until <= now]:
            self._forget(key)
        unlocked = [key for key in self._attempts if key not in self._locked_until]
        for key in unlocked[: max(len(unlocked) // 2, 1)]:  # the oldest unlocked counters
            self._forget(key)
