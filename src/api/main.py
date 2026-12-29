"""``uv run badminton``: serve the app on this machine only and open the browser."""

import argparse
import logging
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from api.app import BUILD_HINT, create_app

HOST = "127.0.0.1"
ROOT = Path(__file__).resolve().parents[2]


def _port_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((HOST, port)) != 0


def _open_when_ready(url: str, port: int) -> None:
    for _ in range(100):
        if not _port_free(port):
            webbrowser.open(url)
            return
        time.sleep(0.1)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="badminton", description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    args = parser.parse_args(argv)

    web_dist = ROOT / "web" / "dist"
    if not (web_dist / "index.html").is_file():
        sys.exit(BUILD_HINT)
    if not _port_free(args.port):
        sys.exit(
            f"Port {args.port} is already in use. The app may be running already at "
            f"http://{HOST}:{args.port}. Otherwise choose another with --port."
        )
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    from extract import engine

    url = f"http://{HOST}:{args.port}"
    app = create_app(engine, ROOT / "data", web_dist)
    if not args.no_browser:
        threading.Thread(target=_open_when_ready, args=(url, args.port), daemon=True).start()
    print(f"Badminton analyzer at {url}  (Ctrl+C to quit)", flush=True)
    uvicorn.run(
        app,
        host=HOST,
        port=args.port,
        timeout_graceful_shutdown=3,
        ws_per_message_deflate=False,  # the frames are JPEG already
    )
