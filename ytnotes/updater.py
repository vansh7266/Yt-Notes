import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

from ytnotes import __version__
from ytnotes.errors import NotesError

GITHUB_INIT_URL = (
    "https://raw.githubusercontent.com/vansh7266/Yt-Notes/main/ytnotes/__init__.py"
)
REPO_GIT_URL = "git+https://github.com/vansh7266/Yt-Notes.git"
_CACHE_TTL_SECONDS = 900
_VERSION_RE = re.compile(r'__version__\s*=\s*["\'](\d+\.\d+\.\d+)["\']')

_cached_at = 0.0
_cached_latest = __version__


def _parse_version(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.strip().split("."))


def check_for_update(force: bool = False) -> dict[str, str | bool]:
    """Check GitHub for a newer ytnotes version, failing softly when offline."""
    global _cached_at, _cached_latest
    now = time.monotonic()

    if force or now - _cached_at > _CACHE_TTL_SECONDS:
        try:
            resp = httpx.get(GITHUB_INIT_URL, timeout=4.0)
            if resp.status_code == 200:
                match = _VERSION_RE.search(resp.text)
                if match:
                    _cached_latest = match.group(1)
        except (httpx.HTTPError, ValueError):
            pass
        _cached_at = now

    try:
        update_available = _parse_version(_cached_latest) > _parse_version(__version__)
    except ValueError:
        update_available = False

    return {
        "current_version": __version__,
        "latest_version": _cached_latest,
        "update_available": update_available,
    }


def _upgrade_command() -> list[str]:
    """Pick pipx if installed inside a pipx venv, otherwise pip in the current Python."""
    exe_parts = {part.lower() for part in Path(sys.executable).parts}
    pipx_bin = shutil.which("pipx")
    if "pipx" in exe_parts and pipx_bin:
        return [pipx_bin, "install", "--force", REPO_GIT_URL]
    return [sys.executable, "-m", "pip", "install", "--upgrade", "--force-reinstall", REPO_GIT_URL]


def perform_update() -> dict[str, str | bool]:
    """Install the latest ytnotes package from GitHub and clear the version cache."""
    global _cached_at
    cmd = _upgrade_command()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.SubprocessError) as exc:
        raise NotesError(f"Could not run updater: {exc}") from None

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "Upgrade failed.").strip().splitlines()[-1]
        raise NotesError(f"Upgrade failed: {err[:200]}")

    _cached_at = 0.0
    return {
        "ok": True,
        "message": "Updated to the latest version. Restart `ytnotes serve` (Ctrl+C, then run `ytnotes serve`) to apply.",
    }
