import json
import sys
import threading
import time

import pytest
from fake_engine import MAGIC

from api import dialog as dialog_module


def answer(client, payload: dict) -> None:
    """Replace the child process with one that replies at once, without any window."""
    text = json.dumps(payload)
    client.app.state.dialog.command = lambda: [sys.executable, "-c", f"print({text!r})"]


def browse(client, **kwargs):
    return client.post("/api/videos/browse", json={}, **kwargs)


def test_chosen_file_is_registered_in_place(client, data, tmp_path):
    chosen = tmp_path / "match night.mp4"
    chosen.write_bytes(MAGIC)
    answer(client, {"path": chosen.as_posix()})
    response = browse(client)
    assert response.status_code == 200
    assert response.json()["path"] == str(chosen.resolve())
    assert list((data / "raw").iterdir()) == []
    assert "match night.mp4" in [v["name"] for v in client.get("/api/videos").json()]


def test_cancel_returns_nothing(client):
    answer(client, {"path": ""})
    response = browse(client)
    assert (response.status_code, response.json()) == (200, None)


def test_missing_tkinter_is_explained(client):
    answer(client, {"missing": True})
    response = browse(client)
    assert response.status_code == 501
    assert "Paste the file path" in response.json()["detail"]


def test_broken_child_is_reported(client):
    client.app.state.dialog.command = lambda: [sys.executable, "-c", "raise SystemExit(3)"]
    assert browse(client).status_code == 500


def test_wrong_file_type_is_refused(client, tmp_path):
    other = tmp_path / "notes.txt"
    other.write_bytes(MAGIC)
    answer(client, {"path": str(other)})
    assert browse(client).status_code == 400


def test_second_dialog_is_refused_and_shutdown_closes_the_first(client):
    dialog = client.app.state.dialog
    dialog.command = lambda: [sys.executable, "-c", "import time; time.sleep(30)"]
    first: list = []
    thread = threading.Thread(target=lambda: first.append(browse(client)))
    thread.start()
    deadline = time.monotonic() + 10
    while dialog._process is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert browse(client).status_code == 409
    dialog.close()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert first[0].status_code == 500
    answer(client, {"path": ""})
    assert browse(client).status_code == 200


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"content-type": "application/x-www-form-urlencoded"}, 415),
        ({"content-type": "text/plain"}, 415),
        ({"content-type": "application/json", "origin": "http://evil.example"}, 403),
        ({"content-type": "application/json", "host": "evil.example"}, 403),
    ],
)
def test_other_sites_cannot_open_the_dialog(client, headers, status):
    def never() -> list[str]:
        raise AssertionError("the dialog must not be launched")

    client.app.state.dialog.command = never
    response = client.post("/api/videos/browse", content=b"{}", headers=headers)
    assert response.status_code == status


def test_child_script_is_valid_and_filters_videos():
    compile(dialog_module.CHILD, "child", "exec")
    command = dialog_module.FileDialog().command()
    assert "*.mp4" in command[-1] and "*.mov" in command[-1]
