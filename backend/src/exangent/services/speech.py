"""Small in-process budget for local Azure Speech token issuance."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from threading import Lock
from time import monotonic


class SpeechTokenLimiter:
    WINDOW_SECONDS = 300
    PER_SESSION_LIMIT = 12
    GLOBAL_LIMIT = 60

    def __init__(self, *, clock: Callable[[], float] = monotonic):
        self.clock = clock
        self._lock = Lock()
        self._global: deque[float] = deque()
        self._sessions: dict[str, deque[float]] = {}

    def allow(self, session_id: str) -> bool:
        now = self.clock()
        cutoff = now - self.WINDOW_SECONDS
        with self._lock:
            while self._global and self._global[0] <= cutoff:
                self._global.popleft()
            for key, entries in list(self._sessions.items()):
                while entries and entries[0] <= cutoff:
                    entries.popleft()
                if not entries:
                    del self._sessions[key]
            entries = self._sessions.setdefault(session_id, deque())
            if len(entries) >= self.PER_SESSION_LIMIT or len(self._global) >= self.GLOBAL_LIMIT:
                return False
            entries.append(now)
            self._global.append(now)
            return True
