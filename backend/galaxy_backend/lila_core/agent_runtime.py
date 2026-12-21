"""Core task worker composition. All effects go through AgentExecution."""

import asyncio
import json
import logging
import re
import sqlite3
from pathlib import Path
from uuid import uuid4

from .adapters import ModelAdapterContractError, ModelProviderConnectionUnavailable, ModelProviderRejected
from .agent_execution import AgentExecution, _now_ms
from .agent_model_planner import AgentModelPlanner, PreparedAgentPlan
from .agent_planning import PlanRejected, TOOL_CONTRACTS
from .agent_state import TaskSnapshot
from .agent_tasks import TaskConflict, TaskState
from .openai_compatible import ModelProviderConfigurationError, ModelProviderUnavailable

_LOG = logging.getLogger(__name__)


def workspace_configuration(raw: str) -> dict[str, dict[str, Path]]:
    if len(raw.encode("utf-8")) > 16384:
        raise ValueError("Task workspace configuration exceeds its size limit")
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError("Invalid task workspace configuration") from None
    if not isinstance(payload, dict) or len(payload) > 16:
        raise ValueError("Invalid task owner list")
    result: dict[str, dict[str, Path]] = {}
    for owner, workspaces in payload.items():
        if not owner.strip() or len(owner) > 256 or not isinstance(workspaces, dict) or len(workspaces) > 8:
            raise ValueError("Invalid task workspace owner")
        result[owner] = {}
        for workspace_id, location in workspaces.items():
            if not isinstance(location, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,96}", workspace_id):
                raise ValueError("Invalid task workspace entry")
            path = Path(location)
            if not path.is_absolute() or len(path.parts) < 2 or ".." in path.parts:
                raise ValueError("Task workspaces must be explicitly configured absolute directories")
            result[owner][workspace_id] = path
    return result


class AgentRuntime:
    def __init__(self, executor: AgentExecution, planner: AgentModelPlanner) -> None:
        self.execution = executor
        self.planner = planner
        self._wake = asyncio.Event()

    def wake(self) -> None:
        self._wake.set()

    async def change(
        self, owner: str, task: TaskSnapshot, state: TaskState, **fields,
    ) -> TaskSnapshot:
        def transition(current):
            if state in {TaskState.CANCELLED, TaskState.PAUSED, TaskState.AWAITING_APPROVAL}:
                return current.interrupt_changes(state, **fields)
            return {"state": state, **fields}

        record = await self.execution.store.mutate_agent_task(owner, task.task_id, task.revision, transition)
        self.wake()
        return record

    async def request_replan(self, owner: str, task: TaskSnapshot) -> TaskSnapshot:
        if task.planning_attempts >= 3:
            raise TaskConflict("Task planning attempts are exhausted")
        if task.plan is not None and task.checkpoints and any(
            TOOL_CONTRACTS[step.tool_id].side_effects != "none"
            for step in task.plan.steps[:len(task.checkpoints)]
            if step.tool_id in TOOL_CONTRACTS
        ):
            raise TaskConflict("Replanning cannot discard a verified effect")
        return await self.change(
            owner, task, TaskState.PLANNING, grant=None, active_step=None, attempts=0,
            checkpoints=[], lease_id=None, lease_expires_ms=0, retry_after_ms=0,
        )

    async def _plan(self, owner: str, task: TaskSnapshot) -> None:
        now = _now_ms()
        if task.retry_after_ms > now or (task.lease_id is not None and task.lease_expires_ms > now):
            return
        if task.planning_attempts >= 3:
            await self.change(owner, task, TaskState.FAILED, error_code="planner", lease_id=None, lease_expires_ms=0)
            return
        deadline = task.planning_deadline_ms or now + task.goal.budget.seconds * 1000
        if deadline <= now:
            await self.change(owner, task, TaskState.FAILED, error_code="budget", lease_id=None, lease_expires_ms=0)
            return
        timeout = min(45, (deadline - now) / 1000)
        task = await self.change(
            owner, task, TaskState.PLANNING, lease_id=uuid4(), lease_expires_ms=now + int(timeout * 1000) + 5000,
            planning_attempts=task.planning_attempts + 1, planning_deadline_ms=deadline, retry_after_ms=0,
        )
        try:
            async with asyncio.timeout(timeout):
                prepared = await self.planner.propose(owner, task)
            if isinstance(prepared, PreparedAgentPlan):
                await self.execution.save_plan(owner, task, prepared.proposal, planning_lesson=prepared.planning_lesson)
            else:
                await self.execution.save_plan(owner, task, prepared)
        except (ModelProviderUnavailable, ModelProviderConnectionUnavailable, TimeoutError):
            retry_at = _now_ms() + 1000 * (2 ** task.planning_attempts)
            if task.planning_attempts < 3 and retry_at < deadline:
                await self.change(
                    owner, task, TaskState.PLANNING, lease_id=None, lease_expires_ms=0,
                    retry_after_ms=retry_at, error_code="provider_retry",
                )
                return
            await self.change(owner, task, TaskState.FAILED, error_code="planner", lease_id=None, lease_expires_ms=0)
        except (
            PlanRejected, ModelProviderRejected, ModelAdapterContractError, ModelProviderConfigurationError,
        ) as exc:
            if isinstance(exc, PlanRejected):
                _LOG.debug("Core agent planner rejected a proposal: %s", exc)
            else:
                _LOG.debug("Core agent planner failed: %s", type(exc).__name__)
            await self.change(owner, task, TaskState.FAILED, error_code="planner", lease_id=None, lease_expires_ms=0)

    async def worker(self) -> None:
        states = {
            TaskState.CREATED, TaskState.PLANNING, TaskState.QUEUED,
            TaskState.RUNNING, TaskState.VERIFYING, TaskState.INTERRUPTED,
        }
        cursors = {owner: None for owner in self.execution.roots}
        while True:
            self._wake.clear()
            progressed = False
            retry_pending = False
            for owner in cursors:
                try:
                    records = await self.execution.store.list_agent_tasks(owner, limit=32, cursor=cursors[owner])
                    cursors[owner] = records[-1].task_id if len(records) == 32 else None
                    for task in sorted(records, key=lambda record: -record.goal.priority):
                        if task.state not in states:
                            continue
                        try:
                            if task.state in {TaskState.CREATED, TaskState.PLANNING}:
                                await self._plan(owner, task)
                            else:
                                advanced = await self.execution.run_next(owner, task.task_id)
                                if advanced.revision != task.revision:
                                    progressed |= (
                                        len(advanced.checkpoints) > len(task.checkpoints)
                                        or advanced.state in {TaskState.VERIFYING, TaskState.COMPLETED}
                                    )
                                    retry_pending |= advanced.state in states and advanced.error_code is not None
                        except (TaskConflict, LookupError):
                            continue  # Another worker or an owner control won the revision.
                except (OSError, sqlite3.Error, RuntimeError, ValueError):
                    _LOG.warning("Core agent task worker could not advance its queue")
            if progressed and not retry_pending:
                await asyncio.sleep(0)
                continue
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=1)
            except TimeoutError:
                continue
