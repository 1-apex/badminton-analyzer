import pytest
from starlette.websockets import WebSocketDisconnect

from api.security import is_local


@pytest.mark.parametrize(
    ("host", "origin", "allowed"),
    [
        ("127.0.0.1:8765", None, True),
        ("localhost:8765", "http://localhost:8765", True),
        ("127.0.0.1:8765", "http://127.0.0.1:5173", True),
        ("evil.example", None, False),
        ("127.0.0.1.evil.example", None, False),
        ("127.0.0.1@evil.example", None, False),
        (None, None, False),
        ("127.0.0.1:8765", "http://evil.example", False),
        ("127.0.0.1:8765", "http://localhost.evil.example", False),
        ("127.0.0.1:8765", "null", False),
    ],
)
def test_is_local(host, origin, allowed):
    assert is_local(host, origin) is allowed


@pytest.mark.parametrize("headers", [{"host": "evil.example"}, {"origin": "https://evil.example"}])
def test_http_rejected(client, headers):
    assert client.get("/api/videos", headers=headers).status_code == 403
    response = client.post("/api/videos/open", json={"path": "C:\\a.mp4"}, headers=headers)
    assert response.status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"host": "evil.example"},
        {"host": "127.0.0.1:8765", "origin": "http://evil.example"},
    ],
)
def test_websocket_rejected(client, headers):
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect("/api/runs/any/live", headers=headers):
            pass
    assert refused.value.code == 1008
