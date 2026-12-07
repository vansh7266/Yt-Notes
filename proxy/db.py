import hashlib
import hmac
import os
import ssl
from collections.abc import AsyncIterator
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from models import Base, Setting, User

DEFAULT_SETTINGS: dict[str, str] = {
    "auto_approve": "false",
    "default_daily_limit": "10",
    "global_daily_limit": "100",
    "new_user_daily_limit": "3",
}


@dataclass(frozen=True)
class AppSettings:
    """Typed runtime settings loaded from the settings table."""

    auto_approve: bool
    default_daily_limit: int
    global_daily_limit: int
    new_user_daily_limit: int


_engine: AsyncEngine | None = None
_session_maker: async_sessionmaker[AsyncSession] | None = None


def _prepare_async_url(raw_url: str) -> tuple[str, dict]:
    """Normalize a Neon/Postgres or SQLite URL for SQLAlchemy async."""
    url = raw_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    if url.startswith("sqlite"):
        return url, {}

    parsed = urlparse(url)
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    sslmode = params.pop("sslmode", "").lower()
    # asyncpg rejects channel_binding/sslmode in URL query params; configure SSL via connect_args.
    params.pop("channel_binding", None)
    clean_url = urlunparse(parsed._replace(query=urlencode(params)))

    connect_args: dict = {}
    host = parsed.hostname or ""
    if sslmode in {"require", "verify-ca", "verify-full"} or host.endswith(".neon.tech"):
        try:
            import certifi

            connect_args["ssl"] = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            connect_args["ssl"] = ssl.create_default_context()
    return clean_url, connect_args


def configure_engine(database_url: str | None = None) -> async_sessionmaker[AsyncSession]:
    """Create (or replace) the module-level async engine and session maker."""
    global _engine, _session_maker
    raw_url = database_url or os.environ.get("DATABASE_URL", "")
    if not raw_url:
        raise RuntimeError("DATABASE_URL is not set.")

    clean_url, connect_args = _prepare_async_url(raw_url)
    is_sqlite = clean_url.startswith("sqlite")
    engine_kwargs: dict = {"connect_args": connect_args}
    if not is_sqlite:
        engine_kwargs["pool_pre_ping"] = True

    _engine = create_async_engine(clean_url, **engine_kwargs)
    _session_maker = async_sessionmaker(_engine, expire_on_commit=False)
    return _session_maker


def get_session_maker() -> async_sessionmaker[AsyncSession]:
    """Return the configured async session maker, initializing from env if needed."""
    if _session_maker is None:
        return configure_engine()
    return _session_maker


async def init_db(database_url: str | None = None) -> None:
    """Create tables if missing and seed default settings."""
    if database_url is not None or _engine is None:
        configure_engine(database_url)
    assert _engine is not None
    assert _session_maker is not None

    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with _session_maker() as session:
        existing = set((await session.scalars(select(Setting.key))).all())
        for key, value in DEFAULT_SETTINGS.items():
            if key not in existing:
                session.add(Setting(key=key, value=value))
        await session.commit()


async def close_db() -> None:
    """Dispose the engine cleanly on shutdown."""
    global _engine, _session_maker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_maker = None


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a short-lived async DB session."""
    maker = get_session_maker()
    async with maker() as session:
        yield session


def hash_token(raw_token: str) -> str:
    """Return the SHA-256 hex digest of a raw invite token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


async def find_user_by_token(db: AsyncSession, raw_token: str) -> User | None:
    """Look up a user by SHA-256 token hash and verify in constant time."""
    token = raw_token.strip()
    if not token:
        return None
    digest = hash_token(token)
    user = await db.scalar(select(User).where(User.token_hash == digest))
    if user is None:
        return None
    if not hmac.compare_digest(user.token_hash.encode("utf-8"), digest.encode("utf-8")):
        return None
    return user


def _parse_bool(raw: str, default: bool) -> bool:
    lowered = raw.strip().lower()
    if lowered in {"true", "1", "yes", "on"}:
        return True
    if lowered in {"false", "0", "no", "off"}:
        return False
    return default


def _parse_int(raw: str, default: int) -> int:
    try:
        return max(0, int(raw.strip()))
    except (ValueError, TypeError):
        return default


async def load_settings(db: AsyncSession) -> AppSettings:
    """Read all runtime settings from the DB with safe defaults."""
    rows = (await db.scalars(select(Setting))).all()
    values = {**DEFAULT_SETTINGS, **{row.key: row.value for row in rows}}
    return AppSettings(
        auto_approve=_parse_bool(values["auto_approve"], False),
        default_daily_limit=_parse_int(values["default_daily_limit"], 10),
        global_daily_limit=_parse_int(values["global_daily_limit"], 100),
        new_user_daily_limit=_parse_int(values["new_user_daily_limit"], 3),
    )


def effective_user_limit(user: User, settings: AppSettings) -> int:
    """Return the user's daily limit override or fall back to the global default."""
    if user.daily_limit is not None:
        return user.daily_limit
    return settings.default_daily_limit
