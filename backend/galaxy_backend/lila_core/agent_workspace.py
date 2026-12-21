"""Bounded local workspace observations. File contents stay inside the adapter."""

import ctypes
import hashlib
import os
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from .agent_planning import WorkspacePath
from .agent_tasks import AgentContract

_READ_LIMIT = 8192
_SCAN_LIMIT = 64


class ToolRejected(RuntimeError):
    """The resource could not be inspected within the workspace contract."""


class ToolNotApplied(ToolRejected):
    """The tool established that it did not apply a lasting change."""


class GitInfo(AgentContract):
    head: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}$")
    head_state: Literal["attached", "detached", "unborn"]


class GitStatus(AgentContract):
    staged: int = Field(ge=0)
    unstaged: int = Field(ge=0)
    untracked: int = Field(ge=0)
    truncated: bool
    state_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class GitDiff(AgentContract):
    staged: bool
    unstaged: bool
    staged_added: int | None = Field(ge=0)
    staged_removed: int | None = Field(ge=0)
    unstaged_added: int | None = Field(ge=0)
    unstaged_removed: int | None = Field(ge=0)
    state_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


_GIT_RESULTS = {"git.info": GitInfo, "git.status": GitStatus, "git.diff": GitDiff}


class WorkspaceObservation(AgentContract):
    kind: Literal["file", "directory", "process", "git"]
    sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    byte_count: int | None = Field(default=None, ge=0)
    names: list[str] | None = Field(default=None, max_length=_SCAN_LIMIT)
    truncated: bool = False
    exit_code: int | None = None
    execution_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    sandbox_image: str | None = Field(default=None, pattern=r"^sha256:[a-f0-9]{64}$")
    project_git_commit: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}$")
    duration_ms: int | None = Field(default=None, ge=0)
    created: bool = False
    file_identity: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    git: GitInfo | GitStatus | GitDiff | None = None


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
                if ctypes.get_last_error() in {2, 3}:
                    raise FileNotFoundError("Workspace entry does not exist")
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


def stop_marker_present(path: Path) -> bool:
    """Treat unavailable or unsafe operator control paths as stopped."""
    open_target = _windows_target if os.name == "nt" else _posix_target
    try:
        with open_target(path.parent, ()) as (_, _, parent):
            if not stat.S_ISDIR(parent.st_mode):
                return True
            try:
                with open_target(path.parent, (path.name,)):
                    return True
            except FileNotFoundError:
                return False
    except (OSError, ToolRejected):
        return True


def observe_workspace(
    root: Path, tool_id: str, arguments: WorkspacePath, *, timeout_seconds: float = 5,
    stop_requested: Callable[[], bool] | None = None,
    effect_guard: Callable[[], AbstractContextManager[None]] = nullcontext,
) -> WorkspaceObservation:
    if not root.is_absolute() or len(root.parts) < 2 or ".." in root.parts:
        raise ToolRejected("Workspace is not configured as a bounded local root")
    parts = () if arguments.path == "." else tuple(arguments.path.split("/"))
    open_target = _windows_target if os.name == "nt" else _posix_target
    try:
        if stop_requested and stop_requested():
            raise ToolNotApplied("Execution is stopped")
        if tool_id in _GIT_RESULTS:
            from .agent_git import observe_git

            try:
                with effect_guard():
                    details = _GIT_RESULTS[tool_id].model_validate(observe_git(root, tool_id, arguments.path))
            except ValidationError:
                raise ToolRejected("Git observation did not match its contract") from None
            return WorkspaceObservation(
                kind="git", git=details, truncated=isinstance(details, GitStatus) and details.truncated,
            )
        if tool_id == "workspace.create_empty":
            return _create_empty_file(root, parts, open_target, stop_requested, effect_guard)
        with ExitStack() as stack:
            with effect_guard():
                descriptor, directory, metadata = stack.enter_context(open_target(root, parts))
            if stat.S_ISDIR(metadata.st_mode):
                if tool_id == "workspace.metadata":
                    return WorkspaceObservation(kind="directory")
                if tool_id != "workspace.inspect":
                    raise ToolRejected("The tool requires a regular file")
                names: list[str] = []
                with effect_guard():
                    entries = stack.enter_context(os.scandir(directory))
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
                return _python_syntax_test(data, timeout_seconds, stop_requested, effect_guard)
            return WorkspaceObservation(
                kind="file", byte_count=len(data), sha256=hashlib.sha256(data).hexdigest(),
                file_identity=_file_identity(metadata),
            )
    except OSError:
        raise ToolRejected("Workspace observation failed") from None


def _create_empty_file(root, parts, open_target, stop_requested, effect_guard) -> WorkspaceObservation:
    if not parts:
        raise ToolNotApplied("A new file path is required")
    with ExitStack() as stack:
        try:
            parent_fd, parent_path, metadata = stack.enter_context(open_target(root, parts[:-1]))
        except (OSError, ToolRejected):
            raise ToolNotApplied("Creation parent could not be opened safely") from None
        if not stat.S_ISDIR(metadata.st_mode):
            raise ToolNotApplied("Parent is not a directory")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        descriptor = None
        try:
            with effect_guard():
                if stop_requested and stop_requested():
                    raise ToolNotApplied("Execution is stopped")
                try:
                    if os.name == "nt":
                        descriptor = os.open(parent_path / parts[-1], flags | os.O_BINARY, mode=0o600)
                    else:
                        descriptor = os.open(parts[-1], flags | os.O_NOFOLLOW, mode=0o600, dir_fd=parent_fd)
                except FileExistsError:
                    raise ToolNotApplied("Destination already exists") from None
            os.fsync(descriptor)
            identity = _file_identity(os.fstat(descriptor))
        finally:
            if descriptor is not None:
                os.close(descriptor)
        if os.name != "nt":
            os.fsync(parent_fd)
    return WorkspaceObservation(
        kind="file", byte_count=0, sha256=hashlib.sha256(b"").hexdigest(), created=True,
        file_identity=identity,
    )


def _file_identity(metadata: os.stat_result) -> str:
    return hashlib.sha256(f"{metadata.st_dev}:{metadata.st_ino}:{metadata.st_ctime_ns}".encode("ascii")).hexdigest()


_COMPILE_SOURCE = (
    "import sys\n"
    "try:\n"
    "    compile(sys.stdin.buffer.read(8193), '<workspace>', 'exec', dont_inherit=True)\n"
    "except (SyntaxError, ValueError):\n"
    "    sys.exit(1)\n"
)


def _python_syntax_test(
    data: bytes, timeout_seconds: float, stop_requested: Callable[[], bool] | None,
    dispatch_guard: Callable[[], AbstractContextManager[None]],
) -> WorkspaceObservation:
    # Execute only a fixed parser command. The source arrives as input bytes
    # and is never imported or executed, including workspace test hooks.
    binary = Path(sys.executable).absolute()
    environment = {"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {}
    try:
        with ExitStack() as stack:
            with dispatch_guard():
                process = stack.enter_context(subprocess.Popen(
                    [str(binary), "-I", "-S", "-B", "-c", _COMPILE_SOURCE],
                    stdin=subprocess.PIPE, env=environment, cwd=binary.parent,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                ))
            deadline = time.monotonic() + timeout_seconds
            pending = data
            try:
                while True:
                    if stop_requested and stop_requested():
                        raise ToolNotApplied("The syntax check was cancelled")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ToolRejected("The fixed syntax command did not finish in time")
                    try:
                        process.communicate(pending, timeout=min(remaining, 0.1))
                    except subprocess.TimeoutExpired:
                        pending = None
                        continue
                    break
                code = process.returncode
            finally:
                if process.poll() is None:
                    process.kill()
    except OSError:
        raise ToolRejected("The fixed syntax command did not finish in time") from None
    return WorkspaceObservation(
        kind="process", exit_code=code, byte_count=len(data), sha256=hashlib.sha256(data).hexdigest(),
    )


def verify_observation(
    root: Path, tool_id: str, arguments: WorkspacePath, criterion: str, observed: WorkspaceObservation,
) -> bool:
    if tool_id == "workspace.create_empty":
        current = observe_workspace(root, "workspace.read", arguments)
        return (
            criterion == "created_empty_file" and observed.created and current.kind == "file"
            and observed.byte_count == current.byte_count == 0 and observed.sha256 == current.sha256
            and observed.file_identity is not None and observed.file_identity == current.file_identity
        )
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
        "git_head": isinstance(current.git, GitInfo) and current.git.head is not None,
        "git_status": isinstance(current.git, GitStatus),
        "git_diff": isinstance(current.git, GitDiff),
    }.get(criterion, False)
