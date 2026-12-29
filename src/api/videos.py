"""The video library: ``data/raw``, ``data/demo`` and files registered by path."""

import ctypes
import hashlib
import logging
import os
import re
import threading
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from api.store import Store
from schemas.live import VideoInfo

log = logging.getLogger(__name__)

EXTENSIONS = {
    ".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".ts", ".mts", ".m2ts", ".3gp",
}  # fmt: skip
_CHUNK = 64 * 1024
_DRIVE_REMOTE = 4  # GetDriveTypeW
_NETWORK = "Network locations are not supported. Copy the file here."
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)$", re.IGNORECASE)


def safe_name(name: str) -> str:
    """A plain file name that stays inside the folder it is written to."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    base = re.sub(r'[<>:"|?*\x00-\x1f]', "_", base).strip().lstrip(".").rstrip(". ")
    stem, suffix = os.path.splitext(base)
    if not stem:
        raise HTTPException(400, "The file needs a name.")
    if suffix.lower() not in EXTENSIONS:
        raise HTTPException(400, _wrong_type(suffix))
    if _RESERVED.match(stem.split(".")[0]):
        stem = f"_{stem}"
    return f"{stem[:120]}{suffix.lower()}"


def _wrong_type(suffix: str) -> str:
    allowed = ", ".join(sorted(EXTENSIONS))
    return f"{suffix or 'A file without an extension'} is not a video type. Use one of: {allowed}."


def fingerprint(path: Path) -> dict[str, int | str]:
    """Cheap identity of a file's content: its size and three chunks, never the whole file."""
    stat = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for offset in (0, max(stat.st_size // 2, 0), max(stat.st_size - _CHUNK, 0)):
            handle.seek(offset)
            digest.update(handle.read(_CHUNK))
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "sha256": digest.hexdigest()}


def _is_network(text: str) -> bool:
    """True for any spelling of a network or device path, and for mapped network drives."""
    # Windows accepts either slash anywhere, so normalise before looking.
    path = text.replace("/", "\\")
    if path.startswith(("\\\\", "\\??\\")):
        return True
    if os.name == "nt" and path[1:2] == ":":
        return ctypes.windll.kernel32.GetDriveTypeW(f"{path[:2]}\\") == _DRIVE_REMOTE
    return False


class VideoLibrary:
    def __init__(self, engine: Any, store: Store) -> None:
        self.engine = engine
        self.store = store
        self._cache: dict[str, tuple[tuple[int, int], VideoInfo]] = {}
        self._lock = threading.Lock()

    def probe(self, path: Path) -> VideoInfo:
        """Probe with the engine, remembering the answer until the file changes."""
        stat = path.stat()
        key = (stat.st_mtime_ns, stat.st_size)
        with self._lock:
            cached = self._cache.get(str(path))
        if cached and cached[0] == key:
            return cached[1]
        info = self.engine.probe(path)
        with self._lock:
            self._cache[str(path)] = (key, info)
        return info

    def _checked(self, path: Path) -> VideoInfo:
        try:
            info = self.probe(path)
        except Exception as error:
            log.warning("Probe failed for %s", path, exc_info=True)
            raise HTTPException(400, f"That file could not be read as a video: {error}") from error
        if info.duration_s <= 0:
            raise HTTPException(400, "That file has no playable video in it.")
        return info

    def list(self) -> list[VideoInfo]:
        paths: list[Path] = []
        for folder in (self.store.demo_dir, self.store.raw_dir):
            if folder.is_dir():
                paths += sorted(
                    p for p in folder.iterdir()
                    if p.is_file() and p.suffix.lower() in EXTENSIONS and not p.name.startswith(".")
                )  # fmt: skip
        paths += [Path(p) for p in self.store.registered_paths()]
        found: dict[str, VideoInfo] = {}
        for path in paths:
            if not path.is_file():
                continue
            try:
                info = self._checked(path.resolve())
            except HTTPException as error:
                log.warning("Not listing %s: %s", path, error.detail)
                continue
            found.setdefault(info.id, info)
        return list(found.values())

    def get(self, video_id: str) -> VideoInfo:
        for info in self.list():
            if info.id == video_id:
                return info
        raise HTTPException(404, "That video is no longer available. Open it again.")

    def open_path(self, text: str) -> VideoInfo:
        # Network shares are refused: video stays on this machine.
        if _is_network(text):
            raise HTTPException(400, _NETWORK)
        path = Path(text)
        if not path.is_absolute():
            raise HTTPException(400, "Give the full path, starting with the drive letter.")
        if not path.is_file():
            raise HTTPException(400, f"There is no file at {text}.")
        if path.suffix.lower() not in EXTENSIONS:
            raise HTTPException(400, _wrong_type(path.suffix))
        # A link on a local drive can still lead to a share.
        if _is_network(str(path.resolve())):
            raise HTTPException(400, _NETWORK)
        info = self._checked(path.resolve())
        self.store.register_path(str(path.resolve()))
        return info

    async def upload(self, name: str, body: AsyncIterator[bytes]) -> VideoInfo:
        """Stream the request body to ``data/raw``. Nothing is overwritten."""
        clean = safe_name(name)
        temporary = self.store.raw_dir / f".upload-{uuid.uuid4().hex}{Path(clean).suffix}"
        try:
            with temporary.open("xb") as handle:
                async for chunk in body:
                    if chunk:
                        await run_in_threadpool(handle.write, chunk)
            await run_in_threadpool(self._checked, temporary)
            final = await run_in_threadpool(self._move_into_place, temporary, clean)
        finally:
            temporary.unlink(missing_ok=True)
            with self._lock:
                self._cache.pop(str(temporary), None)
        return await run_in_threadpool(self._checked, final.resolve())

    def _move_into_place(self, temporary: Path, name: str) -> Path:
        stem, suffix = os.path.splitext(name)
        number = 1
        while True:
            target = self.store.raw_dir / (name if number == 1 else f"{stem} ({number}){suffix}")
            if not target.exists():
                try:
                    # On Windows, rename refuses to replace an existing file.
                    os.rename(temporary, target)
                    return target
                except FileExistsError:
                    pass
            number += 1
