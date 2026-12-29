"""The native "open file" dialog, shown on this computer by a short-lived child process.

tkinter wants to own a main thread, so it never runs inside the server process.
"""

import json
import logging
import subprocess
import sys
import threading

from fastapi import HTTPException

from api.videos import EXTENSIONS

log = logging.getLogger(__name__)

TIMEOUT_S = 600
NO_TKINTER = (
    "The file window is not available in this Python installation. Paste the file path instead."
)

# Prints one line of ASCII JSON: {"path": "..."} ("" when cancelled) or {"missing": true}.
CHILD = """
import json, sys
try:
    import tkinter
    from tkinter import filedialog
except ImportError:
    print(json.dumps({"missing": True}))
    sys.exit(0)
root = tkinter.Tk()
root.withdraw()
root.attributes("-topmost", True)
root.update()
path = filedialog.askopenfilename(
    parent=root,
    title="Open a video",
    filetypes=[("Video files", sys.argv[1]), ("All files", "*.*")],
)
root.destroy()
print(json.dumps({"path": path or ""}))
"""


class FileDialog:
    """At most one dialog at a time."""

    def __init__(self) -> None:
        self._open = threading.Lock()
        self._process: subprocess.Popen | None = None

    def command(self) -> list[str]:
        patterns = " ".join(f"*{suffix}" for suffix in sorted(EXTENSIONS))
        return [sys.executable, "-I", "-c", CHILD, patterns]

    def choose(self) -> str | None:
        """The chosen path, or None when the dialog was cancelled. Blocks while it is open."""
        if not self._open.acquire(blocking=False):
            raise HTTPException(409, "A file window is already open. Look for it on the taskbar.")
        try:
            self._process = subprocess.Popen(
                self.command(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                out, err = self._process.communicate(timeout=TIMEOUT_S)
            except subprocess.TimeoutExpired as error:
                self._process.kill()
                self._process.communicate()
                raise HTTPException(
                    408, "The file window was left open too long and was closed."
                ) from error
            try:
                answer = json.loads(out)
            except ValueError as error:
                log.error("File dialog failed: %s", err.decode(errors="replace"))
                raise HTTPException(
                    500, "The file window could not be shown. Paste the file path instead."
                ) from error
            if answer.get("missing"):
                raise HTTPException(501, NO_TKINTER)
            return answer["path"] or None
        finally:
            self._process = None
            self._open.release()

    def close(self) -> None:
        """Close an open dialog so that the server can exit."""
        process = self._process
        if process is not None:
            process.kill()
