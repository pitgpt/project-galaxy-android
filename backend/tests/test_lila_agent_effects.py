import asyncio
import os
from contextlib import contextmanager
from threading import Event

import pytest

from galaxy_backend.lila_core import agent_execution, agent_workspace
from galaxy_backend.lila_core.agent_execution import AgentExecution
from galaxy_backend.lila_core.agent_planning import AgentPlanProposal, PolicyDenied
from galaxy_backend.lila_core.agent_tasks import AgentGoal, TaskState
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore


async def _approved_workspace_create(tmp_path, *, stop_file=None, relative_path="marker.txt"):
    root = tmp_path / "workspace"
    root.mkdir()
    store = SqliteLilaStore(tmp_path / "core.sqlite3", b"e" * 32)
    roots = {"owner": {"test": root}}
    executor = AgentExecution(store, roots, stop_file=stop_file)
    goal = AgentGoal(
        objective="Create a new empty marker", autonomy="A2", workspace_id="test",
        deliverables=["New marker"], acceptance=["An empty marker exists"],
        evidence=[{"path": relative_path, "check": "created_empty_file"}],
    )
    proposal = AgentPlanProposal(steps=[{
        "id": "marker", "tool_id": "workspace.create_empty", "tool_version": 1,
        "arguments": {"path": relative_path}, "expected_result": "New empty marker",
        "verification": "created_empty_file", "timeout_seconds": 3,
    }])
    task = await store.create_agent_task("owner", "task", goal)
    task = await store.advance_agent_task("owner", task.task_id, task.revision, TaskState.PLANNING)
    task = await executor.save_plan("owner", task, proposal)
    task = await executor.approve("owner", task, task.plan.digest, ttl_seconds=60)
    return executor, roots, task, root / relative_path


@pytest.mark.asyncio
async def test_emergency_stop_blocks_dispatch_and_survives_worker_reopen(tmp_path):
    lock = tmp_path / "emergency-stop"
    executor, roots, task, marker = await _approved_workspace_create(tmp_path, stop_file=lock)
    lock.touch()
    result = await executor.run_next("owner", task.task_id)
    assert result.state is TaskState.QUEUED and not marker.exists()
    reopened = AgentExecution(executor.store, roots, stop_file=lock)
    assert (await reopened.run_next("owner", task.task_id)).revision == result.revision
    with pytest.raises(PolicyDenied):
        reopened.policy.grant(
            owner="owner", task_id=str(task.task_id), goal=task.goal, plan=task.plan,
            step_ids=["marker"], now_ms=agent_execution._now_ms(), ttl_seconds=60,
        )


@pytest.mark.asyncio
async def test_completed_write_without_receipt_is_unknown_and_never_replayed(tmp_path, monkeypatch):
    executor, roots, task, marker = await _approved_workspace_create(tmp_path)
    real_observe = agent_execution.observe_workspace
    calls = []

    def interrupt_after_write(*args, **kwargs):
        calls.append("dispatch")
        real_observe(*args, **kwargs)
        raise TimeoutError

    monkeypatch.setattr(agent_execution, "observe_workspace", interrupt_after_write)
    result = await executor.run_next("owner", task.task_id)
    assert marker.read_bytes() == b""
    assert result.state is TaskState.OUTCOME_UNKNOWN and result.grant is None
    assert result.active_step == "marker" and not result.checkpoints
    reopened = AgentExecution(executor.store, roots)
    unchanged = await reopened.run_next("owner", task.task_id)
    assert unchanged == result and calls == ["dispatch"]


@pytest.mark.asyncio
async def test_cancelled_in_flight_create_records_uncertainty(tmp_path, monkeypatch):
    executor, _, task, marker = await _approved_workspace_create(tmp_path)
    ready = asyncio.Event()
    release = asyncio.Event()
    check = executor._assert_current

    async def hold(owner, snapshot):
        ready.set()
        await release.wait()
        return await check(owner, snapshot)

    monkeypatch.setattr(executor, "_assert_current", hold)
    pending = asyncio.create_task(executor.run_next("owner", task.task_id))
    try:
        await asyncio.wait_for(ready.wait(), 3)
        active = await executor.store.get_agent_task("owner", task.task_id)
        stopped = await executor.store.cancel_agent_task("owner", task.task_id, active.revision)
        assert stopped.state is TaskState.OUTCOME_UNKNOWN and stopped.grant is None
    finally:
        release.set()
        await asyncio.gather(pending, return_exceptions=True)
    assert not marker.exists()


@pytest.mark.asyncio
async def test_cancellation_committed_during_parent_resolution_prevents_create(tmp_path, monkeypatch):
    executor, _, task, marker = await _approved_workspace_create(tmp_path)
    held, proceed = Event(), Event()
    name = "_windows_target" if os.name == "nt" else "_posix_target"
    original = getattr(agent_workspace, name)

    @contextmanager
    def pin(root, parts):
        with original(root, parts) as target:
            held.set()
            assert proceed.wait(5)
            yield target

    monkeypatch.setattr(agent_workspace, name, pin)
    pending = asyncio.create_task(executor.run_next("owner", task.task_id))
    try:
        assert await asyncio.to_thread(held.wait, 3)
        task = await executor.store.get_agent_task("owner", task.task_id)
        cancelled = await executor.store.cancel_agent_task("owner", task.task_id, task.revision)
        assert cancelled.state is TaskState.OUTCOME_UNKNOWN
    finally:
        proceed.set()
        await asyncio.gather(pending, return_exceptions=True)
    assert not marker.exists()


@pytest.mark.asyncio
async def test_missing_creation_parent_is_a_definite_failure(tmp_path):
    executor, _, task, marker = await _approved_workspace_create(tmp_path, relative_path="missing/marker.txt")
    result = await executor.run_next("owner", task.task_id)
    assert result.state is TaskState.FAILED and result.error_code == "tool"
    assert not marker.exists()


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.asyncio
async def test_create_verifies_receipt_and_never_replaces_existing_file(tmp_path, existing):
    executor, _, task, marker = await _approved_workspace_create(tmp_path)
    if existing:
        marker.write_bytes(b"keep")
    result = await executor.run_next("owner", task.task_id)
    if existing:
        assert result.state is TaskState.FAILED and result.error_code == "tool"
        assert marker.read_bytes() == b"keep"
    else:
        assert result.state is TaskState.VERIFYING
        assert result.checkpoints[0].observation.created and marker.read_bytes() == b""
        assert (await executor.run_next("owner", task.task_id)).state is TaskState.COMPLETED
