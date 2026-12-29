"""Person detection and Halpe26 body-with-feet pose.

This is the seam for running extraction elsewhere: anything with the :class:`PoseBackend`
shape (for example a GPU implementation) can be handed to the engine.

Models come from rtmlib (code Apache-2.0): YOLOX person detectors and RTMPose Halpe26. The
licence of the weights is not stated upstream (see DECISIONS.md), so they are for personal
use only. rtmlib downloads them on first use into its cache under the user's home directory,
never into the repository.
"""

import hashlib
import json
import logging
import time
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Protocol

import numpy as np

log = logging.getLogger(__name__)

N_KEYPOINTS = 26
CONCRETE_BACKENDS = ("onnxruntime", "openvino_cpu", "openvino_gpu")
_RTMLIB_MODE = {"fast": "lightweight", "balanced": "balanced"}
_RTMLIB_DEVICE = {
    "onnxruntime": ("onnxruntime", "cpu"),
    "openvino_cpu": ("openvino", "cpu"),
    "openvino_gpu": ("openvino", "gpu"),
}
_AGREEMENT_PX = 4.0


class PoseBackend(Protocol):
    name: str

    def detect(self, image: np.ndarray) -> np.ndarray:
        """Person boxes (N, 4) as x1, y1, x2, y2 in the pixels of ``image`` (BGR)."""

    def pose(self, image: np.ndarray, boxes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Keypoints (N, 26, 2) and scores (N, 26) for the given boxes."""


BackendFactory = Callable[[str, str, np.ndarray, Callable[[str], None]], PoseBackend]


class RtmlibBackend:
    def __init__(self, model: str, backend: str) -> None:
        from rtmlib import YOLOX, BodyWithFeet, RTMPose

        spec = BodyWithFeet.MODE[_RTMLIB_MODE[model]]
        runtime, device = _RTMLIB_DEVICE[backend]
        self.name = backend
        self._det = YOLOX(
            spec["det"], model_input_size=spec["det_input_size"], backend=runtime, device=device
        )
        self._pose = RTMPose(
            spec["pose"], model_input_size=spec["pose_input_size"], backend=runtime, device=device
        )

    def detect(self, image: np.ndarray) -> np.ndarray:
        return np.asarray(self._det(image), dtype=float).reshape(-1, 4)

    def pose(self, image: np.ndarray, boxes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        # rtmlib treats an empty box list as "the whole image is one person"
        if len(boxes) == 0:
            return np.empty((0, N_KEYPOINTS, 2)), np.empty((0, N_KEYPOINTS))
        keypoints, scores = self._pose(image, bboxes=list(boxes))
        return np.asarray(keypoints, dtype=float), np.asarray(scores, dtype=float)


def _time_backend(
    backend: PoseBackend, image: np.ndarray, repeats: int = 4
) -> tuple[float, np.ndarray | None]:
    """Seconds for one detection plus two poses, and keypoints for agreement checking."""
    h, w = image.shape[:2]
    boxes = backend.detect(image)
    people = len(boxes) > 0
    used = boxes[:2] if people else np.array([[w * 0.4, h * 0.2, w * 0.6, h * 0.9]])
    if len(used) == 1:
        used = np.vstack([used, used])
    keypoints, _ = backend.pose(image, used)
    times = []
    for _ in range(repeats):
        start = time.perf_counter()
        backend.detect(image)
        backend.pose(image, used)
        times.append(time.perf_counter() - start)
    return float(np.median(times)) if times else 0.0, keypoints if people else None


def checkpoint_path(url: str) -> Path:
    """Where rtmlib keeps the model downloaded from ``url``."""
    from rtmlib.tools.file import _get_rtmhub_dir

    name = url.rsplit("/", 1)[-1].split(".")[0]
    return Path(_get_rtmhub_dir()) / "checkpoints" / f"{name}.onnx"


def _model_urls(model: str) -> list[str]:
    from rtmlib import BodyWithFeet

    spec = BodyWithFeet.MODE[_RTMLIB_MODE[model]]
    return [spec["det"], spec["pose"]]


def models_missing(model: str) -> bool:
    return not all(checkpoint_path(url).is_file() for url in _model_urls(model))


def _devices() -> dict[str, str]:
    from openvino import Core

    core = Core()
    return {d: str(core.get_property(d, "FULL_DEVICE_NAME")) for d in core.available_devices}


def setup_key(model: str) -> str:
    """Changes when anything that could change which backend is fastest changes."""
    facts = {
        "packages": {name: version(name) for name in ("rtmlib", "onnxruntime", "openvino")},
        "devices": _devices(),
        "models": _model_urls(model),
    }
    return hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()[:16]


def choice_file() -> Path:
    """The remembered backend choices, beside rtmlib's weights cache and outside the repo."""
    from rtmlib.tools.file import _get_rtmhub_dir

    return Path(_get_rtmhub_dir()).parent / "backend_choice.json"


def _read_choices() -> dict:
    try:
        choices = json.loads(choice_file().read_text(encoding="utf-8"))
        return choices if isinstance(choices, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.warning("the saved backend choice is unreadable; measuring again", exc_info=True)
        return {}


def _remember(model: str, backend: str | None) -> None:
    """Save the measured choice for ``model``, or forget it when ``backend`` is None."""
    choices = _read_choices()
    if backend is None:
        choices.pop(model, None)
    else:
        choices[model] = {"key": setup_key(model), "backend": backend}
    try:
        path = choice_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(choices, indent=2), encoding="utf-8")
    except OSError:
        log.warning("could not save the backend choice", exc_info=True)


def device_words(backend: str) -> str:
    if backend == "openvino_gpu":
        intel = "Intel" in _devices().get("GPU", "")
        return "Intel graphics" if intel else "the graphics chip"
    engine = "OpenVINO" if backend == "openvino_cpu" else "ONNX Runtime"
    return f"the processor ({engine})"


class _Remembered:
    """A backend chosen by ``auto``: if it fails while running, the choice is measured again."""

    def __init__(self, backend: PoseBackend, model: str) -> None:
        self.name, self._backend, self._model = backend.name, backend, model

    def _call(self, method: str, *args):
        try:
            return getattr(self._backend, method)(*args)
        except Exception:
            _remember(self._model, None)
            raise

    def detect(self, image: np.ndarray) -> np.ndarray:
        return self._call("detect", image)

    def pose(self, image: np.ndarray, boxes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return self._call("pose", image, boxes)


def _announce(notify: Callable[[str], None], model: str, doing: str) -> None:
    if models_missing(model):
        notify("Downloading the pose model (first use only)")
    else:
        notify(doing)


def create_backend(
    model: str, backend: str, sample: np.ndarray, notify: Callable[[str], None]
) -> PoseBackend:
    """Load ``backend``. With ``auto``, use the remembered fastest one for this machine, or
    time each on ``sample``.

    An explicitly requested backend that fails raises. In ``auto``, a backend that fails or
    disagrees with onnxruntime is dropped and named in the final message.
    """
    if backend != "auto":
        _announce(notify, model, f"Loading the pose model on {device_words(backend)}")
        chosen = RtmlibBackend(model, backend)
        notify(f"Using {device_words(backend)}")
        return chosen

    saved = _read_choices().get(model)
    if saved and saved.get("key") == setup_key(model) and saved.get("backend") in CONCRETE_BACKENDS:
        name = saved["backend"]
        _announce(notify, model, f"Loading the pose model on {device_words(name)}")
        try:
            candidate = RtmlibBackend(model, name)
            _time_backend(candidate, sample, repeats=0)  # proves that it still runs
        except Exception:
            log.warning("remembered backend %s no longer works", name, exc_info=True)
            _remember(model, None)
            notify("The last choice no longer works; finding another way to run the model")
        else:
            notify(f"Using {device_words(name)}")
            return _Remembered(candidate, model)

    loaded: list[tuple[float, PoseBackend]] = []
    skipped: list[str] = []
    reference: np.ndarray | None = None
    for name in CONCRETE_BACKENDS:
        _announce(
            notify,
            model,
            f"Finding the fastest way to run the pose model (only needed once): "
            f"trying {device_words(name)}",
        )
        try:
            candidate = RtmlibBackend(model, name)
            seconds, keypoints = _time_backend(candidate, sample)
        except Exception as error:
            # the details can hold file paths, so they go to the log only
            log.warning("backend %s is not usable", name, exc_info=True)
            skipped.append(f"{device_words(name)} failed ({type(error).__name__})")
            continue
        if name == "onnxruntime":
            reference = keypoints
        elif reference is not None:
            if keypoints is None or keypoints.shape != reference.shape:
                skipped.append(f"{device_words(name)} saw different people")
                continue
            difference = float(np.median(np.linalg.norm(keypoints - reference, axis=2)))
            if difference > _AGREEMENT_PX:
                skipped.append(f"{device_words(name)} was {difference:.0f} px off")
                continue
        loaded.append((seconds, candidate))
    if not loaded:
        raise RuntimeError("No way to run the pose model works: " + "; ".join(skipped))
    loaded.sort(key=lambda item: item[0])
    best = loaded[0][1]
    _remember(model, best.name)
    message = f"Using {device_words(best.name)}, the fastest here"
    if skipped:
        message += ". Not used: " + "; ".join(skipped)
    notify(message)
    return _Remembered(best, model)
