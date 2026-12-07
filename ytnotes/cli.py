import argparse
import getpass
import threading
import webbrowser

import uvicorn

from ytnotes import __version__
from ytnotes.config import load_config, save_token


def _setup() -> None:
    token = getpass.getpass("Paste your invite token (it stays hidden): ").strip()
    if not token:
        print("No token entered, nothing saved.")
        return
    save_token(token)
    print("Saved. Now run: ytnotes serve")


def _serve(port: int, open_browser: bool) -> None:
    from ytnotes.server import app

    if not load_config()["token"]:
        print("No invite token saved yet. Run: ytnotes setup")
        return

    url = f"http://127.0.0.1:{port}"
    print(f"Yt-Notes is running at {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def main() -> None:
    parser = argparse.ArgumentParser(prog="ytnotes", description="YouTube link to study notes.")
    parser.add_argument("--version", action="version", version=f"ytnotes {__version__}")
    commands = parser.add_subparsers(dest="command")

    commands.add_parser("setup", help="Save your invite token")
    serve = commands.add_parser("serve", help="Start the notes page")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--no-browser", action="store_true")

    args = parser.parse_args()
    if args.command == "setup":
        _setup()
    elif args.command == "serve":
        _serve(args.port, open_browser=not args.no_browser)
    else:
        parser.print_help()