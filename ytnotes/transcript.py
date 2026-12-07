import re
from urllib.parse import parse_qs, urlparse

import httpx
from youtube_transcript_api import (
    CouldNotRetrieveTranscript,
    IpBlocked,
    NoTranscriptFound,
    RequestBlocked,
    TranscriptsDisabled,
    VideoUnavailable,
    YouTubeTranscriptApi,
)

from ytnotes.errors import TranscriptError

PREFERRED_LANGUAGES = ["en", "en-US", "en-IN", "en-GB", "hi"]
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_PATH_PREFIXES = {"shorts", "embed", "live", "v"}
_NOISE = re.compile(r"\[(?:music|applause|laughter)\]", re.IGNORECASE)


def extract_video_id(url_or_id: str) -> str:
    """Accept watch, youtu.be, shorts, embed and live links, or a bare video ID."""
    text = url_or_id.strip()
    if _VIDEO_ID.match(text):
        return text

    parsed = urlparse(text if "://" in text else f"https://{text}")
    host = (parsed.hostname or "").removeprefix("www.").removeprefix("m.")
    candidate = None

    if host == "youtu.be":
        candidate = parsed.path.lstrip("/").split("/")[0]
    elif host in {"youtube.com", "music.youtube.com"}:
        if parsed.path == "/watch":
            candidate = parse_qs(parsed.query).get("v", [None])[0]
        else:
            parts = parsed.path.strip("/").split("/")
            if len(parts) >= 2 and parts[0] in _PATH_PREFIXES:
                candidate = parts[1]

    if candidate and _VIDEO_ID.match(candidate):
        return candidate
    raise TranscriptError("That doesn't look like a link to a single YouTube video.")


def fetch_transcript(video_id: str) -> str:
    """Return the transcript as one clean block of text."""
    try:
        available = YouTubeTranscriptApi().list(video_id)
        try:
            transcript = available.find_transcript(PREFERRED_LANGUAGES)
        except NoTranscriptFound:
            transcript = next(iter(available), None)
        if transcript is None:
            raise TranscriptError("This video has no transcript.")
        snippets = transcript.fetch()
    except TranscriptsDisabled:
        raise TranscriptError("Captions are turned off for this video.") from None
    except VideoUnavailable:
        raise TranscriptError("This video is unavailable, private or age-restricted.") from None
    except (IpBlocked, RequestBlocked):
        raise TranscriptError(
            "YouTube is blocking requests from this network right now. "
            "Turn off any VPN, or try again later."
        ) from None
    except CouldNotRetrieveTranscript:
        raise TranscriptError("Could not get the transcript for this video.") from None

    text = " ".join(snippet.text for snippet in snippets)
    text = _NOISE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def fetch_title(video_id: str) -> str:
    """Best effort: the title only improves the notes, so failures are ignored."""
    try:
        response = httpx.get(
            "https://www.youtube.com/oembed",
            params={"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"},
            timeout=10,
        )
        response.raise_for_status()
        return response.json().get("title", "")
    except (httpx.HTTPError, ValueError):
        return ""