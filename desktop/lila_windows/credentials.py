"""Read the Windows-user-protected local Desktop token."""

import ctypes
from ctypes import wintypes
import os
from pathlib import Path


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def load_desktop_token() -> str | None:
    if os.name != "nt" or not os.getenv("LOCALAPPDATA"):
        return None
    path = Path(os.environ["LOCALAPPDATA"]) / "LilaDesktop" / "desktop-token.dpapi"
    try:
        with path.open("rb") as source:
            encoded = source.read(4097)
    except FileNotFoundError:
        return None
    if len(encoded) > 4096:
        raise ValueError("Файл локального токена слишком велик.")
    try:
        raw = bytes.fromhex(encoded.decode("ascii"))
    except ValueError:
        raise ValueError("Файл локального токена повреждён.") from None
    input_bytes = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    protected = _DataBlob(len(raw), input_bytes)
    plaintext = _DataBlob()
    unprotect = ctypes.WinDLL("crypt32", use_last_error=True).CryptUnprotectData
    unprotect.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    unprotect.restype = wintypes.BOOL
    if not unprotect(ctypes.byref(protected), None, None, None, None, 1, ctypes.byref(plaintext)):
        raise ValueError("Windows не смогла открыть локальный токен для этой учётной записи.")
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    try:
        return ctypes.string_at(plaintext.data, plaintext.size).decode("utf-16-le")
    finally:
        ctypes.memset(plaintext.data, 0, plaintext.size)
        free(plaintext.data)
