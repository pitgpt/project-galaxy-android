import pytest

from galaxy_backend.lila_core import agent_runtime
from galaxy_backend.lila_core.agent_execution import AgentExecution
from galaxy_backend.lila_core.agent_planning import AgentPlanProposal
from galaxy_backend.lila_core.agent_runtime import AgentRuntime
from galaxy_backend.lila_core.agent_tasks import AgentGoal, TaskState
from galaxy_backend.lila_core.openai_compatible import ModelProviderUnavailable
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore


@pytest.mark.asyncio
async def test_transient_local_model_failure_retries_after_reopen_without_duplicate_dispatch(tmp_path, monkeypatch):
    class Planner:
        def __init__(self):
            self.calls = 0

        async def propose(self, owner, task):
            self.calls += 1
            if self.calls == 1:
                raise ModelProviderUnavailable("temporary synthetic failure")
            return AgentPlanProposal(steps=[{
                "id": "inventory", "tool_id": "workspace.inspect", "tool_version": 1, "arguments": {"path": "."},
                "expected_result": "Directory", "verification": "directory", "timeout_seconds": 2,
            }])

    planner = Planner()
    key = b"p" * 32
    path = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(path, key)
    roots = {"owner": {}}
    runtime = AgentRuntime(AgentExecution(store, roots), planner)
    task = await store.create_agent_task(
        "owner", "create",
        AgentGoal(objective="Plan inventory", deliverables=["Plan"], acceptance=["One supported step"]),
    )
    await runtime._plan("owner", task)
    retry = await store.get_agent_task("owner", task.task_id)
    assert retry.state is TaskState.PLANNING and retry.lease_id is None and retry.planning_attempts == 1

    reopened_store = SqliteLilaStore(path, key)
    restarted = AgentRuntime(AgentExecution(reopened_store, roots), planner)
    await restarted._plan("owner", retry)
    assert planner.calls == 1
    monkeypatch.setattr(agent_runtime, "_now_ms", lambda: retry.retry_after_ms)
    await restarted._plan("owner", retry)
    planned = await reopened_store.get_agent_task("owner", task.task_id)
    assert planned.state is TaskState.PLANNED and planned.planning_attempts == 2
    assert not planned.checkpoints and planned.grant is None
