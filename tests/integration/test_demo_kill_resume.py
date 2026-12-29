"""QA: kill the server process hard, continue, and score the saved rows against demo truth.

Scored here from the Parquet parts and ``truth.json``, not with ``extract.evaluate``.
Needs the demo photos in ``data/demo/assets`` (``uv run python -m extract.demo``).
"""

import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import numpy as np
import pyarrow.parquet as pq
import pytest

from extract import demo

ASSETS = Path(__file__).parents[2] / "data" / "demo" / "assets"
SERVE = (
    "import sys, uvicorn; from pathlib import Path; from api.app import create_app; "
    "from extract import engine; "
    "uvicorn.run(create_app(engine, Path(sys.argv[1])), host='127.0.0.1', port=int(sys.argv[2]))"
)
POINTS = [
    "near_left_corner",
    "near_right_corner",
    "far_left_corner",
    "far_right_corner",
    "near_centre_short",
    "far_centre_short",
]


class Server:
    def __init__(self, data: Path) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        # the base interpreter is a child of the venv launcher: the whole tree is killed
        self.process = subprocess.Popen(
            [sys.executable, "-c", SERVE, str(data), str(port)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.client = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60)
        deadline = time.monotonic() + 60
        while True:
            try:
                self.client.get("/api/videos")
                return
            except httpx.TransportError:
                assert time.monotonic() < deadline, "server did not start"
                time.sleep(0.1)

    def kill(self) -> None:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(self.process.pid)], capture_output=True
            )
        else:
            self.process.kill()
        self.process.wait(30)
        self.client.close()

    def wait(self, run_id: str, condition) -> dict:
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            state = self.client.get(f"/api/runs/{run_id}").json()
            assert state["status"] != "failed", state["error"]
            if condition(state):
                return state
            time.sleep(0.02)
        raise AssertionError(state)


@pytest.mark.slow
@pytest.mark.skipif(not ASSETS.is_dir(), reason="demo photos not downloaded")
def test_hard_kills_lose_and_duplicate_nothing(tmp_path):
    data = tmp_path / "data"
    shutil.copytree(ASSETS, data / "demo" / "assets")
    demo.generate(data / "demo")
    truth = json.loads((data / "demo" / "truth.json").read_text(encoding="utf-8"))
    server = Server(data)
    try:
        video = server.client.get("/api/videos").json()[0]
        points = [
            {"point_id": p, "px": truth["court_points"][p][0], "py": truth["court_points"][p][1]}
            for p in POINTS
        ]
        url = f"/api/videos/{video['id']}"
        body = {"points": points, "confirmed": True}
        server.client.post(f"{url}/calibration", json=body).raise_for_status()
        body = {"config": {}, "identity": truth["clicks"][0]}
        run = server.client.post(f"{url}/runs", json=body).json()["id"]

        server.wait(run, lambda s: s["stats"]["processed_frames"] >= 170)
        server.kill()  # mid-run
        server = Server(data)
        server.client.post(f"/api/runs/{run}/resume").raise_for_status()
        server.wait(run, lambda s: s["status"] == "paused")  # the end change
        server.kill()  # while waiting for a click
        server = Server(data)
        server.client.post(f"/api/runs/{run}/identity", json=truth["clicks"][1])
        server.client.post(f"/api/runs/{run}/resume").raise_for_status()
        server.wait(run, lambda s: s["status"] == "paused")
        server.client.post(f"/api/runs/{run}/identity", json=truth["clicks"][1]).raise_for_status()
        server.client.post(f"/api/runs/{run}/resume").raise_for_status()
        server.wait(run, lambda s: s["status"] == "done")
    finally:
        server.kill()

    rows = []
    for part in sorted((data / "runs" / run).glob("part-*.parquet")):
        rows += pq.read_table(part).to_pylist()
    mine = [r for r in rows if r["role"] == "me"]
    assert [r["k"] for r in mine] == list(range(400))
    right, wrong = 0, []
    for row in (r for r in mine if r["x"] is not None):
        real = truth["frames"][round(row["t"] * truth["fps"])]["me"]
        if np.hypot(row["x"] - real["x"], row["y"] - real["y"]) < 1.5:
            right += 1
        else:
            wrong.append(row["t"])
    assert wrong == []
    # the Phase 0 gate is 95% of rally frames; the demo includes a 5 s change of ends
    assert right / len(mine) > 0.9
    record = json.loads((data / "app" / "runs" / f"{run}.json").read_text(encoding="utf-8"))
    assert record["identity"][0] == truth["clicks"][0]
    assert truth["clicks"][1] in record["identity"]
