from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from ytnotes.config import load_config, save_registration
from ytnotes.errors import YtNotesError
from ytnotes.notes_client import fetch_me, open_notes_stream, register_user
from ytnotes.transcript import extract_video_id, fetch_title, fetch_transcript
from ytnotes.updater import check_for_update, perform_update

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="Yt-Notes")


class NotesRequest(BaseModel):
    url: str


class RegisterBody(BaseModel):
    name: str
    email: str


def _require_local_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if not origin:
        return
    host = (urlparse(origin).hostname or "").lower()
    if host not in {"127.0.0.1", "localhost"}:
        raise HTTPException(status_code=403, detail="Cross-origin requests are not allowed.")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
def status() -> dict[str, bool | str | int]:
    config = load_config()
    if not config["token"]:
        return {
            "registered": False,
            "name": "",
            "email": "",
            "status": "unregistered",
            "used_today": 0,
            "daily_limit": 0,
        }
    try:
        me = fetch_me()
    except YtNotesError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None

    return {
        "registered": True,
        "name": me["name"],
        "email": config["email"],
        "status": me["status"],
        "used_today": me["used_today"],
        "daily_limit": me["daily_limit"],
    }


@app.post("/api/register")
def register(body: RegisterBody, request: Request) -> dict[str, bool | str]:
    _require_local_origin(request)
    name = body.name.strip()
    email = body.email.strip().lower()
    try:
        result = register_user(name, email)
    except YtNotesError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None

    save_registration(result["token"], name, email)
    return {"registered": True, "name": name, "status": result["status"]}


@app.get("/api/version")
def version(force: bool = False) -> dict[str, str | bool]:
    return check_for_update(force=force)


@app.post("/api/update")
def update_client(request: Request) -> dict[str, str | bool]:
    _require_local_origin(request)
    try:
        return perform_update()
    except YtNotesError as error:
        raise HTTPException(status_code=500, detail=str(error)) from None


@app.post("/api/notes")
def create_notes(body: NotesRequest, request: Request) -> StreamingResponse:
    _require_local_origin(request)
    try:
        video_id = extract_video_id(body.url)
        transcript = fetch_transcript(video_id)
        title = fetch_title(video_id)
        stream = open_notes_stream(video_id, title, transcript)
    except YtNotesError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    return StreamingResponse(
        stream,
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
