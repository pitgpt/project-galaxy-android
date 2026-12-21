import hashlib
import os
import subprocess
from threading import Event

import pytest

from galaxy_backend.lila_core.agent_planning import WorkspacePath
from galaxy_backend.lila_core import agent_workspace
from galaxy_backend.lila_core.agent_workspace import ToolNotApplied, ToolRejected, observe_workspace, verify_observation


def test_observation_is_real_bounded_and_blocks_multiple_file_names(tmp_path):
    source = tmp_path / "README.md"
    source.write_bytes(b"fixture contents")
    (tmp_path / ".env").write_text("candidate credential")
    listing = observe_workspace(tmp_path, "workspace.inspect", WorkspacePath(path="."))
    assert listing.names == ["README.md"]
    before = observe_workspace(tmp_path, "workspace.read", WorkspacePath(path="README.md"))
    assert before.sha256 == hashlib.sha256(b"fixture contents").hexdigest()
    assert "fixture contents" not in before.model_dump_json()
    os.link(source, tmp_path / "alias.md")
    with pytest.raises(ToolRejected):
        observe_workspace(tmp_path, "workspace.read", WorkspacePath(path="alias.md"))
    source.write_bytes(b"x" * 8193)
    with pytest.raises(ToolRejected):
        observe_workspace(tmp_path, "workspace.read", WorkspacePath(path="README.md"))


def test_observation_rejects_symbolic_link(tmp_path):
    inside = tmp_path / "inside"
    inside.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"outside")
    link = inside / "link.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("File symlinks are unavailable to this Windows account")
    with pytest.raises(ToolRejected):
        observe_workspace(inside, "workspace.read", WorkspacePath(path=link.name))


def test_allowlisted_process_returns_real_exit_code_without_importing_source(tmp_path):
    source = tmp_path / "fixture.py"
    source.write_bytes(b"raise RuntimeError('execution would fail')\n")
    args = WorkspacePath(path="fixture.py")
    valid = observe_workspace(tmp_path, "python.syntax_test", args)
    assert valid.exit_code == 0
    assert verify_observation(tmp_path, "python.syntax_test", args, "exit_zero", valid)
    source.write_bytes(b"def broken(\n")
    invalid = observe_workspace(tmp_path, "python.syntax_test", args)
    assert invalid.exit_code == 1
    assert not verify_observation(tmp_path, "python.syntax_test", args, "exit_zero", invalid)
    assert not verify_observation(tmp_path, "python.syntax_test", args, "exit_zero", valid)


def test_cancel_signal_terminates_running_allowlisted_process(tmp_path, monkeypatch):
    child_started = Event()
    processes = []
    launch = subprocess.Popen

    def track(*args, **kwargs):
        process = launch(*args, **kwargs)
        processes.append(process)
        child_started.set()
        return process

    monkeypatch.setattr(agent_workspace, "_COMPILE_SOURCE", "import time; time.sleep(20)")
    monkeypatch.setattr(agent_workspace.subprocess, "Popen", track)
    (tmp_path / "example.py").write_bytes(b"pass\n")
    with pytest.raises(ToolNotApplied, match="cancelled"):
        observe_workspace(
            tmp_path, "python.syntax_test", WorkspacePath(path="example.py"), stop_requested=child_started.is_set,
        )
    assert len(processes) == 1 and processes[0].poll() is not None


@pytest.mark.skipif(os.name != "nt", reason="Windows junction coverage")
def test_observation_rejects_windows_junction(tmp_path):
    inside = tmp_path / "inside"
    inside.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "data.txt").write_bytes(b"synthetic outside data")
    link = inside / "mount"
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         "New-Item -ItemType Junction -Path $env:LILA_TEST_LINK -Target $env:LILA_TEST_TARGET "
         "-ErrorAction Stop | Out-Null"],
        env={**os.environ, "LILA_TEST_LINK": str(link), "LILA_TEST_TARGET": str(outside)},
        check=True, capture_output=True, timeout=10,
    )
    try:
        with pytest.raises(ToolRejected):
            observe_workspace(inside, "workspace.read", WorkspacePath(path="mount/data.txt"))
    finally:
        link.rmdir()
