"""Rate limits and the kill switch."""

import time
from collections import deque


class Safety:
    def __init__(
        self,
        user_cooldown: float,
        global_per_minute: int,
        unprompted_cooldown: float = 60,
    ):
        self._user_cooldown = user_cooldown
        self._global_per_minute = global_per_minute
        self._unprompted_cooldown = unprompted_cooldown
        self._last_response_to: dict[int, float] = {}
        self._last_unprompted_in: dict[int, float] = {}
        self._recent: deque[float] = deque()
        self.asleep = False

    def check(self, user_id: int) -> str | None:
        """Return None if a response is allowed, else a short reason."""
        now = time.monotonic()
        if self.asleep:
            return "asleep"
        last = self._last_response_to.get(user_id)
        if last is not None and now - last < self._user_cooldown:
            return "user cooldown"
        while self._recent and now - self._recent[0] > 60:
            self._recent.popleft()
        if len(self._recent) >= self._global_per_minute:
            return "global rate limit"
        return None

    def check_unprompted(self, channel_id: int) -> str | None:
        """Extra brake on uninvited jump-ins: at most one per channel per window."""
        now = time.monotonic()
        last = self._last_unprompted_in.get(channel_id)
        if last is not None and now - last < self._unprompted_cooldown:
            return "unprompted cooldown"
        return None

    def record_response(self, user_id: int) -> None:
        now = time.monotonic()
        self._last_response_to[user_id] = now
        self._recent.append(now)

    def record_unprompted(self, channel_id: int) -> None:
        self._last_unprompted_in[channel_id] = time.monotonic()
