import os
from types import SimpleNamespace

import pytest
from fake_engine import JPEG, MAGIC
from fastapi.testclient import TestClient

from api import videos
from api.app import create_app
from api.videos import safe_name
from conftest import BASE


def upload(client, name: str, content: bytes):
    return client.post("/api/videos/upload", params={"name": name}, content=content)


def test_lists_demo_and_raw(client, data):
    (data / "raw" / "match.mp4").write_bytes(MAGIC)
    (data / "raw" / "notes.txt").write_bytes(MAGIC)
    (data / "raw" / "broken.mp4").write_bytes(b"nope")
    listed = {v["name"]: v for v in client.get("/api/videos").json()}
    assert set(listed) == {"demo.mp4", "match.mp4"}
    assert listed["demo.mp4"]["is_demo"] is True


def test_open_by_path_registers_without_copying_and_survives_restart(
    client, engine, data, tmp_path
):
    outside = tmp_path / "club night.mov"
    outside.write_bytes(MAGIC)
    response = client.post("/api/videos/open", json={"path": str(outside)})
    assert response.status_code == 200
    assert response.json()["path"] == str(outside.resolve())
    assert list((data / "raw").iterdir()) == []
    with TestClient(create_app(engine, data), base_url=BASE) as again:
        assert "club night.mov" in [v["name"] for v in again.get("/api/videos").json()]


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("relative.mp4", "full path"),
        ("\\\\server\\share\\a.mp4", "Network"),
        ("{tmp}/missing.mp4", "no file"),
        ("{tmp}/secret.txt", "not a video type"),
        ("{tmp}/fake.mp4", "could not be read as a video"),
    ],
)
def test_open_rejects_bad_paths(client, tmp_path, path, message):
    (tmp_path / "secret.txt").write_text("hello")
    (tmp_path / "fake.mp4").write_text("hello")
    response = client.post("/api/videos/open", json={"path": path.format(tmp=tmp_path)})
    assert response.status_code == 400
    assert message in response.json()["detail"]


def test_upload_saves_and_never_overwrites(client, data):
    first = upload(client, "match.mp4", MAGIC + b"one")
    second = upload(client, "match.mp4", MAGIC + b"two")
    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json()["name"] == "match (2).mp4"
    assert (data / "raw" / "match.mp4").read_bytes() == MAGIC + b"one"
    assert (data / "raw" / "match (2).mp4").read_bytes() == MAGIC + b"two"


def test_upload_streams_chunks_to_disk(client, data):
    chunks = [MAGIC, b"a" * 100_000, b"b" * 100_000]
    response = client.post("/api/videos/upload", params={"name": "big.mp4"}, content=iter(chunks))
    assert response.status_code == 200
    assert (data / "raw" / "big.mp4").read_bytes() == b"".join(chunks)


@pytest.mark.parametrize(("name", "content"), [("virus.exe", MAGIC), ("fake.mp4", b"MZ")])
def test_upload_rejects_non_videos_and_leaves_nothing(client, data, name, content):
    response = upload(client, name, content)
    assert response.status_code == 400
    assert list((data / "raw").iterdir()) == []


def test_upload_cannot_escape_the_folder(client, data):
    response = upload(client, "..\\..\\evil.mp4", MAGIC)
    assert response.status_code == 200
    assert (data / "raw" / "evil.mp4").is_file()
    assert not (data.parent / "evil.mp4").exists()


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("../../a b.MP4", "a b.mp4"),
        ("C:\\x\\y.mov", "y.mov"),
        (".hidden.mp4", "hidden.mp4"),
        ('a<b>:"|?*.mkv', "a_b______.mkv"),
        ("con.mp4", "_con.mp4"),
    ],
)
def test_safe_name(given, expected):
    assert safe_name(given) == expected


def test_frame_has_time_header(client):
    video_id = client.get("/api/videos").json()[0]["id"]
    response = client.get(f"/api/videos/{video_id}/frame", params={"t": 2})
    assert response.content == JPEG
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["x-frame-time"] == "2.010000"
    assert client.get(f"/api/videos/{video_id}/frame", params={"t": -1}).status_code == 400
    assert client.get("/api/videos/unknown/frame").status_code == 404


def test_validation_errors_are_readable(client):
    response = client.post("/api/videos/open", json={})
    assert response.status_code == 422
    assert response.json()["detail"].startswith("Invalid request. path:")


def test_missing_build_says_what_to_run(client):
    response = client.get("/")
    assert response.status_code == 503
    assert "npm run build" in response.text


def test_serves_the_built_page_with_a_local_only_policy(engine, data, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<title>app</title>")
    with TestClient(create_app(engine, data, dist), base_url=BASE) as client:
        response = client.get("/")
        assert response.text == "<title>app</title>"
        assert response.headers["content-security-policy"].startswith("default-src 'self'")
        assert client.get("/api/videos").status_code == 200


def test_interactive_docs_are_off(client):
    assert client.get("/docs").status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        r"\/host\share\a.mp4",
        "/\\host\\share\\a.mp4",
        r"\\?\UNC\host\share\a.mp4",
        "//?/UNC/host/share/a.mp4",
        r"\??\UNC\host\share\a.mp4",
    ],
)
def test_every_spelling_of_a_network_path_is_refused(client, path):
    response = client.post("/api/videos/open", json={"path": path})
    assert response.status_code == 400
    assert response.json()["detail"].startswith("Network locations")


@pytest.mark.skipif(os.name != "nt", reason="drive letters are Windows only")
def test_mapped_network_drive_is_refused(client, monkeypatch):
    kernel = SimpleNamespace(GetDriveTypeW=lambda root: 4 if root == "Z:\\" else 3)
    monkeypatch.setattr(videos.ctypes, "windll", SimpleNamespace(kernel32=kernel))
    response = client.post("/api/videos/open", json={"path": "Z:\\clips\\a.mp4"})
    assert response.json()["detail"].startswith("Network locations")
