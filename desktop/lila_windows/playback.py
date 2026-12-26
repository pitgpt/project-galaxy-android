"""Cancellable Windows speech playback owned by a Desktop window."""

import os
from pathlib import Path
import subprocess
import threading

from .speech_settings import SpeechOptions, _SPEAK_CONFIGURED, powershell_path, speech_environment


class SpeechPlayback:
    def __init__(self, options: SpeechOptions | None = None):
        self.options = options or SpeechOptions()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None

    def play(self, text: str) -> None:
        powershell = powershell_path()
        try:
            with self._lock:
                if self._stop.is_set():
                    return
                process = self._process = subprocess.Popen(
                    [str(powershell), "-NoProfile", "-NonInteractive", "-Command", _SPEAK_CONFIGURED],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW, env=speech_environment(self.options),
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
