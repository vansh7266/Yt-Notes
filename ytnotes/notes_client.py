from collections.abc import Iterator

import httpx

from ytnotes.config import load_config
from ytnotes.errors import NotesError

# Generous read timeout: the server may think for a while on each part.
_TIMEOUT = httpx.Timeout(30.0, read=300.0)


def open_notes_stream(title: str, transcript: str) -> Iterator[str]:
    """Connect to the notes server and return an iterator over the notes text.

    Errors (bad token, limits, server down) are raised here, before streaming starts.
    """
    config = load_config()
    if not config["token"]:
        raise NotesError("No invite token saved. Run: ytnotes setup")

    client = httpx.Client(timeout=_TIMEOUT)
    try:
        request = client.build_request(
            "POST",
            f"{config['proxy_url'].rstrip('/')}/notes",
            json={"title": title, "transcript": transcript},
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
        return str(response.json()["detail"])
    except (ValueError, KeyError, TypeError):
        return f"The notes server returned an error ({response.status_code})."