import time
from collections import deque
from threading import Lock


class RateLimitError(RuntimeError):
    """The public demo used up its LLM calls for now."""


class RateLimiter:
    """At most max_calls in the last window_seconds, shared by all visitors.
    Kept in memory, so it resets when the server restarts."""

    def __init__(self, max_calls: int, window_seconds: float):
        self.max_calls = max_calls
        self.window_seconds = window_seconds
        self.calls = deque()
        self.lock = Lock()

    def check(self):
        with self.lock:
            now = time.monotonic()
            while self.calls and now - self.calls[0] >= self.window_seconds:
                self.calls.popleft()
            if len(self.calls) >= self.max_calls:
                raise RateLimitError("demo rate limit reached")
            self.calls.append(now)
