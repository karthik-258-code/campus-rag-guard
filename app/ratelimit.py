"""Rate limits for the public deployment.

RateLimiter: at most `limit` requests per key in any `window_seconds`
(sliding window). Keys are a session id or a client address.
DailyBudget: a cap on AI calls per day across all users, so nobody can use up
the free-tier quota of our API keys (an availability attack).

Both live in memory: a restart resets them, which is fine for one small server.
"""

import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Callable


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float, clock: Callable[[], float] = time.monotonic):
        self.limit, self.window, self.clock = limit, window_seconds, clock
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self.clock()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            if len(self._hits) > 10_000:  # forget idle keys so memory can't grow without limit
                self._hits = {k: v for k, v in self._hits.items() if v and v[-1] > now - self.window}
            return True


def _utc_day() -> str:
    return datetime.now(timezone.utc).date().isoformat()


class DailyBudget:
    def __init__(self, limit: int, today: Callable[[], str] = _utc_day):
        self.limit, self.today = limit, today
        self._day, self._used = None, 0
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            day = self.today()
            if day != self._day:
                self._day, self._used = day, 0
            if self._used >= self.limit:
                return False
            self._used += 1
            return True
