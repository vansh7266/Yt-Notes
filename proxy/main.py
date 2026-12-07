import hashlib
import hmac
import os
from collections.abc import AsyncIterator

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

import notes
from cache import NotesCache
from limits import DailyLimiter
from sarvam import SarvamError

MAX_WORDS = 45_000  # roughly a 5 hour video
MAX_CHARACTERS = 500_000
PLAIN_TEXT = "text/plain; charset=utf-8"


def load_invite_tokens() -> dict[str, str]:
    """Parse INVITE_TOKENS="alice:tok1,bob:tok2" into {token: name}."""
    tokens: dict[str, str] = {}
    for entry in os.environ.get("INVITE_TOKENS", "").split(","):
        name, _, token = entry.partition(":")
        if name.strip() and token.strip():
            tokens[token.strip()] = name.strip()
    return tokens


if not os.environ.get("SARVAM_API_KEY"):
    raise RuntimeError("SARVAM_API_KEY is not set.")

INVITE_TOKENS = load_invite_tokens()
limiter = DailyLimiter(
    per_user=int(os.environ.get("DAILY_LIMIT_PER_USER", "10")),
    overall=int(os.environ.get("GLOBAL_DAILY_LIMIT", "100")),
)
cache = NotesCache()

# No public API docs: the schema is not something strangers need to see.
app = FastAPI(title="Yt-Notes proxy", docs_url=None, redoc_url=None, openapi_url=None)


class NotesRequest(BaseModel):
    title: str = Field(default="", max_length=300)
    transcript: str = Field(min_length=50, max_length=MAX_CHARACTERS)


def find_user(token: str) -> str | None:
    """Look up a token without early exits, so guesses can't be timed."""
    user = None
    for known_token, name in INVITE_TOKENS.items():
        if hmac.compare_digest(known_token.encode(), token.encode()):
            user = name
    return user


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/notes")
async def create_notes(
    body: NotesRequest, x_invite_token: str = Header(default="")
) -> StreamingResponse:
    user = find_user(x_invite_token)
    if user is None:
        raise HTTPException(401, "Invalid invite token.")
    if len(body.transcript.split()) > MAX_WORDS:
        raise HTTPException(413, "This video is too long.")

    # Keyed by the transcript itself, so nobody can store fake notes under a video ID.
    cache_key = hashlib.sha256(body.transcript.encode("utf-8")).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        return StreamingResponse(iter([cached]), media_type=PLAIN_TEXT)

    limiter.consume(user)
    return StreamingResponse(
        _generate(cache_key, body.title, body.transcript), media_type=PLAIN_TEXT
    )


async def _generate(cache_key: str, title: str, transcript: str) -> AsyncIterator[str]:
    parts: list[str] = []
    try:
        async for part in notes.stream_notes(title, transcript):
            parts.append(part)
            yield part
    except SarvamError as error:
        yield f"\n\n> ⚠️ Stopped early: {error}\n"
        return
    cache.put(cache_key, "".join(parts))