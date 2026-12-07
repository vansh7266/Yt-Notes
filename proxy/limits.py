from collections import defaultdict
from datetime import date

from fastapi import HTTPException


class DailyLimiter:
    """In-memory daily limits. They reset on restart, which is fine for a small group."""

    def __init__(self, per_user: int, overall: int) -> None:
        self.per_user = per_user
        self.overall = overall
        self._day = date.today()
        self._counts: dict[str, int] = defaultdict(int)
        self._total = 0

    def _reset_if_new_day(self) -> None:
        today = date.today()
        if today != self._day:
            self._day = today
            self._counts.clear()
            self._total = 0

    def consume(self, user: str) -> None:
        """Count one video, or raise HTTP 429/503 if a limit has been reached."""
        self._reset_if_new_day()
        if self._total >= self.overall:
            raise HTTPException(503, "The service reached its daily limit. Try again tomorrow.")
        if self._counts[user] >= self.per_user:
            raise HTTPException(429, f"You reached your daily limit of {self.per_user} videos.")
        self._counts[user] += 1
        self._total += 1