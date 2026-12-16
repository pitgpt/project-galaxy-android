"""Workspace builds and tests in an explicitly enabled, disposable local Docker guest."""

import hashlib
import os
import re
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack, nullcontext
from io import BytesIO
from pathlib import Path
from threading import Thread
from uuid import uuid4
from zipfile import ZipFile, ZipInfo

from pydantic import ValidationError

from .agent_git import verify_project_revision
from .agent_planning import WorkspacePath
from .agent_workspace import ToolNotApplied, ToolRejected, WorkspaceObservation, _posix_target, _windows_target


_LOCAL_ENGINE = "npipe:////./pipe/dockerDesktopLinuxEngine"
_TOOLS = {"python.project_build": "build", "python.project_test": "test"}
_IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
_CONTAINER_ID = re.compile(r"[0-9a-f]{64}")
_FILE_BYTES = 256 * 1024
_SNAPSHOT_BYTES = 2 * 1024 * 1024
_MAX_ENTRIES = 256
_ENTRY = """
import io
from pathlib import Path
import os
import signal
import subprocess
import sys
import time
import zipfile

def expire(_signal, _frame):
    os._exit(124)

remaining = min(30, int(sys.argv[2]) - int(time.time()))
if remaining <= 0:
    sys.exit(124)
signal.signal(signal.SIGALRM, expire)
signal.alarm(remaining)
root = Path("/scratch/project")
root.mkdir()
data = sys.stdin.buffer.read(2200001)
if len(data) > 2200000:
    sys.exit(1)
with zipfile.ZipFile(io.BytesIO(data)) as archive:
    archive.extractall(root)
clean = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/scratch", "TMPDIR": "/scratch"}
if sys.argv[1] == "build":
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-m", "zipapp", str(root), "-o", "/scratch/app.pyz"],
        cwd=root, env=clean, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    if result.returncode:
        sys.exit(1)
    with zipfile.ZipFile("/scratch/app.pyz") as artifact:
        sys.exit(0 if "__main__.py" in artifact.namelist() and artifact.testzip() is None else 1)
elif sys.argv[1] == "test":
    test = (
        "import os,sys,unittest;"
        "sys.path.insert(0,os.getcwd());"
        "suite=unittest.defaultTestLoader.discover('tests');"
        "result=unittest.TestResult();suite.run(result);"
        "sys.exit(86 if result.testsRun>len(result.skipped) and result.wasSuccessful() else 1)"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", test], cwd=root, env=clean,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    sys.exit(0 if result.returncode == 86 else 1)
else:
    sys.exit(1)
"""


def project_snapshot(
    root: Path, stop_requested: Callable[[], bool] | None = None, *, expected_git_commit: str | None = None,
) -> bytes:
    """Build a bounded, reproducible archive using workspace confinement on every read."""
    if not root.is_absolute() or len(root.parts) < 2 or ".." in root.parts:
        raise ToolRejected("A bounded local project root is required")
    open_target = _windows_target if os.name == "nt" else _posix_target
    pending = [()]
    files = {}
    entries = size = 0
    try:
        while pending:
            relative = pending.pop()
            if stop_requested and stop_requested():
                raise ToolNotApplied("Project operation stopped")
            with open_target(root, relative) as (descriptor, directory, metadata):
                if stat.S_ISDIR(metadata.st_mode):
                    with os.scandir(directory) as listing:
                        for item in listing:
                            entries += 1
                            if entries > _MAX_ENTRIES:
                                raise ToolRejected("Project exceeds snapshot entry limit")
                            parts = (*relative, item.name)
                            try:
                                WorkspacePath(path="/".join(parts))
                            except ValidationError:
                                continue
                            pending.append(parts)
                    continue
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1 or descriptor is None:
                    raise ToolRejected("Project entries must be local regular files")
                if metadata.st_size > _FILE_BYTES or size + metadata.st_size > _SNAPSHOT_BYTES:
                    raise ToolRejected("Project exceeds snapshot byte limits")
                data = os.read(descriptor, metadata.st_size + 1)
                after = os.fstat(descriptor)
                if len(data) != metadata.st_size or after.st_mtime_ns != metadata.st_mtime_ns or after.st_nlink != 1:
                    raise ToolRejected("Project changed while being copied")
                size += len(data)
                files["/".join(relative)] = data
    except OSError:
        raise ToolRejected("Project cannot be copied safely") from None
    if not files:
        raise ToolRejected("Project snapshot is empty")
    if expected_git_commit is not None:
        verify_project_revision(root, expected_git_commit, files)
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, data in sorted(files.items()):
            archive.writestr(ZipInfo(name), data)
    return buffer.getvalue()


class DockerProjectRunner:
    def __init__(self, image_id: str) -> None:
        if os.name != "nt" or not _IMAGE_ID.fullmatch(image_id):
            raise ValueError("Isolated project tools require Windows and a pinned local image ID")
        self.image_id = image_id
        self._binary = Path(os.environ["ProgramFiles"]) / "Docker/Docker/resources/bin/docker.exe"

    def run(
        self, tool: str, snapshot: bytes, *, timeout: float, stop_requested: Callable[[], bool] | None = None,
        dispatch_guard: Callable[[], AbstractContextManager[None]] = nullcontext,
    ) -> WorkspaceObservation:
        if tool not in _TOOLS or not self._binary.is_file() or len(snapshot) > 2200000:
            raise ToolNotApplied("Isolated project tool is unavailable")
        started = time.monotonic()
        deadline = started + min(timeout, 30)
        guest_deadline = int(time.time() + min(timeout, 30))
        name = f"lila-project-{uuid4().hex}"
        with tempfile.TemporaryDirectory(prefix="lila-docker-client-") as config:
            cli = [str(self._binary), "--host", _LOCAL_ENGINE, "--config", config]
            env = {"SystemRoot": os.environ["SystemRoot"]}

            def control(*args, cleanup=False):
                duration = max(0.01, min(5, deadline - time.monotonic())) if not cleanup else 5
                try:
                    with ExitStack() as stack:
                        guard = dispatch_guard if args[0] == "create" and not cleanup else nullcontext
                        with guard():
                            proc = stack.enter_context(subprocess.Popen(
                                [*cli, *args], env=env, cwd=config, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
                            ))
                        try:
                            stdout, _ = proc.communicate(timeout=duration)
                        finally:
                            if proc.poll() is None:
                                proc.kill()
                except (OSError, subprocess.TimeoutExpired):
                    raise ToolRejected("Local project isolation service did not respond") from None
                if proc.returncode or len(stdout) > 1024:
                    raise ToolRejected("Local project isolation service refused the request")
                try:
                    return stdout.decode("ascii").strip()
                except UnicodeError:
                    raise ToolRejected("Local project isolation returned an invalid receipt") from None

            if control("image", "inspect", "--format", "{{.Os}}|{{if .Config.Volumes}}volumes{{end}}", self.image_id) != "linux|":
                raise ToolNotApplied("The pinned image does not meet the isolation contract")
            if stop_requested and stop_requested():
                raise ToolNotApplied("Project operation stopped")
            try:
                container = control(
                    "create", "--name", name, "--label", f"io.lila.invocation={name}", "--pull", "never",
                    "--interactive", "--network", "none", "--read-only", "--cap-drop", "ALL",
                    "--security-opt", "no-new-privileges", "--user", "65534:65534",
                    "--memory", "256m", "--memory-swap", "256m", "--cpus", "1",
                    "--pids-limit", "32", "--log-driver", "none",
                    "--tmpfs", "/scratch:rw,noexec,nosuid,nodev,size=16m,mode=1777",
                    "--entrypoint", "/usr/local/bin/python", self.image_id,
                    "-I", "-S", "-B", "-c", _ENTRY, _TOOLS[tool], str(guest_deadline),
                )
                if not _CONTAINER_ID.fullmatch(container):
                    raise ToolRejected("Isolation service returned an invalid container identity")
                scope = control(
                    "container", "inspect", "--format",
                    "{{.HostConfig.NetworkMode}}|{{.HostConfig.ReadonlyRootfs}}|{{.Config.User}}|"
                    "{{.HostConfig.Privileged}}|{{range .Mounts}}{{.Type}}:{{.Destination}};{{end}}|{{.Image}}",
                    container,
                )
                if scope not in {f"none|true|65534:65534|false|{mount}|{self.image_id}"
                                 for mount in ("", "tmpfs:/scratch;")}:
                    raise ToolRejected("Container failed isolation verification")
                _attach(cli, env, config, container, snapshot, deadline, stop_requested, dispatch_guard)
                result = control(
                    "container", "inspect", "--format",
                    "{{.State.Status}}|{{.State.ExitCode}}|{{.State.OOMKilled}}|{{if .State.Error}}error{{end}}",
                    container,
                )
                receipt = re.fullmatch(r"exited\|([0-9]{1,3})\|false\|", result)
                if not receipt:
                    raise ToolRejected("No verifiable process exit receipt")
                return WorkspaceObservation(
                    kind="process", exit_code=int(receipt[1]), byte_count=len(snapshot),
                    sha256=hashlib.sha256(snapshot).hexdigest(), execution_id=container, sandbox_image=self.image_id,
                    duration_ms=int((time.monotonic() - started) * 1000),
                )
            finally:
                try:
                    owned = control(
                        "container", "ls", "--all", "--no-trunc", "--filter", f"name=^/{name}$",
                        "--filter", f"label=io.lila.invocation={name}", "--format", "{{.ID}}", cleanup=True,
                    )
                    if owned:
                        if not _CONTAINER_ID.fullmatch(owned):
                            raise ToolRejected("Invalid cleanup identity")
                        control("container", "rm", "--force", "--volumes", owned, cleanup=True)
                except ToolRejected:
                    raise ToolRejected("Cleanup of the isolated project container is unconfirmed") from None

    def verifies(self, evidence: WorkspaceObservation, snapshot: bytes) -> bool:
        return (
            evidence.kind == "process" and evidence.exit_code == 0 and evidence.sandbox_image == self.image_id
            and bool(evidence.execution_id and _CONTAINER_ID.fullmatch(evidence.execution_id))
            and evidence.byte_count == len(snapshot) and evidence.sha256 == hashlib.sha256(snapshot).hexdigest()
        )


def _attach(cli, env, cwd, container, snapshot, deadline, stop_requested, dispatch_guard):
    if stop_requested and stop_requested():
        raise ToolNotApplied("Project operation stopped")
    failed_input = []
    try:
        with ExitStack() as stack:
            with dispatch_guard():
                process = stack.enter_context(subprocess.Popen(
                    [*cli, "start", "--attach", "--interactive", container], env=env, cwd=cwd,
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                ))
            def feed():
                try:
                    with process.stdin as stream:
                        stream.write(snapshot)
                except OSError:
                    failed_input.append(True)

            writer = Thread(target=feed, daemon=True)
            writer.start()
            try:
                while process.poll() is None:
                    if stop_requested and stop_requested():
                        raise ToolRejected("Project operation was stopped")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ToolRejected("Project operation exceeded its deadline")
                    try:
                        process.wait(timeout=min(remaining, 0.1))
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=2)
                writer.join(timeout=2)
            if writer.is_alive() or failed_input:
                raise ToolRejected("Container did not receive the complete project snapshot")
    except (OSError, subprocess.TimeoutExpired):
        raise ToolRejected("Cannot run the isolated project command") from None
