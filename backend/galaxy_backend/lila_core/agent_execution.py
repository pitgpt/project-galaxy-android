"""Sequential execution of authorized Core tasks with durable claims and evidence."""

import asyncio
import time
from pathlib import Path
from uuid import UUID, uuid4

from .agent_planning import (
    AgentPlanProposal, PlanRejected, PolicyDenied, PolicyGate, validate_plan,
)
from .agent_state import StepCheckpoint, TaskSnapshot
from .agent_tasks import TaskConflict, TaskState
from .agent_workspace import ToolRejected, observe_workspace, verify_observation
from .sqlite_store import SqliteLilaStore


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


class AgentExecution:
    def __init__(self, store: SqliteLilaStore, roots: dict[str, dict[str, Path]]) -> None:
        self.store = store
        self.roots = {owner: dict(workspaces) for owner, workspaces in roots.items()}
        self.policy = PolicyGate({
            owner: {key: str(path) for key, path in workspaces.items()}
            for owner, workspaces in roots.items()
        })

    async def _change(self, owner: str, task: TaskSnapshot, **changes) -> TaskSnapshot:
        return await self.store.mutate_agent_task(owner, task.task_id, task.revision, lambda _: changes)

    async def save_plan(
        self, owner: str, task: TaskSnapshot, proposal: AgentPlanProposal,
    ) -> TaskSnapshot:
        plan = validate_plan(
            task.goal, proposal, revision=1 if task.plan is None else task.plan.revision + 1,
            plan_id=None if task.plan is None else task.plan.plan_id,
        )
        planned_acceptance = {(step.arguments.path, step.verification) for step in plan.steps}
        if any((requirement.path, requirement.check) not in planned_acceptance for requirement in task.goal.evidence):
            raise PlanRejected("Plan omits owner-supplied evidence requirements")
        return await self._change(
            owner, task, state=TaskState.PLANNED if task.goal.autonomy == "A0" else TaskState.AWAITING_APPROVAL,
            plan=plan, grant=None,
            checkpoints=[], active_step=None, attempts=0,
            lease_id=None, lease_expires_ms=0, error_code=None,
        )

    async def approve(
        self, owner: str, task: TaskSnapshot, digest: str, *, ttl_seconds: int,
    ) -> TaskSnapshot:
        if task.state is not TaskState.AWAITING_APPROVAL or task.plan is None or task.plan.digest != digest:
            raise TaskConflict("Approval no longer matches the current task plan")
        if not task.goal.evidence or len(task.goal.acceptance) != len(task.goal.evidence):
            raise PlanRejected("Executable tasks require explicit evidence for each acceptance criterion")
        grant = self.policy.grant(
            owner=owner, task_id=str(task.task_id), goal=task.goal, plan=task.plan,
            step_ids=[step.id for step in task.plan.steps], now_ms=_now_ms(), ttl_seconds=ttl_seconds,
        )
        return await self._change(owner, task, state=TaskState.QUEUED, grant=grant)

    async def run_next(self, owner: str, task_id: UUID) -> TaskSnapshot:
        task = await self.store.get_agent_task(owner, task_id)
        if task is None:
            raise LookupError("Task not found")
        now = _now_ms()
        if task.state is TaskState.VERIFYING:
            success = task.evidence_is_complete()
            return await self._change(
                owner, task, state=TaskState.COMPLETED if success else TaskState.FAILED,
                error_code=None if success else "verification", grant=None,
            )
        if task.state is TaskState.INTERRUPTED and task.plan is not None and task.grant is not None:
            task = await self._change(
                owner, task, state=TaskState.QUEUED, active_step=None, lease_id=None, lease_expires_ms=0,
            )
        if task.state not in {TaskState.QUEUED, TaskState.RUNNING} or task.plan is None:
            return task
        if task.lease_id is not None and task.lease_expires_ms > now:
            return task
        if task.deadline_ms and now >= task.deadline_ms:
            return await self._fail(owner, task, "budget")
        if len(task.checkpoints) == len(task.plan.steps):
            return await self._change(owner, task, state=TaskState.VERIFYING, active_step=None)
        step = task.plan.steps[len(task.checkpoints)]
        if task.lease_id is not None:
            # Only read-only integrations are registered. Recovery of a write will
            # require a trustworthy effect receipt before taking another action.
            # One restart replay for a read-only step is safe even if no normal
            # tool retries were requested. Total attempts stay bounded.
            if task.attempts >= max(2, step.retry_limit + 1):
                return await self._fail(owner, task, "interrupted")
            return await self._change(
                owner, task, state=TaskState.INTERRUPTED, lease_id=None, lease_expires_ms=0,
                active_step=None, error_code="interrupted",
            )
        try:
            self.policy.authorize(
                owner=owner, task_id=str(task_id), goal=task.goal, plan=task.plan,
                step=step, grant=task.grant, now_ms=now,
            )
        except PolicyDenied:
            return await self._fail(owner, task, "policy")
        for dependency in task.goal.dependencies:
            parent = await self.store.get_agent_task(owner, dependency)
            if parent is None or parent.state is not TaskState.COMPLETED:
                return await self._fail(owner, task, "dependencies")
        deadline = task.deadline_ms or now + task.goal.budget.seconds * 1000
        lease = uuid4()
        task = await self._change(
            owner, task, state=TaskState.RUNNING, active_step=step.id, lease_id=lease,
            lease_expires_ms=min(deadline, now + step.timeout_seconds * 1000) + 5000,
            deadline_ms=deadline, attempts=task.attempts + 1, error_code=None,
        )
        # A concurrent revocation, cancellation or pause before dispatch must win.
        await self._assert_current(owner, task)
        workspace = self.roots[owner][task.goal.workspace_id]
        try:
            self.policy.authorize(
                owner=owner, task_id=str(task_id), goal=task.goal, plan=task.plan,
                step=step, grant=task.grant, now_ms=_now_ms(),
            )
            async with asyncio.timeout(min(step.timeout_seconds, max(0, deadline - _now_ms()) / 1000)):
                observed = await asyncio.to_thread(
                    observe_workspace, workspace, step.tool_id, step.arguments,
                    timeout_seconds=min(step.timeout_seconds, max(0, deadline - _now_ms()) / 1000),
                )
                await self._assert_current(owner, task)
                self.policy.authorize(
                    owner=owner, task_id=str(task_id), goal=task.goal, plan=task.plan,
                    step=step, grant=task.grant, now_ms=_now_ms(),
                )
                verified = await asyncio.to_thread(
                    verify_observation, workspace, step.tool_id, step.arguments, step.verification, observed,
                )
        except PolicyDenied:
            return await self._fail(owner, task, "policy")
        except (ToolRejected, TimeoutError):
            if task.attempts <= step.retry_limit and _now_ms() < deadline:
                return await self._change(
                    owner, task, active_step=None, lease_id=None, lease_expires_ms=0, error_code="tool",
                )
            return await self._fail(owner, task, "tool")
        if not verified:
            return await self._change(
                owner, task, state=TaskState.FAILED, active_step=None, lease_id=None,
                lease_expires_ms=0, grant=None, error_code="verification", last_observation=observed,
            )
        checkpoints = [*task.checkpoints, StepCheckpoint(step_id=step.id, observation=observed)]
        state = TaskState.VERIFYING if len(checkpoints) == len(task.plan.steps) else TaskState.RUNNING
        return await self._change(
            owner, task, state=state, checkpoints=checkpoints,
            active_step=None, lease_id=None, lease_expires_ms=0, attempts=0, error_code=None,
        )

    async def _assert_current(self, owner: str, task: TaskSnapshot) -> None:
        current = await self.store.get_agent_task(owner, task.task_id)
        if current is None or current.revision != task.revision:
            raise TaskConflict("Task changed before tool dispatch")

    async def _fail(self, owner: str, task: TaskSnapshot, code: str) -> TaskSnapshot:
        return await self._change(
            owner, task, state=TaskState.FAILED, active_step=None, lease_id=None,
            lease_expires_ms=0, grant=None, error_code=code,
        )
