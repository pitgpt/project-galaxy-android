"""Local M01 selection owner. No discovery, report cache or Core transport.

The configured root, installed producer and interpreter are trusted deployment
inputs. Only a local operator's explicit relative directory selection is used.
Metadata checks do not prove ACLs, quiescence or atomic filesystem identity.
"""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import re
import stat
import threading

ROOT_ENV = "LILA_M01_TRUSTED_ROOT"
_CONTRACT = "M01-report-cli-v1"
_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", re.ASCII)
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}


def _segment(value):
    return (_SEGMENT.fullmatch(value) is not None and not value.endswith(".")
            and value.split(".")[0].upper() not in _RESERVED)


def _directory(path):
    info = path.lstat()  # never resolve or follow links/reparse points
    if (not stat.S_ISDIR(info.st_mode) or not info.st_ino or
            getattr(info, "st_file_attributes", 0) &
            getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
        raise ValueError("untrusted directory")
    return info


def _trusted_root(value):
    if (type(value) is not str or not 1 <= len(value) <= 4096 or
            "\x00" in value or value.startswith(("//", "\\\\")) or
            any(0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise ValueError("invalid root")
    root = Path(value)
    if not root.is_absolute() or root == Path(root.anchor) or ".." in root.parts:
        raise ValueError("invalid root")
    if os.name == "nt":
        if (not re.fullmatch(r"[A-Za-z]:", root.drive) or
                any(not _segment(p) for p in root.parts[1:]) or
                ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root.anchor)) != 3):
            raise ValueError("not a fixed local drive")
    for parent in reversed(root.parents):
        _directory(parent)
    info = _directory(root)
    if os.path.ismount(root):
        raise ValueError("root is a mount point")
    return root, (info.st_dev, info.st_ino)


def _selected(root, identity, relative):
    if type(relative) is not str or not 1 <= len(relative) <= 4096:
        raise ValueError("invalid selection")
    parts = relative.split("/")
    if len(parts) > 32 or any(not _segment(p) for p in parts):
        raise ValueError("invalid selection")
    # Revalidate the provisioned root without scanning any siblings or payload.
    checked, current = _trusted_root(str(root))
    if checked != root or current != identity:
        raise ValueError("root changed")
    path = root
    for part in parts:
        path = path / part
        info = _directory(path)
        if info.st_dev != identity[0] or os.path.ismount(path):
            raise ValueError("mount crossing")
    return relative


class M01OperatorComposition:
    """UI-thread-only owner of the explicit local selection and its binding."""

    def __init__(self, app, trusted_root=None):
        self._app = app
        self._owner = threading.current_thread()
        self._closed = False
        self._ticket = None
        self._root = self._identity = None
        try:
            self._root, self._identity = _trusted_root(trusted_root)
        except (OSError, ValueError, UnicodeError, AttributeError):
            pass  # absent/invalid configuration: never fall back to another root

    def _check_ui(self):
        if threading.current_thread() is not self._owner:
            raise RuntimeError("M01 selection outside UI thread")

    def revoke(self):
        self._check_ui()
        self._ticket = None
        if not self._closed:
            self._app.unbind_m01_readonly()

    def choose(self, prompt):
        """Prompt is the local Tk dialog callback, not a chat/API input port.

        Revoke before entering the modal dialog (which runs a nested Tk loop).
        A canceled, superseded or rejected selection leaves no previous rows.
        Returns a safe enum; never exposes a path or exception to a view.
        """
        self._check_ui()
        if self._closed:
            return "UNAVAILABLE"
        self.revoke()
        if self._root is None:
            return "UNAVAILABLE"
        ticket = self._ticket = object()
        try:
            relative = prompt()
            if self._closed or self._ticket is not ticket:
                return "SUPERSEDED"
            if relative is None or relative == "":
                return "REVOKED"
            relative = _selected(self._root, self._identity, relative)
            # Same installed module used by the existing panel; no import path
            # manipulation, dynamic producer selection or fake fallback.
            from m01_snapshot_binding import BatchSnapshot, open_snapshot_binding

            raw = json.dumps([{"root": 1, "staging": relative,
                               "contract_version": _CONTRACT,
                               "expected_manifest_sha256": None}],
                             ensure_ascii=True, separators=(",", ":")).encode("ascii")
            batch = BatchSnapshot(raw)
            producer, authority = open_snapshot_binding(allowed_roots=(str(self._root),))
            if self._closed or self._ticket is not ticket:
                return "SUPERSEDED"
            if self._app.bind_m01_readonly(authority, producer, batch) is not True:
                self.revoke()
                return "UNAVAILABLE"
            return "BOUND"
        except Exception:
            if not self._closed and self._ticket is ticket:
                self.revoke()
            return "UNAVAILABLE"
        finally:
            if self._ticket is ticket:
                self._ticket = None

    def shutdown(self):
        self._check_ui()
        if self._closed:
            return
        self._closed = True
        self._ticket = None
        self._app.unbind_m01_readonly()
