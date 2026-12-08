"""Bounded local workspace observations. File contents stay inside the adapter."""

import ctypes
import hashlib
import os
import stat
import subprocess
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from .agent_planning import WorkspacePath
from .agent_tasks import AgentContract

_READ_LIMIT = 8192
_SCAN_LIMIT = 64


class ToolRejected(RuntimeError):
    """The resource could not be inspected within the workspace contract."""


class WorkspaceObservation(AgentContract):
    kind: Literal["file", "directory", "process"]
    sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    byte_count: int | None = Field(default=None, ge=0)
    names: list[str] | None = Field(default=None, max_length=_SCAN_LIMIT)
    truncated: bool = False
    exit_code: int | None = None


def _permitted_name(name: str) -> bool:
    try:
        WorkspacePath(path=name)
    except ValidationError:
        return False
    return True


@contextmanager
def _posix_target(root: Path, parts: tuple[str, ...]):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with ExitStack() as stack:
        directory = os.open(root.anchor, flags | os.O_DIRECTORY)
        stack.callback(os.close, directory)
        components = (*root.parts[1:], *parts)
        for index, name in enumerate(components):
            final = index == len(components) - 1
            directory = os.open(name, flags if final else flags | os.O_DIRECTORY, dir_fd=directory)
            stack.callback(os.close, directory)
        yield directory, directory, os.fstat(directory)


@contextmanager
def _windows_target(root: Path, parts: tuple[str, ...]):
    # Pin every component without write or delete sharing. Reject reparse points
    # while the original entry is still pinned, including junctions in the root.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel.CreateFileW
    create_file.argtypes = [
        ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
        ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
    ]
    create_file.restype = ctypes.c_void_p
    close_handle = kernel.CloseHandle
    close_handle.argtypes = [ctypes.c_void_p]
    close_handle.restype = ctypes.c_int
    drive_type = kernel.GetDriveTypeW
    drive_type.argtypes = [ctypes.c_wchar_p]
    drive_type.restype = ctypes.c_uint32
    if len(root.drive) != 2 or drive_type(root.anchor) != 3:  # DRIVE_FIXED
        raise ToolRejected("Only a fixed local workspace volume is supported")
    with ExitStack() as stack:
        target = Path(root.anchor)
        components = (*root.parts[1:], *parts)
        for index, name in enumerate(("", *components)):
            target = target / name
            handle = create_file(
                str(target),
                0x80,  # FILE_READ_ATTRIBUTES
                1,  # FILE_SHARE_READ
                None,
                3,  # OPEN_EXISTING
                0x02200000,  # FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT
                None,
            )
            if handle == ctypes.c_void_p(-1).value:
                raise ToolRejected("Workspace entry could not be pinned")
            stack.callback(close_handle, handle)
            metadata = target.lstat()
            if metadata.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ToolRejected("Reparse points are outside the workspace contract")
            if index < len(components) and not stat.S_ISDIR(metadata.st_mode):
                raise ToolRejected("Workspace ancestors must be directories")
        if stat.S_ISDIR(metadata.st_mode):
            yield None, target, metadata
        else:
            descriptor = os.open(target, os.O_RDONLY | os.O_BINARY)
            stack.callback(os.close, descriptor)
            yield descriptor, target, os.fstat(descriptor)


def observe_workspace(
    root: Path, tool_id: str, arguments: WorkspacePath, *, timeout_seconds: float = 5,
) -> WorkspaceObservation:
    if not root.is_absolute() or len(root.parts) < 2 or ".." in root.parts:
        raise ToolRejected("Workspace is not configured as a bounded local root")
    parts = () if arguments.path == "." else tuple(arguments.path.split("/"))
    open_target = _windows_target if os.name == "nt" else _posix_target
    try:
        with open_target(root, parts) as (descriptor, directory, metadata):
            if stat.S_ISDIR(metadata.st_mode):
                if tool_id == "workspace.metadata":
                    return WorkspaceObservation(kind="directory")
                if tool_id != "workspace.inspect":
                    raise ToolRejected("The tool requires a regular file")
                names: list[str] = []
                with os.scandir(directory) as entries:
                    for index, entry in enumerate(entries):
                        if index >= _SCAN_LIMIT:
                            return WorkspaceObservation(kind="directory", names=sorted(names), truncated=True)
                        if _permitted_name(entry.name):
                            names.append(entry.name)
                return WorkspaceObservation(kind="directory", names=sorted(names))
            if (
                not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1
                or tool_id not in {"workspace.metadata", "workspace.read", "python.syntax_test"} or not parts
            ):
                raise ToolRejected("The tool requires a regular file with one link")
            if tool_id == "workspace.metadata":
                return WorkspaceObservation(kind="file", byte_count=metadata.st_size)
            data = os.read(descriptor, _READ_LIMIT + 1)
            if len(data) > _READ_LIMIT or len(data) != metadata.st_size:
                raise ToolRejected("The file exceeds the read limit or changed during the read")
            if tool_id == "python.syntax_test":
                if not arguments.path.lower().endswith(".py"):
                    raise ToolRejected("The syntax test requires a Python source file")
                return _python_syntax_test(data, timeout_seconds)
            return WorkspaceObservation(
                kind="file", byte_count=len(data), sha256=hashlib.sha256(data).hexdigest(),
            )
    except OSError:
        raise ToolRejected("Workspace observation failed") from None


_COMPILE_SOURCE = (
    "import sys\n"
    "try:\n"
    "    compile(sys.stdin.buffer.read(8193), '<workspace>', 'exec', dont_inherit=True)\n"
    "except (SyntaxError, ValueError):\n"
    "    sys.exit(1)\n"
)


def _python_syntax_test(data: bytes, timeout_seconds: float) -> WorkspaceObservation:
    # Execute only a fixed parser command. The source arrives as input bytes
    # and is never imported or executed, including workspace test hooks.
    binary = Path(sys.executable).absolute()
    environment = {"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {}
    try:
        result = subprocess.run(
            [str(binary), "-I", "-S", "-B", "-c", _COMPILE_SOURCE],
            input=data, timeout=timeout_seconds, env=environment, cwd=binary.parent,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ToolRejected("The fixed syntax command did not finish in time") from None
    return WorkspaceObservation(
        kind="process", exit_code=result.returncode, byte_count=len(data), sha256=hashlib.sha256(data).hexdigest(),
    )


def verify_observation(
    root: Path, tool_id: str, arguments: WorkspacePath, criterion: str, observed: WorkspaceObservation,
) -> bool:
    if tool_id == "python.syntax_test":
        source = observe_workspace(root, "workspace.read", arguments)
        return (
            criterion == "exit_zero" and observed.kind == "process" and observed.exit_code == 0
            and (observed.byte_count, observed.sha256) == (source.byte_count, source.sha256)
        )
    current = observe_workspace(root, tool_id, arguments)
    if current != observed or current.truncated:
        return False
    return {
        "directory": current.kind == "directory",
        "regular_file": current.kind == "file",
        "sha256": current.sha256 is not None,
    }.get(criterion, False)
