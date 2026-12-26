"""Own the optional native Live2D host and its loopback scene server."""
import os
from pathlib import Path
import subprocess
import threading
from uuid import uuid4

from .avatar_overlay import position_file, read_position, write_position
from .live2d_scene import Live2DBundle, Live2DSceneServer


def avatar_root():
    return Path(os.environ["LOCALAPPDATA"]) / "LilaDesktop" / "avatar"


def host_path():
    return Path(os.environ["LOCALAPPDATA"]) / "LilaDesktop" / "avatar-host" / "LilaAvatarHost.exe"


class Live2DOverlay:
    def __init__(self, bundle, host, on_error):
        self.bundle, self.host, self.on_error = bundle, host, on_error
        self.scene = Live2DSceneServer(bundle)
        self.process = None

    @classmethod
    def configured(cls):
        return (avatar_root() / "manifest.json").is_file()

    @classmethod
    def create(cls, on_error):
        bundle = Live2DBundle.load(avatar_root())
        host = host_path()
        if not host.is_file():
            raise ValueError("Сначала собери нативный хост Live2D.")
        return cls(bundle, host, on_error)

    def toggle(self):
        if self.process is not None and self.process.poll() is None:
            self._stop_host()
            return
        self._stop_host()
        args = [str(self.host), self.scene.url]
        position = read_position(position_file())
        if position:
            args.extend(map(str, position))
        try:
            process = self.process = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError:
            self.on_error("Не удалось запустить хост Live2D.")
            return

        def read():
            ready = False
            try:
                for line in process.stdout:
                    fields = line.strip().split()
                    if fields == ["READY"]:
                        ready = True
                    elif fields[:1] == ["POSITION"] and len(fields) == 3:
                        try:
                            write_position(position_file(), (round(float(fields[1])), round(float(fields[2]))))
                        except (OSError, ValueError, OverflowError):
                            pass
                    elif fields[:1] == ["ERROR"]:
                        self.on_error("WebView2 не смог загрузить аватар.")
                if not ready and process is self.process:
                    self.on_error("Хост Live2D завершился до загрузки окна.")
            finally:
                process.stdout.close()
        threading.Thread(target=read, daemon=True).start()

    def apply_events(self, events):
        self.scene.apply_events(events)

    def set_speaking(self, speaking):
        self.scene.set_speaking(speaking)

    def local_event(self, kind, payload):
        self.apply_events([{"version": 1, "event_id": str(uuid4()), "type": kind, "payload": payload}])

    def _stop_host(self):
        process, self.process = self.process, None
        if process is not None:
            if process.stdin:
                try:
                    process.stdin.close()
                except OSError:
                    pass
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)

    def close(self):
        self._stop_host()
        self.scene.close()
