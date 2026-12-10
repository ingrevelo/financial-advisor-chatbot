"""Lockout after repeated failed logins. In memory: one lock table per process."""

import math
import threading
import time
from collections.abc import Callable

MAX_TRACKED_KEYS = 10_000  # bounds memory, since anyone can send any username


class LoginLimiter:
    def __init__(self, max_failures: int, lockout_seconds: float, clock: Callable[[], float] = time.monotonic):
        self._max_failures = max_failures
        self._lockout_seconds = lockout_seconds
        self._clock = clock
        self._failures: dict[str, int] = {}
        self._locked_until: dict[str, float] = {}
        self._mutex = threading.Lock()

    def retry_after(self, key: str) -> int:
        """Seconds until the key may try again, 0 when it is not locked."""
        with self._mutex:
            until = self._locked_until.get(key)
            if until is None:
                return 0
            remaining = until - self._clock()
            if remaining <= 0:
                self._forget(key)
                return 0
            return math.ceil(remaining)

    def record_failure(self, key: str) -> None:
        with self._mutex:
            if len(self._failures) >= MAX_TRACKED_KEYS and key not in self._failures:
                self._prune()
            count = self._failures.get(key, 0) + 1
            self._failures[key] = count
            if count >= self._max_failures:
                self._locked_until[key] = self._clock() + self._lockout_seconds

    def reset(self, key: str) -> None:
        with self._mutex:
            self._forget(key)

    def _forget(self, key: str) -> None:
        self._failures.pop(key, None)
        self._locked_until.pop(key, None)

    def _prune(self) -> None:
        now = self._clock()
        for key in [k for k, until in self._locked_until.items() if until <= now]:
            self._forget(key)
        if len(self._failures) >= MAX_TRACKED_KEYS:  # still full of unlocked counters: drop the oldest half
            for key in list(self._failures)[: MAX_TRACKED_KEYS // 2]:
                self._forget(key)
