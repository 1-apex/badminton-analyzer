import asyncio
import json
import os
import struct
import threading
from pathlib import Path

import pytest
from fake_engine import JPEG, frame, stats
from fastapi.testclient import TestClient

from api.app import create_app
from api.framing import encode_frame
from conftest import BASE, calibrated_video, points, run_body, started_run

LOCAL = {"host": "127.0.0.1:8765"}


def test_court_points_and_calibration_reload(client, engine, data):
    assert len(client.get("/api/court/points").json()) == 6
    video_id = client.get("/api/videos").json()[0]["id"]
    url = f"/api/videos/{video_id}/calibration"
    assert client.get(url).json() is None
    saved = client.post(url, json={"points": points(5), "confirmed": True}).json()
    assert saved["confirmed"] is True and saved["result"]["ok"] is True
    with TestClient(create_app(engine, data), base_url=BASE) as again:
        assert again.get(url).json() == saved


def test_calibration_refuses_bad_input(client):
    video_id = client.get("/api/videos").json()[0]["id"]
    url = f"/api/videos/{video_id}/calibration"
    duplicate = {"points": points(4) + points(1)}
    unknown = {"points": [{"point_id": "zz", "px": 1, "py": 1}]}
    too_few = {"points": points(3), "confirmed": True}
    for body in (duplicate, unknown, too_few):
        assert client.post(url, json=body).status_code == 400


def test_start_needs_a_confirmed_court(client):
    video_id = client.get("/api/videos").json()[0]["id"]
    client.post(f"/api/videos/{video_id}/calibration", json={"points": points()})
    response = client.post(f"/api/videos/{video_id}/runs", json=run_body())
    assert response.status_code == 409
    assert "confirm" in response.json()["detail"]


def test_lifecycle(client, engine):
    run_id = started_run(client)
    fake = engine.runs[-1]
    assert client.get(f"/api/runs/{run_id}").json()["status"] == "running"
    assert client.get(f"/api/runs/{run_id}/result").status_code == 409
    assert client.post(f"/api/runs/{run_id}/pause").json()["status"] == "paused"
    click = {"t": 3, "px": 5, "py": 6}
    assert client.post(f"/api/runs/{run_id}/identity", json=click).status_code == 200
    assert fake.clicks[0].t == 3
    assert client.post(f"/api/runs/{run_id}/resume").json()["status"] == "running"
    assert client.post(f"/api/runs/{run_id}/stop").json()["status"] == "stopped"
    assert client.post(f"/api/runs/{run_id}/stop").json()["status"] == "stopped"
    assert client.post(f"/api/runs/{run_id}/pause").status_code == 409

    # Continuing keeps the run id and folder and hands over every identity click.
    assert client.post(f"/api/runs/{run_id}/resume").json()["status"] == "running"
    assert len(engine.runs) == 2
    assert engine.runs[1].out_dir == fake.out_dir
    assert [c.t for c in engine.runs[1].identity] == [0.5, 3]

    (fake.out_dir / "done.marker").touch()
    engine.runs[1].emit("done")
    assert client.get(f"/api/runs/{run_id}/result").json()["distance_m"] == 2.5
    assert client.post(f"/api/runs/{run_id}/resume").status_code == 409
    assert [r["id"] for r in client.get("/api/runs").json()] == [run_id]


def test_only_one_active_run(client):
    run_id = started_run(client)
    video_id = client.get("/api/videos").json()[0]["id"]
    second = client.post(f"/api/videos/{video_id}/runs", json=run_body())
    assert second.status_code == 409
    assert "in progress" in second.json()["detail"]
    client.post(f"/api/runs/{run_id}/stop")
    assert client.post(f"/api/videos/{video_id}/runs", json=run_body()).status_code == 200
    assert client.post(f"/api/runs/{run_id}/resume").status_code == 409


def test_engine_that_cannot_start_is_reported_and_frees_the_slot(client, engine):
    video_id = calibrated_video(client)
    real = engine.LiveRun

    def broken(*args):
        raise RuntimeError("model file missing")

    engine.LiveRun = broken
    response = client.post(f"/api/videos/{video_id}/runs", json=run_body())
    assert response.status_code == 500
    assert "model file missing" in response.json()["detail"]
    assert client.get("/api/runs").json()[0]["status"] == "failed"
    engine.LiveRun = real
    assert client.post(f"/api/videos/{video_id}/runs", json=run_body()).status_code == 200


def test_interrupted_run_is_offered_again_after_restart(engine, data):
    first = create_app(engine, data)
    client = TestClient(first, base_url=BASE)  # no context manager: the server "crashes"
    run_id = started_run(client)
    with TestClient(create_app(engine, data), base_url=BASE) as again:
        state = again.get(f"/api/runs/{run_id}").json()
        assert state["status"] == "stopped"
        assert "Interrupted" in state["message"]
        assert again.post(f"/api/runs/{run_id}/resume").json()["status"] == "running"


def test_shutdown_stops_the_active_run(engine, data):
    with TestClient(create_app(engine, data), base_url=BASE) as client:
        started_run(client)
    assert engine.runs[-1].state.status == "stopped"


def heat(client, run_id: str) -> dict[tuple[int, int], int]:
    grid = client.get(f"/api/runs/{run_id}/heatmap").json()
    assert (len(grid), len(grid[0])) == (27, 13)
    return {(r, c): n for r, row in enumerate(grid) for c, n in enumerate(row) if n}


def test_live_heatmap_counts_every_grounded_frame(client, engine):
    run_id = started_run(client)
    fake = engine.runs[-1]
    fake.on_frame(frame(run_id, 1), JPEG)
    fake.on_frame(frame(run_id, 2), JPEG)
    fake.on_frame(frame(run_id, 3, airborne=True), JPEG)
    fake.on_frame(frame(run_id, 4, court_xy=(-0.5, 1.0)), JPEG)
    # In the margin: counted at the edge, like the saved result.
    assert heat(client, run_id) == {(6, 2): 2, (2, 0): 1}


def test_heatmap_drops_withdrawn_samples_across_an_end_change(client, engine):
    run_id = started_run(client)
    fake = engine.runs[-1]
    for seq in range(1, 4):
        fake.on_frame(frame(run_id, seq), JPEG)
    # After the players swap, the wrong person is followed for a while...
    for seq in range(4, 8):
        fake.on_frame(frame(run_id, seq, court_xy=(3.0, 11.0)), JPEG)
    assert heat(client, run_id) == {(6, 2): 3, (22, 6): 4}

    # ...then the engine withdraws those samples from disk and asks for a click.
    good = [(seq / 10, 1.2, 3.4, False) for seq in range(1, 4)]
    engine.saved[run_id] = good + [(0.95, 5.0, 5.0, False)]  # saved after the frame in hand
    fake.on_frame(frame(run_id, 8, needs_identity=True), JPEG)
    fake.on_frame(frame(run_id, 9, needs_identity=True), JPEG)
    assert heat(client, run_id) == {(6, 2): 3}

    fake.on_frame(frame(run_id, 10, court_xy=(3.0, 11.0)), JPEG)
    assert heat(client, run_id) == {(6, 2): 3, (22, 6): 1}

    # Once finished, the live heatmap is exactly the saved one.
    engine.saved[run_id] = good + [(1.0, 3.0, 11.0, False), (1.1, 3.0, 11.0, True)]
    fake.emit("done")
    assert heat(client, run_id) == {(6, 2): 3, (22, 6): 1}


def test_clothing_notice_passes_through_and_survives_reload_and_restart(engine, data):
    client = TestClient(create_app(engine, data), base_url=BASE)  # no shutdown: a "crash"
    run_id = started_run(client)
    url = f"/api/runs/{run_id}/live"
    assert client.get(f"/api/runs/{run_id}").json()["clothing_too_alike"] is False

    with client.websocket_connect(url, headers=LOCAL) as socket:
        assert socket.receive_json()["clothing_too_alike"] is False
        engine.runs[-1].notice_clothing()
        assert socket.receive_json()["clothing_too_alike"] is True
    # A browser reload connects again and is told at once.
    with client.websocket_connect(url, headers=LOCAL) as socket:
        assert socket.receive_json()["clothing_too_alike"] is True

    with TestClient(create_app(engine, data), base_url=BASE) as again:
        assert again.get(f"/api/runs/{run_id}").json()["clothing_too_alike"] is True
        assert again.get("/api/runs").json()[0]["clothing_too_alike"] is True
        resumed = again.post(f"/api/runs/{run_id}/resume").json()
        assert resumed["clothing_too_alike"] is True


def test_pause_on_end_change_setting_reaches_the_engine(client, engine):
    video_id = calibrated_video(client)
    url = f"/api/videos/{video_id}/runs"
    first = client.post(url, json=run_body()).json()
    assert first["config"]["pause_on_end_change"] is True
    assert engine.runs[-1].config.pause_on_end_change is True
    client.post(f"/api/runs/{first['id']}/stop")
    second = client.post(url, json=run_body(pause_on_end_change=False)).json()
    assert second["config"]["pause_on_end_change"] is False
    assert engine.runs[-1].config.pause_on_end_change is False


def test_a_pause_by_the_user_is_told_apart_from_the_engines_own(client, engine):
    run_id = started_run(client)
    fake = engine.runs[-1]
    url = f"/api/runs/{run_id}/pause-origin"
    fake.emit("paused")  # the engine pauses itself
    assert client.get(url).json() == {"by_user": False}
    client.post(f"/api/runs/{run_id}/pause")  # pressing pause on top does not claim it
    assert client.get(url).json() == {"by_user": False}
    client.post(f"/api/runs/{run_id}/resume")
    client.post(f"/api/runs/{run_id}/pause")
    assert client.get(url).json() == {"by_user": True}
    client.post(f"/api/runs/{run_id}/resume")
    assert client.get(url).json() == {"by_user": False}


def test_correction_reaches_the_engine_and_the_heatmap_is_recounted(client, engine):
    run_id = started_run(client)
    fake = engine.runs[-1]
    for seq in range(3):
        fake.on_frame(frame(run_id, seq, court_xy=(1.0, 1.0)), JPEG)
    heat = client.get(f"/api/runs/{run_id}/heatmap").json()
    assert heat[2][2] == 3
    click = {"t": 0.2, "px": 10, "py": 20, "wrong_from": 0.0}
    assert client.post(f"/api/runs/{run_id}/identity", json=click).status_code == 200
    assert fake.clicks[-1].wrong_from == 0.0
    # The engine has withdrawn those rows by the time a later frame arrives.
    engine.saved[run_id] = []
    fake.on_frame(frame(run_id, 3, court_xy=(1.0, 1.0)), JPEG)
    assert sum(map(sum, client.get(f"/api/runs/{run_id}/heatmap").json())) == 0


def test_a_video_that_ended_early_is_reported(client, engine):
    run_id = started_run(client)
    fake = engine.runs[-1]
    assert client.get(f"/api/runs/{run_id}").json()["ended_early_at_s"] is None
    fake.on_state(fake._state("done").model_copy(update={"ended_early_at_s": 6.9}))
    assert client.get(f"/api/runs/{run_id}").json()["ended_early_at_s"] == 6.9


def test_correcting_a_stopped_run_keeps_what_follows_and_survives_restart(client, engine, data):
    run_id = started_run(client)
    engine.saved[run_id] = [(t, 1.0, 1.0, False) for t in (0.1, 0.6, 0.9, 1.4)]
    url = f"/api/runs/{run_id}/correction"
    body = {"from_s": 0.5, "to_s": 1.0}
    assert client.post(url, json=body).status_code == 409  # still in progress
    client.post(f"/api/runs/{run_id}/stop")

    result = client.post(url, json=body)
    assert result.status_code == 200
    assert [p["t"] for p in result.json()["points"]] == [0.1, 1.4]
    assert sum(map(sum, client.get(f"/api/runs/{run_id}/heatmap").json())) == 2
    assert (
        client.get(f"/api/runs/{run_id}").json()["stats"]["me_distance_m"]
        == (result.json()["distance_m"])
    )
    # A second one, with no end given, runs to the end.
    second = client.post(url, json={"from_s": 1.2})
    assert [p["t"] for p in second.json()["points"]] == [0.1]
    assert [c[1:] for c in engine.corrections] == [(0.5, 1.0), (1.2, None)]

    again = TestClient(create_app(engine, data), base_url=BASE)
    assert [p["t"] for p in again.get(f"/api/runs/{run_id}/result").json()["points"]] == [0.1]
    assert again.post(f"/api/runs/{run_id}/resume").status_code == 200
    # The engine keeps corrections itself; no made-up click is added to the run's clicks.
    assert all(c.wrong_from is None for c in engine.runs[-1].identity)


@pytest.mark.parametrize("body", [{}, {"from_s": -1}, {"from_s": 2, "to_s": 2}])
def test_correction_needs_a_real_stretch(client, engine, body):
    run_id = started_run(client)
    client.post(f"/api/runs/{run_id}/stop")
    assert client.post(f"/api/runs/{run_id}/correction", json=body).status_code in (400, 422)
    assert engine.corrections == []


def test_a_run_keeps_the_calibration_it_was_made_with(client):
    video_id = calibrated_video(client)
    used = client.get(f"/api/videos/{video_id}/calibration").json()["result"]
    run_id = client.post(f"/api/videos/{video_id}/runs", json=run_body()).json()["id"]
    client.app.state.runs.store.save_calibration(video_id, {"points": [], "result": {}})
    assert client.get(f"/api/runs/{run_id}/calibration").json() == used
    assert client.get("/api/runs/nope/calibration").status_code == 404


def killed_run(engine, data) -> str:
    """A run whose record claims 90 frames when the server dies (no shutdown)."""
    client = TestClient(create_app(engine, data), base_url=BASE)
    run_id = started_run(client)
    client.app.state.runs._find(run_id).saved_at = 0  # let the next state be written
    ahead = stats(90).model_copy(update={"total_frames": 600, "me_distance_m": 40.0})
    engine.runs[-1].on_state(engine.runs[-1]._state("running").model_copy(update={"stats": ahead}))
    record = client.app.state.runs._find(run_id).record
    assert record["state"]["stats"]["processed_frames"] == 90
    return run_id


@pytest.mark.parametrize(
    ("rows", "processed", "distance"),
    [([(0.1, 1.0, 1.0, False), (0.2, 1.0, 1.0, False)], 2, 2.5), ([], 0, 2.5), (None, 0, 0.0)],
    ids=["record ahead of disk", "no saved rows", "nothing saved at all"],
)
def test_an_interrupted_run_reports_what_is_on_disk(engine, data, rows, processed, distance):
    run_id = killed_run(engine, data)
    if rows is not None:
        engine.saved[run_id] = rows

    with TestClient(create_app(engine, data), base_url=BASE) as again:
        shown = again.get("/api/runs").json()[0]
        assert shown["status"] == "stopped"
        assert shown["stats"]["processed_frames"] == processed
        assert shown["stats"]["total_frames"] == 600
        assert shown["stats"]["me_distance_m"] == distance
    with TestClient(create_app(engine, data), base_url=BASE) as third:  # it was persisted
        assert third.get(f"/api/runs/{run_id}").json()["stats"]["processed_frames"] == processed
        assert third.post(f"/api/runs/{run_id}/resume").status_code == 200


def test_a_damaged_run_says_so_and_the_app_still_opens(engine, data, monkeypatch):
    run_id = killed_run(engine, data)

    def broken(out_dir, stats):
        raise ValueError("part file is truncated")

    monkeypatch.setattr(engine, "saved_stats", broken)
    with TestClient(create_app(engine, data), base_url=BASE) as again:
        shown = again.get(f"/api/runs/{run_id}").json()
        assert shown["status"] == "failed"
        assert "part file is truncated" in shown["error"]


def stopped_run(client) -> tuple[str, Path]:
    run_id = started_run(client)
    client.post(f"/api/runs/{run_id}/stop")
    record = client.app.state.runs._find(run_id).record
    return run_id, Path(record["video"]["path"])


@pytest.mark.parametrize("change", ["longer", "same size, other content"])
def test_continue_refuses_a_replaced_video(client, engine, change):
    run_id, path = stopped_run(client)
    data = path.read_bytes()
    path.write_bytes(data + b"x" if change == "longer" else bytes(255 - b for b in data))
    response = client.post(f"/api/runs/{run_id}/resume")
    assert response.status_code == 409
    assert "changed since this run started" in response.json()["detail"]
    assert len(engine.runs) == 1


def test_continue_accepts_the_same_content_with_a_new_time(client):
    run_id, path = stopped_run(client)
    os.utime(path, (1, 1))
    assert client.post(f"/api/runs/{run_id}/resume").status_code == 200


@pytest.mark.parametrize(("duration_change", "status"), [(0.0, 200), (5.0, 409)])
def test_continue_checks_an_old_run_without_fingerprint(client, engine, duration_change, status):
    run_id, _ = stopped_run(client)
    record = client.app.state.runs._find(run_id).record
    del record["fingerprint"]
    record["video"]["duration_s"] += duration_change
    assert client.post(f"/api/runs/{run_id}/resume").status_code == status


def read_binary(message: bytes) -> tuple[dict, bytes]:
    (length,) = struct.unpack(">I", message[:4])
    return json.loads(message[4 : 4 + length].decode("utf-8")), message[4 + length :]


def test_websocket_framing_byte_for_byte_and_reconnect(client, engine):
    run_id = started_run(client)
    fake = engine.runs[-1]
    url = f"/api/runs/{run_id}/live"
    with client.websocket_connect(url, headers=LOCAL) as socket:
        assert socket.receive_json()["status"] == "running"
        sent = frame(run_id, 7)
        fake.on_frame(sent, JPEG)
        message = socket.receive_bytes()
        header = sent.model_dump_json().encode("utf-8")
        assert message == struct.pack(">I", len(header)) + header + JPEG
        assert message == encode_frame(sent, JPEG)

    # The browser is closed: the run carries on.
    fake.on_frame(frame(run_id, 8), JPEG)
    assert client.get(f"/api/runs/{run_id}").json()["status"] == "running"

    with client.websocket_connect(url, headers=LOCAL) as socket:
        assert socket.receive_json()["status"] == "running"
        header, jpeg = read_binary(socket.receive_bytes())
        assert (header["seq"], jpeg) == (8, JPEG)
        client.post(f"/api/runs/{run_id}/pause")
        assert socket.receive_json()["status"] == "paused"
    assert not client.app.state.runs.active_run().subscribers


def test_slow_client_gets_newest_frame_and_every_state(engine, data):
    """Drive the ASGI app directly so that the client's ``send`` really does stall."""
    app = create_app(engine, data)
    run_id = started_run(TestClient(app, base_url=BASE))
    fake = engine.runs[-1]

    async def scenario() -> list[dict]:
        sent: list[dict] = []
        stalled, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def send(message: dict) -> None:
            if "bytes" in message and message["bytes"] is not None:
                stalled.set()
                await release.wait()
            sent.append(message)
            if '"done"' in (message.get("text") or ""):
                finished.set()

        inbox = [{"type": "websocket.connect"}]

        async def receive() -> dict:
            if inbox:
                return inbox.pop(0)
            await finished.wait()
            await asyncio.sleep(0.05)
            return {"type": "websocket.disconnect", "code": 1000}

        scope = {
            "type": "websocket", "path": f"/api/runs/{run_id}/live", "query_string": b"",
            "headers": [(b"host", b"127.0.0.1:8765")], "subprotocols": [], "scheme": "ws",
            "root_path": "", "server": ("127.0.0.1", 8765), "client": ("127.0.0.1", 1),
        }  # fmt: skip
        connection = asyncio.create_task(app(scope, receive, send))
        fake.on_frame(frame(run_id, 1), JPEG)
        await asyncio.wait_for(stalled.wait(), 5)

        def produce() -> None:  # the engine thread keeps going while the client is stuck
            for seq in range(2, 200):
                fake.on_frame(frame(run_id, seq), JPEG)
            fake.emit("paused")
            fake.emit("running")
            fake.on_frame(frame(run_id, 200), JPEG)
            fake.emit("done")

        producer = threading.Thread(target=produce)
        producer.start()
        producer.join(timeout=10)
        assert not producer.is_alive(), "a stalled client slowed processing"
        release.set()
        await asyncio.wait_for(connection, 10)
        return sent

    messages = asyncio.run(scenario())
    states = [json.loads(m["text"])["status"] for m in messages if m.get("text")]
    frames = [read_binary(m["bytes"])[0]["seq"] for m in messages if m.get("bytes")]
    assert states == ["running", "paused", "running", "done"]
    assert frames == [1, 200]
