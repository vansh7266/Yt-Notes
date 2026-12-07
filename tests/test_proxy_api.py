import asyncio
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

PROXY_DIR = Path(__file__).resolve().parent.parent / "proxy"
if str(PROXY_DIR) not in sys.path:
    sys.path.insert(0, str(PROXY_DIR))

import db  # noqa: E402
import main  # noqa: E402
import sarvam  # noqa: E402
from models import Setting, UsageLog, User  # noqa: E402


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test.db"
    monkeypatch.setenv("SARVAM_API_KEY", "test-sarvam-key")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-admin-password")
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret-32-bytes-long")

    main.cache = main.NotesCache()
    main.register_limiter.clear()

    with TestClient(main.app) as test_client:
        yield test_client


def _run(coro):
    return asyncio.run(coro)


def _sample_transcript(words: int = 80) -> str:
    return " ".join(f"word{i}" for i in range(words))


def test_health_and_disabled_docs(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_register_pending_duplicate_and_rate_limit(client: TestClient) -> None:
    res = client.post("/register", json={"name": "  Alice  ", "email": " Alice@Example.com "})
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "pending"
    token = body["token"]
    assert len(token) > 20

    async def inspect_user():
        async with db.get_session_maker()() as s:
            user = await s.scalar(select(User).where(User.email == "alice@example.com"))
            assert user is not None
            assert user.name == "Alice"
            assert user.token_hash != token
            assert user.token_hash == db.hash_token(token)
            assert user.daily_limit is None

    _run(inspect_user())

    dup = client.post("/register", json={"name": "Alice 2", "email": "alice@example.com"})
    assert dup.status_code == 409
    assert "Already registered" in dup.json()["detail"]

    for i in range(3):
        r = client.post("/register", json={"name": f"User {i}", "email": f"u{i}@example.com"})
        assert r.status_code == 200

    limited = client.post("/register", json={"name": "User 3", "email": "u3@example.com"})
    assert limited.status_code == 429


def test_register_auto_approve_and_me(client: TestClient) -> None:
    async def enable_auto_approve():
        async with db.get_session_maker()() as s:
            setting = await s.get(Setting, "auto_approve")
            assert setting is not None
            setting.value = "true"
            await s.commit()

    _run(enable_auto_approve())

    res = client.post("/register", json={"name": "Bob", "email": "bob@example.com"})
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "active"

    me_resp = client.get("/me", headers={"X-Invite-Token": data["token"]})
    assert me_resp.status_code == 200
    assert me_resp.json() == {
        "name": "Bob",
        "status": "active",
        "used_today": 0,
        "daily_limit": 3,
    }

    bad_me = client.get("/me", headers={"X-Invite-Token": "wrong-token"})
    assert bad_me.status_code == 401


def test_notes_status_checks_success_cache_limit_and_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    reg = client.post("/register", json={"name": "Charlie", "email": "charlie@example.com"})
    token = reg.json()["token"]
    headers = {"X-Invite-Token": token}
    payload = {
        "video_id": "7IS7gigunyI",
        "title": "The OSI Model",
        "transcript": _sample_transcript(80),
    }

    # Unknown token -> 401
    assert (
        client.post("/notes", json=payload, headers={"X-Invite-Token": "nope"}).status_code
        == 401
    )

    # Pending -> 403
    r_pending = client.post("/notes", json=payload, headers=headers)
    assert r_pending.status_code == 403
    assert "Waiting for the owner's approval" in r_pending.json()["detail"]

    async def set_status(status: str, limit: int | None = None):
        async with db.get_session_maker()() as s:
            user = await s.scalar(select(User).where(User.email == "charlie@example.com"))
            assert user is not None
            user.status = status
            user.daily_limit = limit
            await s.commit()

    _run(set_status("paused"))
    assert client.post("/notes", json=payload, headers=headers).status_code == 403

    _run(set_status("blocked"))
    assert client.post("/notes", json=payload, headers=headers).status_code == 403

    # Missing video_id rejected
    _run(set_status("active", limit=1))
    assert (
        client.post(
            "/notes",
            json={"title": "No ID", "transcript": _sample_transcript(80)},
            headers=headers,
        ).status_code
        == 422
    )

    async def fake_stream_generate(_client, _prompt, usage_out=None):
        yield "# Notes\n\n"
        yield "Generated content."
        if usage_out is not None:
            usage_out.input_tokens = 120
            usage_out.output_tokens = 45
            usage_out.total_tokens = 165

    monkeypatch.setattr(sarvam, "stream_generate", fake_stream_generate)

    # First run: success, consumes 1 of daily limit 1
    r1 = client.post("/notes", json=payload, headers=headers)
    assert r1.status_code == 200
    assert "Generated content." in r1.text

    # Cache hit on exact same transcript: succeeds without hitting limit & logs cached=True
    r2 = client.post("/notes", json=payload, headers=headers)
    assert r2.status_code == 200
    assert "Generated content." in r2.text

    # Different transcript hits per-user daily limit (1) -> 429
    payload2 = {
        "video_id": "dQw4w9WgXcQ",
        "title": "Another Video",
        "transcript": _sample_transcript(90) + " extra",
    }
    r3 = client.post("/notes", json=payload2, headers=headers)
    assert r3.status_code == 429

    # Raise user limit to 5 and simulate Sarvam failure -> streams warning and logs failed
    _run(set_status("active", limit=5))

    async def failing_stream_generate(_client, _prompt, usage_out=None):
        if False:
            yield ""
        raise sarvam.SarvamError("The AI credits are used up.")

    monkeypatch.setattr(sarvam, "stream_generate", failing_stream_generate)
    r4 = client.post("/notes", json=payload2, headers=headers)
    assert r4.status_code == 200
    assert "Stopped early: The AI credits are used up." in r4.text

    async def verify_logs():
        async with db.get_session_maker()() as s:
            logs = (await s.scalars(select(UsageLog).order_by(UsageLog.id))).all()
            assert len(logs) == 3
            assert logs[0].status == "success"
            assert logs[0].cached is False
            assert logs[0].video_id == "7IS7gigunyI"
            assert logs[0].input_tokens == 120
            assert logs[0].output_tokens == 45
            assert logs[0].total_tokens == 165

            assert logs[1].status == "success"
            assert logs[1].cached is True
            assert logs[1].total_tokens == 0

            assert logs[2].status == "failed"
            assert logs[2].cached is False
            assert logs[2].video_id == "dQw4w9WgXcQ"
            assert logs[2].error_message == "The AI credits are used up."

            user = await s.scalar(select(User).where(User.email == "charlie@example.com"))
            assert user is not None and user.last_used_at is not None

    _run(verify_logs())


def test_sarvam_token_fallback_and_neon_url_normalization() -> None:
    usage = sarvam.TokenUsage()
    sarvam._finalize_usage(
        None, user_prompt="one two three four five", content="hello world notes", out=usage
    )
    assert usage.input_tokens == round(5 * 1.3)
    assert usage.output_tokens == round(3 * 1.3)
    assert usage.total_tokens == usage.input_tokens + usage.output_tokens

    clean_url, connect_args = db._prepare_async_url(
        "postgresql://user:pass@ep-cool-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    )
    assert clean_url.startswith("postgresql+asyncpg://")
    assert "sslmode" not in clean_url
    assert "channel_binding" not in clean_url
    assert "ssl" in connect_args


def test_sarvam_sse_stream_parsing_and_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    sse_body = (
        'data: {"choices":[{"delta":{"reasoning_content":"secret thought"},"finish_reason":null}]}\n\n'
        'data: {"choices":[{"delta":{"content":"# Title\\n"},"finish_reason":null}]}\n\n'
        'data: {"choices":[{"delta":{"content":"Body text"},"finish_reason":"stop"}]}\n\n'
        'data: {"choices":[],"usage":{"prompt_tokens":42,"completion_tokens":18,"total_tokens":60}}\n\n'
        "data: [DONE]\n\n"
    ).encode("utf-8")

    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=sse_body, headers={"content-type": "text/event-stream"})
    )

    async def run_stream():
        usage = sarvam.TokenUsage()
        chunks: list[str] = []
        async with httpx.AsyncClient(transport=transport) as client:
            async for delta in sarvam.stream_generate(client, "prompt", usage_out=usage):
                chunks.append(delta)
        return chunks, usage

    chunks, usage = _run(run_stream())
    assert chunks == ["# Title\n", "Body text"]
    assert "secret thought" not in "".join(chunks)
    assert usage.input_tokens == 42
    assert usage.output_tokens == 18
    assert usage.total_tokens == 60


def test_global_daily_limit_returns_503(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    reg = client.post("/register", json={"name": "Dana", "email": "dana@example.com"})
    token = reg.json()["token"]
    headers = {"X-Invite-Token": token}

    async def setup_active_and_global_limit():
        async with db.get_session_maker()() as s:
            user = await s.scalar(select(User).where(User.email == "dana@example.com"))
            assert user is not None
            user.status = "active"
            global_lim = await s.get(Setting, "global_daily_limit")
            assert global_lim is not None
            global_lim.value = "1"
            await s.commit()

    _run(setup_active_and_global_limit())

    async def fake_stream_generate(_client, _prompt, usage_out=None):
        yield "# Notes\n\nOk."
        if usage_out is not None:
            usage_out.input_tokens = 10
            usage_out.output_tokens = 5
            usage_out.total_tokens = 15

    monkeypatch.setattr(sarvam, "stream_generate", fake_stream_generate)

    r1 = client.post(
        "/notes",
        json={"video_id": "7IS7gigunyI", "title": "V1", "transcript": _sample_transcript(70)},
        headers=headers,
    )
    assert r1.status_code == 200

    r2 = client.post(
        "/notes",
        json={"video_id": "dQw4w9WgXcQ", "title": "V2", "transcript": _sample_transcript(85)},
        headers=headers,
    )
    assert r2.status_code == 503
