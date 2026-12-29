"""QA: the API wired to the real engine (the API tests use a fake one).

Only the pose models are scripted. ``xfail(strict=True)`` marks an open defect from
docs/reviews/phase-0a.md.
"""

import time
from functools import partial
from types import SimpleNamespace

import numpy as np
import pytest
from fakes import CALIB_IDS, FakeBackend, clicks_for, two_players, write_video
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from test_engine import click

from api.app import create_app
from extract import engine
from extract.video import frame_at

BASE = "http://127.0.0.1:8765"


@pytest.fixture
def backend() -> FakeBackend:
    return FakeBackend(two_players, on_frame=lambda n: time.sleep(0.01))


@pytest.fixture
def client(tmp_path, backend):
    names = ["probe", "read_frame", "court_points", "calibrate", "load_result"]
    wired = SimpleNamespace(**{n: getattr(engine, n) for n in names})
    wired.LiveRun = partial(engine.LiveRun, backend_factory=backend.factory)
    with TestClient(create_app(wired, tmp_path / "data"), base_url=BASE) as test_client:
        yield test_client


def _open(client, path):
    response = client.post("/api/videos/open", json={"path": str(path)})
    assert response.status_code == 200, response.text
    return response.json()


def _start(client, video_id):
    body = {"points": [p.model_dump() for p in clicks_for(CALIB_IDS)], "confirmed": True}
    assert client.post(f"/api/videos/{video_id}/calibration", json=body).status_code == 200
    body = {"config": {}, "identity": click(0, 3.05, 3.0).model_dump()}
    return client.post(f"/api/videos/{video_id}/runs", json=body).json()["id"]


def _wait(client, run_id, condition):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = client.get(f"/api/runs/{run_id}").json()
        if condition(state):
            return state
        time.sleep(0.02)
    raise AssertionError(state)


def _frames(tmp_path, name="v.mkv", count=360):
    return write_video(tmp_path / name, [i / 30 for i in range(count)])


@pytest.mark.parametrize(
    "headers",
    [
        {"host": "evil.example"},
        {"host": "127.0.0.1.evil.example"},
        {"host": "localhost.evil.example"},
        {"host": "evil.example@127.0.0.1"},
        {"origin": "http://localhost.evil.example"},
        {"origin": "null"},
    ],
)
def test_rebinding_and_foreign_origins_are_refused(client, headers):
    assert client.get("/api/videos", headers=headers).status_code == 403
    assert client.post("/api/videos/browse", json={}, headers=headers).status_code == 403
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect("ws://127.0.0.1:8765/api/runs/x/live", headers=headers):
            pass
    assert refused.value.code == 1008


def test_variable_rate_video_at_a_non_english_path_keeps_real_times(client, tmp_path):
    folder = tmp_path / "my videos é 動画"
    folder.mkdir()
    times = [0.0, 0.033, 0.1, 0.5, 0.533, 1.2, 1.25, 2.0]
    video = _open(client, write_video(folder / "मैच 1.mkv", times))
    for asked, expected in [(0.0, 0.0), (0.4, 0.5), (0.6, 1.2), (1.9, 2.0)]:
        response = client.get(f"/api/videos/{video['id']}/frame", params={"t": asked})
        assert float(response.headers["x-frame-time"]) == pytest.approx(expected, abs=1e-3)
    assert frame_at(video["path"], 5.0)[1] == pytest.approx(2.0, abs=1e-3)


def test_resume_refuses_a_replaced_video(client, tmp_path):
    path = _frames(tmp_path)
    run_id = _start(client, _open(client, path)["id"])
    _wait(client, run_id, lambda s: s["stats"]["processed_frames"] >= 10)
    client.post(f"/api/runs/{run_id}/stop")
    _wait(client, run_id, lambda s: s["status"] == "stopped")
    write_video(
        path, [i / 30 for i in range(200)], paint=lambda i: np.zeros((360, 640, 3), "uint8")
    )
    response = client.post(f"/api/runs/{run_id}/resume")
    assert response.status_code == 409


def test_truncated_video_is_not_reported_as_complete(client, tmp_path):
    whole = write_video(tmp_path / "w.mp4", [i / 30 for i in range(360)], codec="libx264")
    # put the index at the front, as some recorders do, then cut the file in half
    import av

    fast = tmp_path / "cut.mp4"
    with (
        av.open(str(whole)) as source,
        av.open(str(fast), "w", options={"movflags": "faststart"}) as out,
    ):
        stream = out.add_stream_from_template(source.streams.video[0])
        for packet in source.demux(video=0):
            if packet.dts is not None:
                packet.stream = stream
                out.mux(packet)
    data = fast.read_bytes()
    fast.write_bytes(data[: len(data) * 3 // 4])
    video = _open(client, fast)
    run_id = _start(client, video["id"])
    state = _wait(client, run_id, lambda s: s["status"] in ("done", "failed"))
    assert state["status"] == "done", state
    reached = state["ended_early_at_s"]
    assert reached is not None and reached < video["duration_s"] - 1
    assert state["message"].startswith("The video ended early")
    # the planned total is not rewritten to what was reached
    assert state["stats"]["total_frames"] == pytest.approx(video["duration_s"] * 10, abs=1)
    assert state["stats"]["processed_frames"] < state["stats"]["total_frames"]
    result = client.get(f"/api/runs/{run_id}/result").json()
    assert result["ended_early_at_s"] == pytest.approx(reached)


@pytest.mark.parametrize("prefix", ["\\/", "/\\"])
def test_mixed_slash_network_path_is_refused_as_network(client, prefix):
    response = client.post(
        "/api/videos/open", json={"path": f"{prefix}127.0.0.1\\no-such-share\\a.mp4"}
    )
    assert response.json()["detail"].startswith("Network locations")


def test_correction_made_while_paused_survives_stop(client, tmp_path):
    video = _open(client, _frames(tmp_path, count=900))
    run_id = _start(client, video["id"])  # this click stands for the wrong pick
    _wait(client, run_id, lambda s: s["stats"]["processed_frames"] >= 40)
    client.post(f"/api/runs/{run_id}/pause")
    state = _wait(client, run_id, lambda s: s["status"] == "paused")
    at = (state["stats"]["processed_frames"] - 1) / 10
    body = {**click(at, 3.05, 3.0).model_dump(), "wrong_from": 0.0}
    assert client.post(f"/api/runs/{run_id}/identity", json=body).status_code == 200
    client.post(f"/api/runs/{run_id}/stop")
    _wait(client, run_id, lambda s: s["status"] == "stopped")
    result = client.get(f"/api/runs/{run_id}/result").json()
    assert [p for p in result["points"] if p["t"] < at] == []
