import asyncio
import hashlib
import subprocess
import sys

import pytest

from galaxy_backend.lila_core.agent_execution import AgentExecution
from galaxy_backend.lila_core.agent_planning import AgentPlanProposal
from galaxy_backend.lila_core.agent_tasks import AgentGoal, TaskState
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore


@pytest.mark.asyncio
async def test_real_steps_resume_from_durable_checkpoint_and_require_verification(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "README.md").write_bytes(b"fixture")
    (workspace / "fixture.py").write_bytes(b"raise RuntimeError('source was executed')\n")
    key = b"t" * 32
    database = tmp_path / "agent.sqlite3"
    store = SqliteLilaStore(database, key)
    roots = {"owner": {"fixtures": workspace}}
    executor = AgentExecution(store, roots)
    goal = AgentGoal.model_validate({
        "objective": "Inventory the workspace and checksum README.md", "workspace_id": "fixtures",
        "autonomy": "A2", "deliverables": ["Directory evidence", "File checksum", "Syntax test result"],
        "remember_verified_outcome": True,
        "acceptance": ["Directory exists", "File equals test fixture", "Syntax test exited with zero"],
        "evidence": [
            {"path": ".", "check": "directory"},
            {"path": "README.md", "check": "sha256", "expected_sha256": hashlib.sha256(b"fixture").hexdigest()},
            {"path": "fixture.py", "check": "exit_zero"},
        ],
    })
    proposal = AgentPlanProposal.model_validate({"steps": [
        {"id": "list", "tool_id": "workspace.inspect", "tool_version": 1, "arguments": {"path": "."},
         "expected_result": "Directory", "verification": "directory", "timeout_seconds": 2},
        {"id": "hash", "tool_id": "workspace.read", "tool_version": 1, "arguments": {"path": "README.md"},
         "dependencies": ["list"], "expected_result": "Checksum", "verification": "sha256", "timeout_seconds": 2},
        {"id": "test", "tool_id": "python.syntax_test", "tool_version": 1, "arguments": {"path": "fixture.py"},
         "dependencies": ["hash"], "expected_result": "Exit zero", "verification": "exit_zero", "timeout_seconds": 4},
    ]})
    task = await store.create_agent_task("owner", "request", goal)
    task = await store.advance_agent_task("owner", task.task_id, task.revision, TaskState.PLANNING)
    task = await executor.save_plan("owner", task, proposal)
    task = await executor.approve("owner", task, task.plan.digest, ttl_seconds=60)
    child_script = """
import asyncio
import sys
import time
from pathlib import Path
from uuid import UUID
from galaxy_backend.lila_core.agent_execution import AgentExecution
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore

db, root, task = sys.argv[1:]
runtime = AgentExecution(SqliteLilaStore(Path(db), b't' * 32), {'owner': {'fixtures': Path(root)}})
record = asyncio.run(runtime.run_next('owner', UUID(task)))
print(record.revision, flush=True)
time.sleep(60)
"""
    with subprocess.Popen(
        [sys.executable, "-c", child_script, str(database), str(workspace), str(task.task_id)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ) as worker:
        try:
            checkpoint_revision = await asyncio.wait_for(asyncio.to_thread(worker.stdout.readline), 10)
            if not checkpoint_revision:
                pytest.fail(f"Isolated worker exited before its checkpoint: {worker.stderr.read()[:1500]}")
            assert checkpoint_revision.strip().isdigit()
        finally:
            worker.kill()
            worker.wait(timeout=10)
    task = await store.get_agent_task("owner", task.task_id)
    assert task.state is TaskState.RUNNING
    assert [entry.step_id for entry in task.checkpoints] == ["list"]
    assert task.revision == int(checkpoint_revision)

    restarted_store = SqliteLilaStore(database, key)
    restarted = AgentExecution(restarted_store, roots)
    task = await restarted.run_next("owner", task.task_id)
    assert task.state is TaskState.RUNNING
    assert task.checkpoints[0].observation.names == ["README.md", "fixture.py"]
    task = await restarted.run_next("owner", task.task_id)
    assert task.state is TaskState.VERIFYING
    assert task.checkpoints[-1].observation.exit_code == 0
    task = await AgentExecution(SqliteLilaStore(database, key), roots).run_next("owner", task.task_id)
    assert task.state is TaskState.COMPLETED
    assert [entry.step_id for entry in task.checkpoints] == ["list", "hash", "test"]
    status = await store.get_continuity_record("owner", f"agent-task-{task.task_id}")
    outcome = await store.get_continuity_record("owner", f"agent-decision-{task.task_id}")
    assert status.source == "core_task" and status.value.status == "completed"
    assert outcome.value.goal_id == status.record_id
    assert f"revision {task.revision}" in outcome.value.context
    assert await store.get_continuity_record("other", f"agent-decision-{task.task_id}") is None
    memory = await store.get_memory(principal_id="owner", memory_id=f"agent-outcome-{task.task_id}")
    assert memory.metadata.task_evidence.task_revision == task.revision
    assert "fixture.py" not in memory.content
    assert await store.get_memory(principal_id="other", memory_id=memory.memory_id) is None
    with pytest.raises(ValueError):
        await store.save_memory(principal_id="other", memory=memory)
    assert [event.active_step for event in await store.list_agent_task_events(
        "owner", task.task_id, after=int(checkpoint_revision),
    )].count("list") == 0
