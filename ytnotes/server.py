from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from ytnotes.errors import YtNotesError
from ytnotes.notes_client import open_notes_stream
from ytnotes.transcript import extract_video_id, fetch_title, fetch_transcript

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="Yt-Notes")


class NotesRequest(BaseModel):
    url: str


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.post("/api/notes")
def create_notes(body: NotesRequest) -> StreamingResponse:
    try:
        video_id = extract_video_id(body.url)
        transcript = fetch_transcript(video_id)
        title = fetch_title(video_id)
        stream = open_notes_stream(title, transcript)
    except YtNotesError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    return StreamingResponse(stream, media_type="text/plain; charset=utf-8")