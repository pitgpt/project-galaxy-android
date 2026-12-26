"""Windows overlay proof for A0. The drawing is a shell diagnostic, not a Live2D asset."""
import ctypes
from ctypes import wintypes
import json
import math
import os
from pathlib import Path
import tempfile
import time
import tkinter as tk
from uuid import uuid4

from .avatar import AvatarEngine, EMOTIONS


def clamp_position(x, y, width, height, bounds):
    left, top, right, bottom = bounds
    return (max(left, min(x, max(left, right - width))),
            max(top, min(y, max(top, bottom - height))))


def position_file():
    return Path(os.environ["LOCALAPPDATA"]) / "LilaDesktop" / "overlay-position.json"


def read_position(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list) and len(data) == 2 and all(type(v) is int for v in data):
            return tuple(data)
    except (OSError, ValueError):
        pass
    return None


def write_position(path, point):
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            name = file.name
            json.dump(point, file)
        os.replace(name, path)
        name = None
    finally:
        if name is not None:
            Path(name).unlink(missing_ok=True)


class AvatarOverlay:
    width, height = 260, 340

    def __init__(self, root):
        self.root = root
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        self.window.attributes("-transparentcolor", "#01fe02")
        self.window.geometry(f"{self.width}x{self.height}")
        self.canvas = tk.Canvas(self.window, width=self.width, height=self.height,
                                background="#01fe02", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.engine = AvatarEngine(poses=frozenset({"portrait", "tilt"}),
                                   motions=frozenset({"idle", "walk", "pose"}))
        self.engine.state = self.engine.state.__class__(pose_id="portrait")
        self.visible = False
        self.timer = None
        self.drag = None
        self.point = read_position(position_file())
        self.started = time.monotonic()
        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<ButtonRelease-1>", self._drag_end)
        self.canvas.bind("<Button-3>", self._menu)

    def _bounds(self):
        # Virtual desktop coordinates include monitors to the left of the primary.
        user = ctypes.windll.user32
        x, y = user.GetSystemMetrics(76), user.GetSystemMetrics(77)
        return x, y, x + user.GetSystemMetrics(78), y + user.GetSystemMetrics(79)

    def _move(self, x, y):
        self.window.update_idletasks()
        user = ctypes.windll.user32
        user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user.GetAncestor.restype = wintypes.HWND
        hwnd = user.GetAncestor(self.window.winfo_id(), 2)
        user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user.SetWindowPos(hwnd, None, x, y, 0, 0, 0x0015)  # NOSIZE | NOZORDER | NOACTIVATE
        self.point = (x, y)

    def show(self):
        if self.visible:
            return
        left, top, right, bottom = self._bounds()
        x, y = self.point or (right - self.width - 30, bottom - self.height - 70)
        x, y = clamp_position(x, y, self.width, self.height, (left, top, right, bottom))
        self.window.deiconify()
        self._move(x, y)
        self.visible = True
        self._tick()

    def hide(self):
        self.visible = False
        if self.timer is not None:
            self.window.after_cancel(self.timer)
            self.timer = None
        self.window.withdraw()

    def toggle(self):
        self.hide() if self.visible else self.show()

    def close(self):
        if self.timer is not None:
            self.window.after_cancel(self.timer)
            self.timer = None
        self.visible = False
        self.window.destroy()

    def apply_events(self, events):
        if not isinstance(events, list):
            return
        for event in events[:128]:
            self.engine.apply_core_event(event)

    def local_event(self, kind, payload):
        self._local_event(kind, payload)

    def _local_event(self, kind, payload):
        self.engine.apply_core_event({"version": 1, "event_id": str(uuid4()),
                                      "type": kind, "payload": payload})

    def _menu(self, event):
        menu = tk.Menu(self.window, tearoff=False)
        emotions = tk.Menu(menu, tearoff=False)
        for emotion in sorted(EMOTIONS):
            emotions.add_command(label=emotion, command=lambda e=emotion: self._local_event(
                "avatar.emotion", {"emotion": e, "intensity": 0.8}))
        menu.add_cascade(label="Выражение", menu=emotions)
        motions = tk.Menu(menu, tearoff=False)
        for motion in ("idle", "walk", "pose"):
            motions.add_command(label=motion, command=lambda m=motion: self._local_event(
                "avatar.action", {"action": "motion.set", "parameters": {"motion": m}}))
        menu.add_cascade(label="Движение", menu=motions)
        poses = tk.Menu(menu, tearoff=False)
        for pose in ("portrait", "tilt"):
            poses.add_command(label=pose, command=lambda p=pose: self._local_event(
                "avatar.action", {"action": "pose.set", "parameters": {"pose_id": p}}))
        menu.add_cascade(label="Поза", menu=poses)
        menu.add_command(label="Скрыть", command=self.hide)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _drag_start(self, event):
        self.drag = (event.x_root, event.y_root, *(self.point or (0, 0)))

    def _drag_move(self, event):
        if self.drag:
            px, py, x, y = self.drag
            self._move(*clamp_position(x + event.x_root - px, y + event.y_root - py,
                                      self.width, self.height, self._bounds()))

    def _drag_end(self, _event):
        if self.drag and self.point:
            try:
                write_position(position_file(), self.point)
            except OSError:
                pass
        self.drag = None

    def _tick(self):
        if not self.visible:
            return
        state = self.engine.state
        t = time.monotonic() - self.started
        bob = math.sin(t * (6 if state.motion == "walk" else 2)) * (4 if state.motion == "walk" else 2)
        tilt = 8 if state.pose_id == "tilt" or state.motion == "pose" else 0
        c = self.canvas
        c.delete("all")
        c.create_polygon(42,285, 53,135, 62+tilt,57, 91+tilt,25, 137+tilt,18,
                         182+tilt,40, 202,102, 222,284, fill="#c4d2e5", outline="#e9f2ff", smooth=True)
        c.create_polygon(28,315, 46,266, 91,239, 111,225, 153,225, 178,243, 214,269,
                         234,315, 180,330, 76,330, fill="#273c62", outline="#e0b967", width=2, smooth=True)
        c.create_polygon(109,196, 151,196, 157,241, 130,258, 104,240, fill="#e5bba9", smooth=True)
        c.create_oval(79+tilt,54, 180+tilt,216, fill="#efcabb", outline="#a9807b", width=2)
        c.create_polygon(67+tilt,130, 73+tilt,55, 106+tilt,31, 159+tilt,36, 185+tilt,67,
                         183+tilt,125, 163+tilt,82, 146+tilt,70, 124+tilt,93, 92+tilt,105,
                         79+tilt,160, fill="#dbe5f4", outline="#f4f7ff", smooth=True)
        blink = (t % 4.5) < 0.14
        for x in (100+tilt, 150+tilt):
            if blink:
                c.create_line(x-9,133,x+9,133,fill="#33476a",width=3)
            else:
                c.create_oval(x-10,126,x+10,140,fill="#f8f6f5",outline="#53627a")
                c.create_oval(x-5,127,x+5,139,fill="#3295df",outline="#264e90")
        smile = state.emotion in ("happy", "playful", "affectionate")
        c.create_line(117+tilt,177,130+tilt,182 if smile else 177,143+tilt,177,
                      fill="#945c64",width=2,smooth=True)
        c.create_line(101,245,130,272,159,245,fill="#e8bf72",width=3,smooth=True)
        c.create_oval(124,267,136,281,fill="#ffdf91",outline="#b78846")
        c.move("all", 0, bob)
        self.timer = self.window.after(33, self._tick)
