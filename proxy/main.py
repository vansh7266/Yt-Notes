import hashlib
import os
import re
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

import admin
import db
import limits
import notes
from cache import NotesCache
from models import UsageLog, User, utc_now
from notes import UsageStats
from sarvam import SarvamError

MAX_WORDS = 45_000  # roughly a 5 hour video
MAX_CHARACTERS = 500_000
MAX_PENDING_USERS = 200
PLAIN_TEXT = "text/plain; charset=utf-8"
STREAM_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")

cache = NotesCache()
register_limiter = limits.SlidingWindowLimiter(max_attempts=5, window_seconds=3600)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    for key in ("SARVAM_API_KEY", "DATABASE_URL", "ADMIN_PASSWORD", "SESSION_SECRET"):
        if not os.environ.get(key):
            raise RuntimeError(f"{key} is not set.")
    await db.init_db()
    try:
        yield
    finally:
        await db.close_db()


# No public API docs: the schema is not something strangers need to see.
app = FastAPI(
    title="Yt-Notes proxy",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)
app.include_router(admin.router)


class RegisterRequest(BaseModel):
    name: str
    email: str

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not 2 <= len(cleaned) <= 60:
            raise ValueError("Name must be between 2 and 60 characters.")
        return cleaned

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if len(cleaned) > 254 or not _EMAIL_RE.match(cleaned):
            raise ValueError("Enter a valid email address.")
        return cleaned


class NotesRequest(BaseModel):
    video_id: str = Field(pattern=r"^[A-Za-z0-9_-]{11}$")
    title: str = Field(default="", max_length=300)
    transcript: str = Field(min_length=50, max_length=MAX_CHARACTERS)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/register")
async def register(body: RegisterRequest, request: Request) -> dict[str, str]:
    client_ip = limits.get_client_ip(request)
    if register_limiter.is_limited(client_ip):
        raise HTTPException(429, "Too many registration attempts. Please try again later.")
    register_limiter.record(client_ip)

    session_maker = db.get_session_maker()
    async with session_maker() as session:
        existing = await session.scalar(select(User.id).where(User.email == body.email))
        if existing is not None:
            raise HTTPException(409, "Already registered. Ask the owner to reset your token.")

        settings = await db.load_settings(session)
        if not settings.auto_approve:
            pending_count = await session.scalar(
                select(func.count(User.id)).where(User.status == "pending")
            )
            if int(pending_count or 0) >= MAX_PENDING_USERS:
                raise HTTPException(
                    503, "Registration queue is full. Please try again later."
                )

        raw_token = secrets.token_urlsafe(32)
        status = "active" if settings.auto_approve else "pending"
        initial_limit = settings.new_user_daily_limit if settings.auto_approve else None

        user = User(
            name=body.name,
            email=body.email,
            token_hash=db.hash_token(raw_token),
            status=status,
            daily_limit=initial_limit,
        )
        session.add(user)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise HTTPException(
                409, "Already registered. Ask the owner to reset your token."
            ) from None

    return {"token": raw_token, "status": status}


@app.get("/me")
async def me(x_invite_token: str = Header(default="")) -> dict[str, str | int]:
    session_maker = db.get_session_maker()
    async with session_maker() as session:
        user = await db.find_user_by_token(session, x_invite_token)
        if user is None:
            raise HTTPException(401, "Invalid invite token.")
        settings = await db.load_settings(session)
        user_used, _ = await limits.get_usage_counts_today(session, user.id)
        return {
            "name": user.name,
            "status": user.status,
            "used_today": user_used,
            "daily_limit": db.effective_user_limit(user, settings),
        }


def _check_user_status(status: str) -> None:
    if status == "active":
        return
    if status == "pending":
        raise HTTPException(403, "Waiting for the owner's approval.")
    if status == "paused":
        raise HTTPException(403, "Your access is paused. Contact the owner.")
    if status == "blocked":
        raise HTTPException(403, "Your access has been blocked.")
    raise HTTPException(403, "Access denied.")


async def _record_usage(
    *,
    user_id: int,
    video_id: str,
    video_title: str,
    word_count: int,
    input_tokens: int,
    output_tokens: int,
    total_tokens: int,
    duration_ms: int,
    status: str,
    error_message: str | None,
    cached: bool,
) -> None:
    session_maker = db.get_session_maker()
    async with session_maker() as session:
        session.add(
            UsageLog(
                user_id=user_id,
                video_id=video_id if _VIDEO_ID_RE.match(video_id) else None,
                video_title=video_title[:300],
                word_count=word_count,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=total_tokens,
                duration_ms=duration_ms,
                status=status,
                error_message=error_message[:300] if error_message else None,
                cached=cached,
            )
        )
        user = await session.get(User, user_id)
        if user is not None:
            user.last_used_at = utc_now()
        await session.commit()


@app.post("/notes")
async def create_notes(
    body: NotesRequest, x_invite_token: str = Header(default="")
) -> StreamingResponse:
    started_at = time.monotonic()
    word_count = len(body.transcript.split())

    session_maker = db.get_session_maker()
    async with session_maker() as session:
        user = await db.find_user_by_token(session, x_invite_token)
        if user is None:
            raise HTTPException(401, "Invalid invite token.")
        _check_user_status(user.status)
        if word_count > MAX_WORDS:
            raise HTTPException(413, "This video is too long.")

        user_id = user.id
        cache_key = hashlib.sha256(body.transcript.encode("utf-8")).hexdigest()
        cached = cache.get(cache_key)
        if cached is not None:
            duration_ms = max(0, int((time.monotonic() - started_at) * 1000))
            await _record_usage(
                user_id=user_id,
                video_id=body.video_id,
                video_title=body.title,
                word_count=word_count,
                input_tokens=0,
                output_tokens=0,
                total_tokens=0,
                duration_ms=duration_ms,
                status="success",
                error_message=None,
                cached=True,
            )
            return StreamingResponse(iter([cached]), media_type=PLAIN_TEXT)

        settings = await db.load_settings(session)
        await limits.check_daily_limits(session, user, settings)

    return StreamingResponse(
        _generate(
            user_id=user_id,
            video_id=body.video_id,
            cache_key=cache_key,
            title=body.title,
            transcript=body.transcript,
            word_count=word_count,
            started_at=started_at,
        ),
        media_type=PLAIN_TEXT,
        headers=STREAM_HEADERS,
    )


async def _generate(
    *,
    user_id: int,
    video_id: str,
    cache_key: str,
    title: str,
    transcript: str,
    word_count: int,
    started_at: float,
) -> AsyncIterator[str]:
    parts: list[str] = []
    stats = UsageStats()
    error_message: str | None = None
    status = "success"

    try:
        async for part in notes.stream_notes(title, transcript, stats=stats):
            parts.append(part)
            yield part
    except SarvamError as error:
        status = "failed"
        error_message = str(error)
        yield f"\n\n> ⚠️ Stopped early: {error}\n"
    except BaseException:
        status = "failed"
        error_message = "Stream interrupted."
        raise
    finally:
        duration_ms = max(0, int((time.monotonic() - started_at) * 1000))
        await _record_usage(
            user_id=user_id,
            video_id=video_id,
            video_title=title,
            word_count=word_count,
            input_tokens=stats.input_tokens,
            output_tokens=stats.output_tokens,
            total_tokens=stats.total_tokens,
            duration_ms=duration_ms,
            status=status,
            error_message=error_message,
            cached=False,
        )

    if status == "success":
        cache.put(cache_key, "".join(parts))
