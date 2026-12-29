"""Choosing and remembering the backend, with stand-ins for the models."""

import numpy as np
import pytest

from extract import pose

SAMPLE = np.zeros((100, 100, 3), np.uint8)


class Models:
    """Stands in for RtmlibBackend; records what was loaded."""

    loaded: list[str] = []
    broken: set[str] = set()
    fail_later = False

    def __init__(self, model, backend):
        if backend in self.broken:
            raise RuntimeError(f"cannot open C:/somewhere/{backend}.onnx")
        self.loaded.append(backend)
        self.name = backend

    def detect(self, image):
        if self.fail_later:
            raise RuntimeError("device lost")
        return np.array([[10.0, 10, 50, 90]])

    def pose(self, image, boxes):
        return np.zeros((len(boxes), 26, 2)), np.ones((len(boxes), 26))


@pytest.fixture
def setup(tmp_path, monkeypatch):
    Models.loaded, Models.broken, Models.fail_later = [], set(), False
    versions = {"openvino": "1"}
    monkeypatch.setattr(pose, "RtmlibBackend", Models)
    monkeypatch.setattr(pose, "choice_file", lambda: tmp_path / "choice.json")
    monkeypatch.setattr(pose, "models_missing", lambda model: False)
    monkeypatch.setattr(pose, "version", lambda name: versions.get(name, "0"))
    monkeypatch.setattr(pose, "_devices", lambda: {"CPU": "a CPU", "GPU": "Intel(R) graphics"})
    return versions


def start(backend="auto", model="fast"):
    messages = []
    Models.loaded = []
    made = pose.create_backend(model, backend, SAMPLE, messages.append)
    return made, list(Models.loaded), messages


def test_the_measured_choice_is_remembered_until_something_changes(setup):
    first, loaded, messages = start()
    assert loaded == list(pose.CONCRETE_BACKENDS)
    assert any("only needed once" in m for m in messages)
    again, loaded, messages = start()
    assert loaded == [first.name] and again.name == first.name
    assert not any("once" in m or "ownload" in m for m in messages)
    assert len(start(model="balanced")[1]) == 3  # kept per model
    setup["openvino"] = "2"
    assert len(start()[1]) == 3


def test_a_remembered_backend_that_fails_is_measured_again(setup):
    first = start()[0]
    Models.broken = {first.name}
    second, loaded, messages = start()
    assert second.name != first.name and len(loaded) == 2
    assert "failed (RuntimeError)" in messages[-1]
    assert not any("somewhere" in m for m in messages)  # no file paths shown
    Models.fail_later = True
    with pytest.raises(RuntimeError):
        second.detect(SAMPLE)
    Models.fail_later, Models.broken = False, set()
    assert len(start()[1]) == 3


def test_download_is_mentioned_only_when_files_are_missing(setup, monkeypatch):
    assert start("openvino_gpu")[2][0] == "Loading the pose model on Intel graphics"
    monkeypatch.setattr(pose, "models_missing", lambda model: True)
    assert start("openvino_gpu")[2][0] == "Downloading the pose model (first use only)"


def test_an_explicit_backend_is_not_remembered(setup):
    start("openvino_cpu")
    assert len(start()[1]) == 3
