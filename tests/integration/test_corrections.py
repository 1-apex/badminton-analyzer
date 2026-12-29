"""QA: "that was not me" on saved runs, through the API and the real engine."""

import time
from functools import partial
from types import SimpleNamespace

import pytest
from fakes import CALIB_IDS, FakeBackend, clicks_for, two_players, write_video
from fastapi.testclient import TestClient
from test_engine import click

from api.app import create_app
from extract import engine
from extract.store import read_rows

BASE = "http://127.0.0.1:8765"
NAMES = ["probe", "read_frame", "court_points", "calibrate", "load_result", "apply_correction"]


def make_client(data):
    wired = SimpleNamespace(**{n: getattr(engine, n) for n in NAMES})
    wired.saved_stats = getattr(engine, "saved_stats", None)
    backend = FakeBackend(two_players, on_frame=lambda n: time.sleep(0.01))
    wired.LiveRun = partial(engine.LiveRun, backend_factory=backend.factory)
    return TestClient(create_app(wired, data), base_url=BASE)


def wait(client, run_id, condition):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = client.get(f"/api/runs/{run_id}").json()
        if condition(state):
            return state
        time.sleep(0.02)
    raise AssertionError(state)


def start(client, tmp_path):
    path = write_video(tmp_path / "v.mkv", [i / 30 for i in range(360)])
    video = client.post("/api/videos/open", json={"path": str(path)}).json()
    body = {"points": [p.model_dump() for p in clicks_for(CALIB_IDS)], "confirmed": True}
    client.post(f"/api/videos/{video['id']}/calibration", json=body).raise_for_status()
    body = {"config": {}, "identity": click(0, 3.05, 3.0).model_dump()}
    return client.post(f"/api/videos/{video['id']}/runs", json=body).json()["id"]


def gaps_k(data, run_id):
    rows = read_rows(data / "runs" / run_id)
    return [r["k"] for r in rows if r["role"] == "me" and r["x"] is None]


def agree(client, run_id):
    result = client.get(f"/api/runs/{run_id}/result").json()
    stats = client.get(f"/api/runs/{run_id}").json()["stats"]
    heat = client.get(f"/api/runs/{run_id}/heatmap").json()
    assert stats["me_tracked_pct"] == pytest.approx(result["tracked_pct"])
    assert stats["me_distance_m"] == pytest.approx(result["distance_m"])
    assert heat == result["heatmap"]
    assert sum(map(sum, heat)) == sum(not p["airborne"] for p in result["points"])
    return result


def correct(client, run_id, from_s, to_s):
    return client.post(f"/api/runs/{run_id}/correction", json={"from_s": from_s, "to_s": to_s})


def test_intervals_overlap_keep_later_rows_and_survive_a_restart(tmp_path):
    data = tmp_path / "data"
    with make_client(data) as client:
        run_id = start(client, tmp_path)
        wait(client, run_id, lambda s: s["status"] == "done")
        assert gaps_k(data, run_id) == []
        assert correct(client, run_id, 2.0, 4.0).status_code == 200
        assert gaps_k(data, run_id) == list(range(20, 41))  # both ends included
        assert correct(client, run_id, 3.0, 6.0).status_code == 200
        assert gaps_k(data, run_id) == list(range(20, 61))
        assert correct(client, run_id, 11.0, None).status_code == 200
        assert gaps_k(data, run_id) == [*range(20, 61), *range(110, 120)]
        assert correct(client, run_id, 5.0, 1.0).status_code in (400, 422)
        assert correct(client, run_id, -1.0, None).status_code in (400, 422)
        before = agree(client, run_id)
    with make_client(data) as client:
        assert agree(client, run_id) == before


def test_a_stopped_run_corrected_to_its_end_asks_before_labelling_again(tmp_path):
    data = tmp_path / "data"
    with make_client(data) as client:
        run_id = start(client, tmp_path)
        wait(client, run_id, lambda s: s["stats"]["processed_frames"] >= 30)
        assert correct(client, run_id, 0.0, None).status_code == 409  # still running
        client.post(f"/api/runs/{run_id}/stop")
        wait(client, run_id, lambda s: s["status"] == "stopped")
        assert correct(client, run_id, 1.0, None).status_code == 200
        agree(client, run_id)
    with make_client(data) as client:
        client.post(f"/api/runs/{run_id}/resume").raise_for_status()
        wait(client, run_id, lambda s: s["status"] in ("paused", "done"))
        assert client.get(f"/api/runs/{run_id}").json()["status"] == "paused"
        client.post(f"/api/runs/{run_id}/resume")  # carry on without clicking
        wait(client, run_id, lambda s: s["status"] == "done")
        result = agree(client, run_id)
        assert [p["t"] for p in result["points"] if p["t"] >= 1.0] == []
        assert len(result["points"]) == 10
