"""Small JSON files under ``data/`` so that a restart loses nothing."""

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        log.exception("Could not read %s", path)
        return default


def write_json(path: Path, value: Any) -> None:
    """Write through a temporary file so a crash never leaves half a record."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{threading.get_ident()}.tmp")
    temporary.write_text(json.dumps(value), encoding="utf-8")
    os.replace(temporary, path)


class Store:
    """Layout: ``app/`` holds the server's records, ``runs/<id>/`` belongs to the engine."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.raw_dir = data_dir / "raw"
        self.demo_dir = data_dir / "demo"
        self.app_dir = data_dir / "app"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def registered_paths(self) -> list[str]:
        return read_json(self.app_dir / "videos.json", [])

    def register_path(self, path: str) -> None:
        with self._lock:
            paths = self.registered_paths()
            if path not in paths:
                write_json(self.app_dir / "videos.json", [*paths, path])

    def calibration(self, video_id: str) -> dict | None:
        return read_json(self.app_dir / "calibrations" / f"{video_id}.json")

    def save_calibration(self, video_id: str, value: dict) -> None:
        write_json(self.app_dir / "calibrations" / f"{video_id}.json", value)

    def run_records(self) -> list[dict]:
        records = (read_json(p) for p in (self.app_dir / "runs").glob("*.json"))
        return [r for r in records if r]

    def save_run(self, record: dict) -> None:
        write_json(self.app_dir / "runs" / f"{record['id']}.json", record)

    def run_dir(self, run_id: str) -> Path:
        return self.data_dir / "runs" / run_id
