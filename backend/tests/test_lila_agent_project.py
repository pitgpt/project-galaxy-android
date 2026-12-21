import os
import subprocess
from zipfile import ZipFile
from io import BytesIO

import pytest

from galaxy_backend.lila_core.agent_execution import AgentExecution
from galaxy_backend.lila_core.agent_planning import AgentPlanProposal, PlanRejected, PolicyDenied, PolicyGate
from galaxy_backend.lila_core.agent_project import DockerProjectRunner, project_snapshot
from galaxy_backend.lila_core.agent_tasks import AgentGoal, TaskState
from galaxy_backend.lila_core.agent_workspace import ToolRejected
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore


def test_snapshot_is_bounded_and_excludes_private_paths(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "app.py").write_text("print('synthetic')", encoding="utf-8")
    (root / ".env").write_text("synthetic-secret", encoding="utf-8")
    archive = project_snapshot(root)
    assert project_snapshot(root) == archive
    with ZipFile(BytesIO(archive)) as bundle:
        assert bundle.namelist() == ["app.py"]
    (root / "app.py").write_bytes(b"x" * (256 * 1024 + 1))
    with pytest.raises(ToolRejected):
        project_snapshot(root)


@pytest.mark.skipif(
    os.name != "nt" or not os.getenv("LILA_TEST_AGENT_PROJECT_IMAGE"),
    reason="Requires opt-in local Windows Docker and an already present trusted image",
)
@pytest.mark.asyncio
async def test_core_verifies_approved_project_build_and_tests(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "__main__.py").write_bytes(b"print('synthetic app')")
    (root / "tests").mkdir()
    (root / "tests" / "test_app.py").write_text(
        "import unittest\nclass TestApp(unittest.TestCase):\n"
        "    def test_application(self): self.assertEqual(len('app'), 3)\n", encoding="utf-8",
    )
    store = SqliteLilaStore(tmp_path / "core.sqlite3", b"b" * 32)
    roots = {"owner": {"sample": root}}
    runner = DockerProjectRunner(os.environ["LILA_TEST_AGENT_PROJECT_IMAGE"])
    executor = AgentExecution(store, roots, project_runner=runner)
    operations = (("python.project_build", "project_build"), ("python.project_test", "project_tests"))
    goal = AgentGoal(
        objective="Build and test the sample project", autonomy="A2", workspace_id="sample",
        deliverables=["Build and test receipts"], acceptance=["Build success", "Tests executed and passed"],
        evidence=[{"path": ".", "check": criterion} for _, criterion in operations],
    )
    proposal = AgentPlanProposal(steps=[{
        "id": criterion, "tool_id": tool, "tool_version": 1, "arguments": {"path": "."},
        "expected_result": "Successful command", "verification": criterion, "timeout_seconds": 18,
    } for tool, criterion in operations])
    task = await store.create_agent_task("owner", "build", goal)
    task = await store.advance_agent_task("owner", task.task_id, task.revision, TaskState.PLANNING)
    with pytest.raises(PlanRejected):
        await AgentExecution(store, roots).save_plan("owner", task, proposal)
    task = await executor.save_plan("owner", task, proposal)
    assert not (await executor.run_next("owner", task.task_id)).checkpoints
    task = await executor.approve("owner", task, task.plan.digest, ttl_seconds=60)
    assert task.grant.project_image == runner.image_id
    with pytest.raises(PolicyDenied):
        PolicyGate({"owner": {"sample": str(root)}}, project_image="sha256:" + "a" * 64).authorize(
            owner="owner", task_id=str(task.task_id), goal=goal, plan=task.plan,
            step=task.plan.steps[0], grant=task.grant, now_ms=task.grant.expires_ms - 1,
        )
    for _ in range(3):
        task = await executor.run_next("owner", task.task_id)
    assert task.state is TaskState.COMPLETED
    assert len({item.observation.execution_id for item in task.checkpoints}) == 2
    assert all(item.observation.exit_code == 0 and item.observation.duration_ms > 0 for item in task.checkpoints)


@pytest.mark.skipif(
    os.name != "nt" or not os.getenv("LILA_TEST_AGENT_PROJECT_IMAGE"),
    reason="Requires opt-in local Windows Docker and an already present trusted image",
)
def test_project_build_and_test_run_without_host_mounts_or_network(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "__main__.py").write_text("print('synthetic app')", encoding="utf-8")
    tests = root / "tests"
    tests.mkdir()
    fixture = tests / "test_isolation.py"
    fixture.write_text(
        "import os, unittest\n"
        "class Isolation(unittest.TestCase):\n"
        "    def test_guest(self):\n"
        "        self.assertEqual(os.listdir('/sys/class/net'), ['lo'])\n"
        "        self.assertFalse(os.path.exists('/var/run/docker.sock'))\n"
        "        self.assertFalse(os.path.exists('/run/desktop/mnt/host'))\n"
        "        self.assertNotEqual(os.geteuid(), 0)\n"
                "        with self.assertRaises(OSError):\n"
                "            with open('/usr/local/bin/forbidden.txt', 'w'): pass\n"
        "        with open('guest-only.txt', 'w') as stream: stream.write('ephemeral')\n",
        encoding="utf-8",
    )
    runner = DockerProjectRunner(os.environ["LILA_TEST_AGENT_PROJECT_IMAGE"])
    snapshot = project_snapshot(root)
    for tool in ("python.project_build", "python.project_test"):
        evidence = runner.run(tool, snapshot, timeout=20)
        assert evidence.exit_code == 0
        assert runner.verifies(evidence, snapshot)
    assert not (root / "guest-only.txt").exists()
    fixture.write_text("import unittest\n", encoding="utf-8")
    (root / "unittest.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    snapshot = project_snapshot(root)
    evidence = runner.run("python.project_test", snapshot, timeout=20)
    assert evidence.exit_code != 0
    assert not runner.verifies(evidence, snapshot)
    fixture.write_text("raise SystemExit(0)\n", encoding="utf-8")
    snapshot = project_snapshot(root)
    evidence = runner.run("python.project_test", snapshot, timeout=20)
    assert evidence.exit_code != 0 and not runner.verifies(evidence, snapshot)


@pytest.mark.skipif(
    os.name != "nt" or not os.getenv("LILA_TEST_AGENT_PROJECT_IMAGE"),
    reason="Requires opt-in local Windows Docker and an already present trusted image",
)
def test_stopping_active_project_terminates_only_its_container(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "tests").mkdir()
    (root / "tests" / "test_sleep.py").write_text(
        "import time, unittest\nclass TestRun(unittest.TestCase):\n"
        "    def test_wait(self): time.sleep(20)\n", encoding="utf-8",
    )
    runner = DockerProjectRunner(os.environ["LILA_TEST_AGENT_PROJECT_IMAGE"])
    started = []
    launch = subprocess.Popen

    def track(command, *args, **kwargs):
        process = launch(command, *args, **kwargs)
        if command[5:8] == ["start", "--attach", "--interactive"]:
            started.append(command[-1])
        return process

    monkeypatch.setattr(subprocess, "Popen", track)
    observed_running = False

    def stop():
        nonlocal observed_running
        if not started:
            return False
        status = subprocess.run(
            [str(runner._binary), "--host", "npipe:////./pipe/dockerDesktopLinuxEngine",
             "container", "inspect", "--format", "{{.State.Running}}", started[0]],
            capture_output=True, timeout=3,
        )
        observed_running |= status.stdout.strip() == b"true"
        return observed_running

    with pytest.raises(ToolRejected, match="stopped"):
        runner.run("python.project_test", project_snapshot(root), timeout=15, stop_requested=stop)
    assert observed_running and len(started) == 1
    status = subprocess.run(
        [str(runner._binary), "--host", "npipe:////./pipe/dockerDesktopLinuxEngine",
         "container", "inspect", started[0]], capture_output=True, timeout=3,
    )
    assert status.returncode != 0
