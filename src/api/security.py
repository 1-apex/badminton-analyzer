"""Only pages and programs on this machine may talk to a server that can open local files."""

from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

LOCAL_NAMES = {"127.0.0.1", "localhost"}


def _hostname(url: str) -> str | None:
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None


def is_local(host: str | None, origin: str | None) -> bool:
    """True when the Host header, and the Origin header if sent, both name this machine."""
    if not host or "@" in host or "/" in host or _hostname(f"//{host}") not in LOCAL_NAMES:
        return False
    if origin is None:
        return True
    return origin.startswith(("http://", "https://")) and _hostname(origin) in LOCAL_NAMES


class LocalOnly:
    """ASGI middleware covering both HTTP requests and WebSocket handshakes."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = Headers(scope=scope)
            if not is_local(headers.get("host"), headers.get("origin")):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    response = JSONResponse(
                        {"detail": "This app only accepts requests from this computer."}, 403
                    )
                    await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
