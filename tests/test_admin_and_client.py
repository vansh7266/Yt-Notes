import asyncio
import re
import stat
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

ROOT_DIR = Path(__file__).resolve().parent.parent
PROXY_DIR = ROOT_DIR / "proxy"
for p in (str(ROOT_DIR), str(PROXY_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import admin  # noqa: E402
import db  # noqa: E402
import main  # noqa: E402
import sarvam  # noqa: E402
from models import UsageLog, User  # noqa: E402
from ytnotes import config as client_config  # noqa: E402
from ytnotes import server as client_server  # noqa: E402
from ytnotes import updater  # noqa: E402


@pytest.fixture()
def proxy_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "admin_test.db"
    monkeypatch.setenv("SARVAM_API_KEY", "test-sarvam-key")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("ADMIN_PASSWORD", "super-secret-admin")
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret-value-123456")

    main.cache = main.NotesCache()
    main.register_limiter.clear()
    admin.login_limiter.clear()

    with TestClient(main.app) as tc:
        yield tc


def _extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None, "CSRF token not found in HTML"
    return match.group(1)


def test_admin_unauthenticated_redirects_and_login_rate_limit(
    proxy_client: TestClient,
) -> None:
    for path in (
        "/admin",
        "/admin/users",
        "/admin/users/1",
        "/admin/settings",
        "/admin/export.csv",
    ):
        resp = proxy_client.get(path, follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/admin/login"

    for _ in range(5):
        bad = proxy_client.post("/admin/login", data={"password": "wrong"})
        assert bad.status_code == 401

    locked = proxy_client.post("/admin/login", data={"password": "super-secret-admin"})
    assert locked.status_code == 429


def test_admin_full_workflow_csrf_tokens_limits_reset_and_csv(
    proxy_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Register a user
    reg = proxy_client.post("/register", json={"name": "Eve", "email": "eve@example.com"})
    assert reg.status_code == 200
    old_token = reg.json()["token"]

    # Login
    login_resp = proxy_client.post(
        "/admin/login",
        data={"password": "super-secret-admin"},
        follow_redirects=False,
    )
    assert login_resp.status_code == 303
    assert login_resp.headers["location"] == "/admin"

    overview = proxy_client.get("/admin")
    assert overview.status_code == 200
    assert "Eve" in overview.text
    csrf = _extract_csrf(overview.text)

    async def get_user_id() -> int:
        async with db.get_session_maker()() as s:
            user = await s.scalar(select(User).where(User.email == "eve@example.com"))
            assert user is not None
            return user.id

    uid = asyncio.run(get_user_id())

    # CSRF failure on POST without token
    no_csrf = proxy_client.post(
        f"/admin/users/{uid}/status",
        data={"status": "active", "csrf_token": "wrong"},
    )
    assert no_csrf.status_code == 403

    # Approve user from dashboard
    approve = proxy_client.post(
        f"/admin/users/{uid}/status",
        data={"status": "active", "csrf_token": csrf},
        follow_redirects=True,
    )
    assert approve.status_code == 200
    assert "active" in approve.text.lower()

    # Set per-user custom daily limit = 2
    lim_resp = proxy_client.post(
        f"/admin/users/{uid}/limit",
        data={"daily_limit": "2", "csrf_token": csrf},
        follow_redirects=True,
    )
    assert lim_resp.status_code == 200

    # Generate notes once to record token usage
    async def fake_stream_generate(_client, _prompt, usage_out=None):
        yield "# Notes\n\nStudy text."
        if usage_out is not None:
            usage_out.input_tokens = 300
            usage_out.output_tokens = 150
            usage_out.total_tokens = 450

    monkeypatch.setattr(sarvam, "stream_generate", fake_stream_generate)
    notes_resp = proxy_client.post(
        "/notes",
        json={
            "video_id": "7IS7gigunyI",
            "title": "=HYPERLINK(\"bad\")",
            "transcript": " ".join(["topic"] * 70),
        },
        headers={"X-Invite-Token": old_token},
    )
    assert notes_resp.status_code == 200

    # User detail shows token totals and video link
    detail = proxy_client.get(f"/admin/users/{uid}")
    assert detail.status_code == 200
    assert "300" in detail.text
    assert "150" in detail.text
    assert "450" in detail.text
    assert "7IS7gigunyI" in detail.text

    # Users search/filter
    users_page = proxy_client.get("/admin/users?q=eve&status=active")
    assert users_page.status_code == 200
    assert "eve@example.com" in users_page.text

    # Reset token: shows new token once; old token stops working; new token works
    reset = proxy_client.post(
        f"/admin/users/{uid}/reset-token",
        data={"csrf_token": csrf},
        follow_redirects=True,
    )
    assert reset.status_code == 200
    tok_match = re.search(r'id="new-token-value"[^>]*>([^<]+)<', reset.text)
    assert tok_match is not None
    new_token = tok_match.group(1)
    assert new_token != old_token

    # Flash cookie should not show token on second GET
    detail_again = proxy_client.get(f"/admin/users/{uid}")
    assert new_token not in detail_again.text

    assert proxy_client.get("/me", headers={"X-Invite-Token": old_token}).status_code == 401
    me_new = proxy_client.get("/me", headers={"X-Invite-Token": new_token})
    assert me_new.status_code == 200
    assert me_new.json()["daily_limit"] == 2

    # Settings update takes effect immediately
    settings_save = proxy_client.post(
        "/admin/settings",
        data={
            "auto_approve": "on",
            "default_daily_limit": "12",
            "new_user_daily_limit": "5",
            "global_daily_limit": "200",
            "csrf_token": csrf,
        },
        follow_redirects=True,
    )
    assert settings_save.status_code == 200

    reg_auto = proxy_client.post("/register", json={"name": "Frank", "email": "frank@example.com"})
    assert reg_auto.status_code == 200
    assert reg_auto.json()["status"] == "active"

    # CSV export includes formula-sanitized video title
    csv_resp = proxy_client.get("/admin/export.csv")
    assert csv_resp.status_code == 200
    assert "'=HYPERLINK" in csv_resp.text

    # Delete user removes user and logs
    del_resp = proxy_client.post(
        f"/admin/users/{uid}/delete",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert del_resp.status_code == 303

    async def verify_deleted():
        async with db.get_session_maker()() as s:
            assert await s.get(User, uid) is None
            remaining = (await s.scalars(select(UsageLog).where(UsageLog.user_id == uid))).all()
            assert remaining == []

    asyncio.run(verify_deleted())


def test_client_registration_status_and_updater(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = tmp_path / ".ytnotes" / "config.json"
    monkeypatch.setattr(client_config, "CONFIG_PATH", cfg_path)
    monkeypatch.delenv("YTNOTES_TOKEN", raising=False)
    monkeypatch.setenv("YTNOTES_PROXY_URL", "http://127.0.0.1:8000")

    tc = TestClient(client_server.app)

    # Initially unregistered
    st0 = tc.get("/api/status")
    assert st0.status_code == 200
    assert st0.json()["registered"] is False

    # Register via local server -> writes 0600 config.json
    monkeypatch.setattr(
        client_server,
        "register_user",
        lambda name, email: {"token": "tok-123", "status": "pending"},
    )
    reg = tc.post("/api/register", json={"name": "Alice", "email": "alice@example.com"})
    assert reg.status_code == 200
    assert reg.json()["status"] == "pending"
    assert cfg_path.exists()
    assert stat.S_IMODE(cfg_path.stat().st_mode) == 0o600

    # Status reflects pending / active from proxy
    monkeypatch.setattr(
        client_server,
        "fetch_me",
        lambda: {"name": "Alice", "status": "active", "used_today": 1, "daily_limit": 10},
    )
    st1 = tc.get("/api/status")
    assert st1.status_code == 200
    assert st1.json()["status"] == "active"
    assert st1.json()["used_today"] == 1

    # Version check detects newer GitHub version
    class _FakeResp:
        status_code = 200
        text = '__version__ = "9.9.9"\n'

    monkeypatch.setattr(updater, "_cached_at", 0.0)
    monkeypatch.setattr(updater.httpx, "get", lambda *a, **kw: _FakeResp())
    ver = tc.get("/api/version?force=true")
    assert ver.status_code == 200
    assert ver.json()["update_available"] is True
    assert ver.json()["latest_version"] == "9.9.9"

    # Cross-origin update POST blocked
    blocked_update = tc.post("/api/update", headers={"Origin": "https://evil.example"})
    assert blocked_update.status_code == 403

    # Local update runs cleanly
    class _Proc:
        returncode = 0
        stdout = "ok"
        stderr = ""

    monkeypatch.setattr(updater.subprocess, "run", lambda *a, **kw: _Proc())
    upd = tc.post("/api/update", headers={"Origin": "http://127.0.0.1:8765"})
    assert upd.status_code == 200
    assert upd.json()["ok"] is True
