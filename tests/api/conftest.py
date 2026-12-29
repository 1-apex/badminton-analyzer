from pathlib import Path

import pytest
from fake_engine import MAGIC, FakeEngine
from fastapi.testclient import TestClient

from api.app import create_app

BASE = "http://127.0.0.1:8765"


@pytest.fixture
def engine() -> FakeEngine:
    return FakeEngine()


@pytest.fixture
def data(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    (folder / "demo").mkdir(parents=True)
    (folder / "demo" / "demo.mp4").write_bytes(MAGIC + b"demo")
    return folder


@pytest.fixture
def client(engine, data):
    with TestClient(create_app(engine, data), base_url=BASE) as test_client:
        yield test_client


def points(count: int = 4) -> list[dict]:
    return [{"point_id": f"p{i}", "px": 10.0 * i, "py": 20.0} for i in range(count)]


def run_body(**config) -> dict:
    return {"config": config, "identity": {"t": 0.5, "px": 100, "py": 200}}


def calibrated_video(client) -> str:
    video_id = client.get("/api/videos").json()[0]["id"]
    body = {"points": points(), "confirmed": True}
    assert client.post(f"/api/videos/{video_id}/calibration", json=body).status_code == 200
    return video_id


def started_run(client) -> str:
    video_id = calibrated_video(client)
    response = client.post(f"/api/videos/{video_id}/runs", json=run_body())
    assert response.status_code == 200, response.text
    return response.json()["id"]
