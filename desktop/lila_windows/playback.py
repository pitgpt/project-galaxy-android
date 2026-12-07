"""Cancellable Windows speech playback owned by a Desktop window."""

import os
from pathlib import Path
import subprocess
import threading

from .voice import _SPEAK


class SpeechPlayback:
    def __init__(self):
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None

    def play(self, text: str) -> None:
        powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        try:
            with self._lock:
                if self._stop.is_set():
                    return
                process = self._process = subprocess.Popen(
                    [str(powershell), "-NoProfile", "-NonInteractive", "-Command", _SPEAK],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            try:
                process.communicate(text.encode("utf-8"), timeout=100)
                if process.returncode and not self._stop.is_set():
                    raise RuntimeError("Windows не смогла озвучить ответ.")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
        except (OSError, subprocess.SubprocessError):
            if not self._stop.is_set():
                raise RuntimeError("Windows не смогла озвучить ответ.") from None

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            process = self._process
            if process is not None and process.poll() is None:
                process.kill()
