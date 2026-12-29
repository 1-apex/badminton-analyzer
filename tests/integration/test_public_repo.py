"""QA: nothing private would reach the public repository."""

import re
import subprocess
from pathlib import Path

from api.videos import EXTENSIONS

ROOT = Path(__file__).parents[2]
BANNED_SUFFIXES = EXTENSIONS - {".ts"} | {
    ".onnx", ".bin", ".pt", ".pth", ".parquet", ".jpg", ".jpeg", ".png",
}  # fmt: skip
HOME_PATH = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+\w|/c/Users/\w", re.IGNORECASE)


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def _publishable() -> list[str]:
    listed = _git("ls-files", "-co", "--exclude-standard", "-z")
    assert listed.returncode == 0, listed.stderr
    return [name for name in listed.stdout.split("\0") if name]


def test_no_video_weights_images_or_data_would_be_committed():
    bad = [
        name
        for name in _publishable()
        if name.startswith("data/")
        # .ts here is TypeScript, not an MPEG transport stream
        or Path(name).suffix.lower() in BANNED_SUFFIXES
    ]
    assert bad == []


def test_no_personal_home_paths():
    found = []
    for name in _publishable():
        text = (ROOT / name).read_text(encoding="utf-8", errors="ignore")
        found += [f"{name}:{i}" for i, line in enumerate(text.splitlines(), 1)
                  if HOME_PATH.search(line)]  # fmt: skip
    assert found == []


def test_every_accepted_video_type_is_ignored_by_git():
    missed = [
        suffix
        for suffix in sorted(EXTENSIONS - {".ts"})
        if _git("check-ignore", "-q", "--no-index", f"clip{suffix}").returncode != 0
    ]
    assert missed == []
