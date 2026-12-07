import json
import os
from pathlib import Path

# Set this to your Render URL after you deploy the proxy.
DEFAULT_PROXY_URL = "https://your-proxy-name.onrender.com"

CONFIG_PATH = Path.home() / ".ytnotes" / "config.json"


def _read_file() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_config() -> dict:
    """Environment variables win over the saved config file."""
    saved = _read_file()
    return {
        "proxy_url": os.environ.get("YTNOTES_PROXY_URL")
        or saved.get("proxy_url")
        or DEFAULT_PROXY_URL,
        "token": os.environ.get("YTNOTES_TOKEN") or saved.get("token", ""),
    }


def save_token(token: str) -> None:
    """Save the token in a file only the current user can read."""
    data = _read_file()
    data["token"] = token
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)

    descriptor = os.open(CONFIG_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)
    os.chmod(CONFIG_PATH, 0o600)