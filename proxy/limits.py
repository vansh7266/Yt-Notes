import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from db import AppSettings, effective_user_limit
from models import UsageLog, User

IST = ZoneInfo("Asia/Kolkata")


class SlidingWindowLimiter:
    """In-memory per-IP sliding window rate limiter for auth and registration endpoints."""

    def __init__(self, max_attempts: int, window_seconds: int) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def is_limited(self, key: str) -> bool:
        now = time.monotonic()
        bucket = self._hits[key]
        self._prune(bucket, now)
        if not bucket:
            self._hits.pop(key, None)
            return False
        return len(bucket) >= self.max_attempts

    def record(self, key: str) -> None:
        now = time.monotonic()
        bucket = self._hits[key]
        self._prune(bucket, now)
        bucket.append(now)

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)

    def clear(self) -> None:
        self._hits.clear()


def get_client_ip(request: Request) -> str:
    """Extract client IP, respecting X-Forwarded-For when behind Render's proxy."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def today_ist_bounds_utc(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Return [start_of_today, start_of_tomorrow) in Asia/Kolkata converted to UTC."""
    current = (now or datetime.now(timezone.utc)).astimezone(IST)
    start_ist = datetime(current.year, current.month, current.day, tzinfo=IST)
    end_ist = start_ist + timedelta(days=1)
    return start_ist.astimezone(timezone.utc), end_ist.astimezone(timezone.utc)


async def get_usage_counts_today(db: AsyncSession, user_id: int) -> tuple[int, int]:
    """Return (user_used_today, global_used_today) for non-cached successful runs in IST."""
    start_utc, end_utc = today_ist_range_utc()
    base_filter = (
        UsageLog.created_at >= start_utc,
        UsageLog.created_at < end_utc,
        UsageLog.cached.is_(False),
        UsageLog.status == "success",
    )
    user_count = await db.scalar(
        select(func.count(UsageLog.id)).where(*base_filter, UsageLog.user_id == user_id)
    )
    global_count = await db.scalar(select(func.count(UsageLog.id)).where(*base_filter))
    return int(user_count or 0), int(global_count or 0)


def today_ist_range_utc(now: datetime | None = None) -> tuple[datetime, datetime]:
    return today_ist_bounds_utc(now)


async def check_daily_limits(db: AsyncSession, user: User, settings: AppSettings) -> None:
    """Enforce global and per-user daily limits, raising 503 or 429 on exhaustion."""
    user_used, global_used = await get_usage_counts_today(db, user.id)
    if global_used >= settings.global_daily_limit:
        raise HTTPException(503, "The service reached its daily limit. Try again tomorrow.")
    user_limit = effective_user_limit(user, settings)
    if user_used >= user_limit:
        raise HTTPException(429, f"You reached your daily limit of {user_limit} videos.")
