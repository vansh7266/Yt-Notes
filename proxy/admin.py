import csv
import hmac
import io
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import case, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

import db
import limits
from models import Setting, UsageLog, User

IST = ZoneInfo("Asia/Kolkata")
TEMPLATES_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

SESSION_COOKIE = "ytnotes_admin"
FLASH_COOKIE = "ytnotes_admin_flash"
SESSION_MAX_AGE = 8 * 3600
FLASH_MAX_AGE = 120
PAGE_SIZE = 25

login_limiter = limits.SlidingWindowLimiter(max_attempts=5, window_seconds=900)
router = APIRouter(prefix="/admin", include_in_schema=False)


def _serializer(salt: str) -> URLSafeTimedSerializer:
    secret = os.environ.get("SESSION_SECRET", "")
    if not secret:
        raise RuntimeError("SESSION_SECRET is not set.")
    return URLSafeTimedSerializer(secret, salt=salt)


def _is_https(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if proto == "https":
        return True
    if os.environ.get("COOKIE_SECURE", "").strip().lower() == "true":
        return True
    return request.url.scheme == "https"


def _read_session(request: Request) -> dict | None:
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        return None
    try:
        data = _serializer("ytnotes-admin-session").loads(raw, max_age=SESSION_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(data, dict) or data.get("sub") != "admin" or not data.get("csrf"):
        return None
    return data


def _require_csrf(session_data: dict, csrf_token: str) -> None:
    expected = str(session_data.get("csrf", ""))
    if not csrf_token or not expected or not hmac.compare_digest(csrf_token, expected):
        raise HTTPException(403, "Invalid CSRF token.")


def _set_flash(response: Response, request: Request, payload: dict) -> None:
    signed = _serializer("ytnotes-admin-flash").dumps(payload)
    response.set_cookie(
        key=FLASH_COOKIE,
        value=signed,
        max_age=FLASH_MAX_AGE,
        httponly=True,
        secure=_is_https(request),
        samesite="strict",
        path="/admin",
    )


def _pop_flash(request: Request) -> dict | None:
    raw = request.cookies.get(FLASH_COOKIE)
    if not raw:
        return None
    try:
        data = _serializer("ytnotes-admin-flash").loads(raw, max_age=FLASH_MAX_AGE)
        return data if isinstance(data, dict) else None
    except (BadSignature, SignatureExpired):
        return None


def _fmt_ist(dt: datetime | None) -> str:
    if dt is None:
        return "—"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(IST).strftime("%d %b %Y, %H:%M IST")


def _fmt_duration(ms: int) -> str:
    if ms < 1000:
        return f"{ms} ms"
    secs = ms / 1000
    if secs < 60:
        return f"{secs:.1f}s"
    mins = int(secs // 60)
    rem = int(secs % 60)
    return f"{mins}m {rem:02d}s"


def _fmt_num(val: int | float | None) -> str:
    if val is None:
        return "0"
    return f"{int(val):,}"


templates.env.filters["ist"] = _fmt_ist
templates.env.filters["duration"] = _fmt_duration
templates.env.filters["num"] = _fmt_num


def _csv_safe(value: object) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _redirect_login() -> RedirectResponse:
    return RedirectResponse("/admin/login", status_code=303)


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> Response:
    if _read_session(request) is not None:
        return RedirectResponse("/admin", status_code=303)
    return templates.TemplateResponse(
        request,
        "login.html",
        {"error": None, "rate_limited": False},
    )


@router.post("/login", response_class=HTMLResponse)
async def login_submit(request: Request, password: str = Form(default="")) -> Response:
    client_ip = limits.get_client_ip(request)
    if login_limiter.is_limited(client_ip):
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                "error": "Too many failed login attempts. Wait 15 minutes and try again.",
                "rate_limited": True,
            },
            status_code=429,
        )

    expected = os.environ.get("ADMIN_PASSWORD", "")
    if not expected or not hmac.compare_digest(
        password.encode("utf-8"), expected.encode("utf-8")
    ):
        login_limiter.record(client_ip)
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": "Incorrect password.", "rate_limited": False},
            status_code=401,
        )

    login_limiter.reset(client_ip)
    csrf_token = secrets.token_urlsafe(32)
    signed = _serializer("ytnotes-admin-session").dumps({"sub": "admin", "csrf": csrf_token})
    response = RedirectResponse("/admin", status_code=303)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=signed,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        secure=_is_https(request),
        samesite="strict",
        path="/admin",
    )
    return response


@router.post("/logout")
async def logout(request: Request, csrf_token: str = Form(default="")) -> Response:
    session_data = _read_session(request)
    if session_data is None:
        return _redirect_login()
    _require_csrf(session_data, csrf_token)
    response = _redirect_login()
    response.delete_cookie(SESSION_COOKIE, path="/admin")
    response.delete_cookie(FLASH_COOKIE, path="/admin")
    return response


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def overview(request: Request) -> Response:
    session_data = _read_session(request)
    if session_data is None:
        return _redirect_login()

    start_utc, end_utc = limits.today_ist_bounds_utc()
    today_filter = (UsageLog.created_at >= start_utc, UsageLog.created_at < end_utc)

    async with db.get_session_maker()() as s:
        total_users = int(await s.scalar(select(func.count(User.id))) or 0)
        pending_users = (
            await s.scalars(
                select(User).where(User.status == "pending").order_by(User.created_at.asc())
            )
        ).all()

        videos_today = int(
            await s.scalar(
                select(func.count(UsageLog.id)).where(
                    *today_filter, UsageLog.cached.is_(False), UsageLog.status == "success"
                )
            )
            or 0
        )
        cached_today = int(
            await s.scalar(
                select(func.count(UsageLog.id)).where(
                    *today_filter, UsageLog.cached.is_(True), UsageLog.status == "success"
                )
            )
            or 0
        )
        tokens_today = int(
            await s.scalar(
                select(func.coalesce(func.sum(UsageLog.total_tokens), 0)).where(*today_filter)
            )
            or 0
        )
        failed_today = int(
            await s.scalar(
                select(func.count(UsageLog.id)).where(*today_filter, UsageLog.status == "failed")
            )
            or 0
        )

        recent_rows = (
            await s.execute(
                select(UsageLog, User.name, User.email)
                .join(User, UsageLog.user_id == User.id)
                .order_by(desc(UsageLog.created_at), desc(UsageLog.id))
                .limit(20)
            )
        ).all()
        settings = await db.load_settings(s)

    return templates.TemplateResponse(
        request,
        "overview.html",
        {
            "active_nav": "overview",
            "csrf_token": session_data["csrf"],
            "stats": {
                "total_users": total_users,
                "pending_count": len(pending_users),
                "videos_today": videos_today,
                "cached_today": cached_today,
                "tokens_today": tokens_today,
                "failed_today": failed_today,
                "global_daily_limit": settings.global_daily_limit,
            },
            "pending_users": pending_users,
            "recent_rows": recent_rows,
        },
    )


@router.get("/users", response_class=HTMLResponse)
async def users_list(
    request: Request, q: str = "", status: str = "all"
) -> Response:
    session_data = _read_session(request)
    if session_data is None:
        return _redirect_login()

    search = q.strip()
    status_filter = status.strip().lower()
    if status_filter not in {"all", "pending", "active", "paused", "blocked"}:
        status_filter = "all"

    async with db.get_session_maker()() as s:
        settings = await db.load_settings(s)
        stmt = (
            select(
                User,
                func.count(UsageLog.id).label("video_count"),
                func.coalesce(func.sum(UsageLog.total_tokens), 0).label("total_tokens"),
            )
            .outerjoin(UsageLog, UsageLog.user_id == User.id)
            .group_by(User.id)
            .order_by(desc(User.last_used_at), desc(User.created_at))
        )
        if status_filter != "all":
            stmt = stmt.where(User.status == status_filter)
        if search:
            pattern = f"%{search}%"
            stmt = stmt.where(or_(User.name.ilike(pattern), User.email.ilike(pattern)))
        rows = (await s.execute(stmt)).all()

    return templates.TemplateResponse(
        request,
        "users.html",
        {
            "active_nav": "users",
            "csrf_token": session_data["csrf"],
            "q": search,
            "status_filter": status_filter,
            "rows": rows,
            "default_daily_limit": settings.default_daily_limit,
        },
    )


@router.get("/users/{user_id}", response_class=HTMLResponse)
async def user_detail(request: Request, user_id: int, page: int = 1) -> Response:
    session_data = _read_session(request)
    if session_data is None:
        return _redirect_login()

    page = max(1, page)
    flash = _pop_flash(request)

    async with db.get_session_maker()() as s:
        user = await s.get(User, user_id)
        if user is None:
            raise HTTPException(404, "User not found.")

        settings = await db.load_settings(s)
        used_today, _ = await limits.get_usage_counts_today(s, user.id)

        totals_row = (
            await s.execute(
                select(
                    func.min(UsageLog.created_at).label("first_used_at"),
                    func.count(UsageLog.id).label("total_runs"),
                    func.coalesce(
                        func.sum(case((UsageLog.status == "success", 1), else_=0)), 0
                    ).label("success_count"),
                    func.coalesce(
                        func.sum(case((UsageLog.status == "failed", 1), else_=0)), 0
                    ).label("failed_count"),
                    func.coalesce(
                        func.sum(case((UsageLog.cached.is_(True), 1), else_=0)), 0
                    ).label("cached_count"),
                    func.coalesce(func.sum(UsageLog.input_tokens), 0).label("input_tokens"),
                    func.coalesce(func.sum(UsageLog.output_tokens), 0).label("output_tokens"),
                    func.coalesce(func.sum(UsageLog.total_tokens), 0).label("total_tokens"),
                ).where(UsageLog.user_id == user.id)
            )
        ).one()

        non_cached_runs = max(
            0, int(totals_row.success_count or 0) - int(totals_row.cached_count or 0)
        )
        avg_tokens = (
            round(int(totals_row.total_tokens or 0) / non_cached_runs)
            if non_cached_runs > 0
            else 0
        )

        total_logs = int(totals_row.total_runs or 0)
        total_pages = max(1, (total_logs + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(page, total_pages)
        offset = (page - 1) * PAGE_SIZE

        logs = (
            await s.scalars(
                select(UsageLog)
                .where(UsageLog.user_id == user.id)
                .order_by(desc(UsageLog.created_at), desc(UsageLog.id))
                .limit(PAGE_SIZE)
                .offset(offset)
            )
        ).all()

    response = templates.TemplateResponse(
        request,
        "user_detail.html",
        {
            "active_nav": "users",
            "csrf_token": session_data["csrf"],
            "user": user,
            "settings": settings,
            "used_today": used_today,
            "effective_limit": db.effective_user_limit(user, settings),
            "totals": {
                "first_used_at": totals_row.first_used_at,
                "total_runs": total_logs,
                "success_count": int(totals_row.success_count or 0),
                "failed_count": int(totals_row.failed_count or 0),
                "cached_count": int(totals_row.cached_count or 0),
                "input_tokens": int(totals_row.input_tokens or 0),
                "output_tokens": int(totals_row.output_tokens or 0),
                "total_tokens": int(totals_row.total_tokens or 0),
                "avg_tokens": avg_tokens,
            },
            "logs": logs,
            "page": page,
            "total_pages": total_pages,
            "flash": flash,
        },
    )
    if flash is not None:
        response.delete_cookie(FLASH_COOKIE, path="/admin")
    return response


async def _set_user_status(user_id: int, new_status: str) -> None:
    async with db.get_session_maker()() as s:
        user = await s.get(User, user_id)
        if user is None:
            raise HTTPException(404, "User not found.")
        user.status = new_status
        await s.commit()


@router.post("/users/{user_id}/status")
async def update_user_status(
    request: Request,
    user_id: int,
    status: str = Form(default=""),
    next_url: str = Form(default=""),
    csrf_token: str = Form(default=""),
) -> Response:
    session_data = _read_session(request)
    if session_data is None:
        return _redirect_login()
    _require_csrf(session_data, csrf_token)

    if status not in {"active", "paused", "blocked"}:
        raise HTTPException(400, "Invalid user status.")

    await _set_user_status(user_id, status)
    target = next_url if next_url.startswith("/admin") else f"/admin/users/{user_id}"
    response = RedirectResponse(target, status_code=303)
    _set_flash(response, request, {"kind": "ok", "message": f"User status set to {status}."})
    return response


@router.post("/users/{user_id}/limit")
async def update_user_limit(
    request: Request,
    user_id: int,
    daily_limit: str = Form(default=""),
    csrf_token: str = Form(default=""),
) -> Response:
    session_data = _read_session(request)
    if session_data is None:
        return _redirect_login()
    _require_csrf(session_data, csrf_token)

    cleaned = daily_limit.strip()
    parsed: int | None
    if cleaned == "":
        parsed = None
    else:
        try:
            parsed = int(cleaned)
        except ValueError:
            raise HTTPException(400, "Daily limit must be an integer.") from None
        if parsed < 0 or parsed > 100_000:
            raise HTTPException(400, "Daily limit must be between 0 and 100,000.")

    async with db.get_session_maker()() as s:
        user = await s.get(User, user_id)
        if user is None:
            raise HTTPException(404, "User not found.")
        user.daily_limit = parsed
        await s.commit()

    response = RedirectResponse(f"/admin/users/{user_id}", status_code=303)
    msg = (
        f"Custom daily limit set to {parsed}."
        if parsed is not None
        else "Custom daily limit cleared (using default)."
    )
    _set_flash(response, request, {"kind": "ok", "message": msg})
    return response


@router.post("/users/{user_id}/reset-token")
async def reset_user_token(
    request: Request, user_id: int, csrf_token: str = Form(default="")
) -> Response:
    session_data = _read_session(request)
    if session_data is None:
        return _redirect_login()
    _require_csrf(session_data, csrf_token)

    new_token = secrets.token_urlsafe(32)
    async with db.get_session_maker()() as s:
        user = await s.get(User, user_id)
        if user is None:
            raise HTTPException(404, "User not found.")
        user.token_hash = db.hash_token(new_token)
        await s.commit()

    response = RedirectResponse(f"/admin/users/{user_id}", status_code=303)
    _set_flash(
        response,
        request,
        {
            "kind": "token",
            "message": "New token generated. Share it with the user — it will not be shown again.",
            "new_token": new_token,
        },
    )
    return response


@router.post("/users/{user_id}/delete")
async def delete_user(
    request: Request, user_id: int, csrf_token: str = Form(default="")
) -> Response:
    session_data = _read_session(request)
    if session_data is None:
        return _redirect_login()
    _require_csrf(session_data, csrf_token)

    async with db.get_session_maker()() as s:
        user = await s.get(User, user_id)
        if user is None:
            raise HTTPException(404, "User not found.")
        await s.delete(user)
        await s.commit()

    return RedirectResponse("/admin/users", status_code=303)


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request) -> Response:
    session_data = _read_session(request)
    if session_data is None:
        return _redirect_login()

    flash = _pop_flash(request)
    async with db.get_session_maker()() as s:
        settings = await db.load_settings(s)

    response = templates.TemplateResponse(
        request,
        "settings.html",
        {
            "active_nav": "settings",
            "csrf_token": session_data["csrf"],
            "settings": settings,
            "flash": flash,
        },
    )
    if flash is not None:
        response.delete_cookie(FLASH_COOKIE, path="/admin")
    return response


@router.post("/settings")
async def settings_save(
    request: Request,
    auto_approve: str | None = Form(default=None),
    default_daily_limit: int = Form(...),
    new_user_daily_limit: int = Form(...),
    global_daily_limit: int = Form(...),
    csrf_token: str = Form(default=""),
) -> Response:
    session_data = _read_session(request)
    if session_data is None:
        return _redirect_login()
    _require_csrf(session_data, csrf_token)

    for value in (default_daily_limit, new_user_daily_limit, global_daily_limit):
        if value < 0 or value > 100_000:
            raise HTTPException(400, "Limits must be between 0 and 100,000.")

    updates = {
        "auto_approve": "true" if auto_approve == "on" else "false",
        "default_daily_limit": str(default_daily_limit),
        "new_user_daily_limit": str(new_user_daily_limit),
        "global_daily_limit": str(global_daily_limit),
    }

    async with db.get_session_maker()() as s:
        for key, value in updates.items():
            row = await s.get(Setting, key)
            if row is None:
                s.add(Setting(key=key, value=value))
            else:
                row.value = value
        await s.commit()

    response = RedirectResponse("/admin/settings", status_code=303)
    _set_flash(response, request, {"kind": "ok", "message": "Settings saved."})
    return response


@router.get("/export.csv")
async def export_csv(request: Request, user_id: int | None = None) -> Response:
    session_data = _read_session(request)
    if session_data is None:
        return _redirect_login()

    async with db.get_session_maker()() as s:
        stmt = (
            select(UsageLog, User.name, User.email)
            .join(User, UsageLog.user_id == User.id)
            .order_by(desc(UsageLog.created_at), desc(UsageLog.id))
        )
        if user_id is not None:
            stmt = stmt.where(UsageLog.user_id == user_id)
        rows = (await s.execute(stmt)).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "timestamp_ist",
            "user_name",
            "user_email",
            "video_id",
            "video_title",
            "word_count",
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "duration_ms",
            "status",
            "cached",
            "error_message",
        ]
    )
    for log, uname, uemail in rows:
        writer.writerow(
            [
                _fmt_ist(log.created_at),
                _csv_safe(uname),
                _csv_safe(uemail),
                _csv_safe(log.video_id or ""),
                _csv_safe(log.video_title),
                log.word_count,
                log.input_tokens,
                log.output_tokens,
                log.total_tokens,
                log.duration_ms,
                log.status,
                "true" if log.cached else "false",
                _csv_safe(log.error_message or ""),
            ]
        )

    filename = f"ytnotes-usage-user-{user_id}.csv" if user_id else "ytnotes-usage.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
