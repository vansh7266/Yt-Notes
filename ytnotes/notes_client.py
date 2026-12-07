from collections.abc import Iterator

import httpx

from ytnotes.config import load_config
from ytnotes.errors import NotesError

# Generous read timeout: the server may think for a while on each part.
_TIMEOUT = httpx.Timeout(30.0, read=300.0)
_SHORT_TIMEOUT = httpx.Timeout(20.0)


def register_user(name: str, email: str) -> dict[str, str]:
    """Register a user with the proxy and return {token, status}."""
    config = load_config()
    url = f"{config['proxy_url'].rstrip('/')}/register"
    try:
        response = httpx.post(
            url,
            json={"name": name, "email": email},
            timeout=_SHORT_TIMEOUT,
        )
    except httpx.HTTPError:
        raise NotesError(
            "Could not reach the notes server. If it was idle, wait a minute and retry."
        ) from None

    if response.status_code != 200:
        raise NotesError(_error_message(response))

    try:
        data = response.json()
        return {"token": str(data["token"]), "status": str(data["status"])}
    except (ValueError, KeyError, TypeError):
        raise NotesError("Unexpected response from the notes server.") from None


def fetch_me() -> dict[str, str | int]:
    """Fetch the current user's status and today's quota from the proxy."""
    config = load_config()
    if not config["token"]:
        raise NotesError("No invite token saved.")

    url = f"{config['proxy_url'].rstrip('/')}/me"
    try:
        response = httpx.get(
            url,
            headers={"X-Invite-Token": config["token"]},
            timeout=_SHORT_TIMEOUT,
        )
    except httpx.HTTPError:
        raise NotesError(
            "Could not reach the notes server. If it was idle, wait a minute and retry."
        ) from None

    if response.status_code != 200:
        raise NotesError(_error_message(response))

    try:
        data = response.json()
        return {
            "name": str(data["name"]),
            "status": str(data["status"]),
            "used_today": int(data["used_today"]),
            "daily_limit": int(data["daily_limit"]),
        }
    except (ValueError, KeyError, TypeError):
        raise NotesError("Unexpected response from the notes server.") from None


def open_notes_stream(video_id: str, title: str, transcript: str) -> Iterator[str]:
    """Connect to the notes server and return an iterator over the notes text.

    Errors (bad token, limits, server down) are raised here, before streaming starts.
    """
    config = load_config()
    if not config["token"]:
        raise NotesError("No invite token saved. Register on the page or run: ytnotes setup")

    client = httpx.Client(timeout=_TIMEOUT)
    try:
        request = client.build_request(
            "POST",
            f"{config['proxy_url'].rstrip('/')}/notes",
            json={"video_id": video_id, "title": title, "transcript": transcript},
            headers={"X-Invite-Token": config["token"]},
        )
        response = client.send(request, stream=True)
    except httpx.HTTPError:
        client.close()
        raise NotesError(
            "Could not reach the notes server. If it was idle, wait a minute and retry."
        ) from None

    if response.status_code != 200:
        try:
            response.read()
            message = _error_message(response)
        finally:
            response.close()
            client.close()
        raise NotesError(message)

    return _iterate_and_close(client, response)


def _iterate_and_close(client: httpx.Client, response: httpx.Response) -> Iterator[str]:
    try:
        yield from response.iter_text()
    finally:
        response.close()
        client.close()


def _error_message(response: httpx.Response) -> str:
    try:
        detail = response.json()["detail"]
        if isinstance(detail, list) and detail:
            first = detail[0]
            if isinstance(first, dict) and "msg" in first:
                return str(first["msg"]).removeprefix("Value error, ")
        return str(detail)
    except (ValueError, KeyError, TypeError):
        return f"The notes server returned an error ({response.status_code})."
