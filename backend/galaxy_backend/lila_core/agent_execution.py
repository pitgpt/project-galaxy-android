"""Sequential execution of authorized Core tasks with durable claims and evidence."""

import asyncio
import hashlib
import os
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from uuid import UUID, uuid4

from .agent_planning import (
    AgentPlanProposal, PlanRejected, PolicyDenied, PolicyGate, TOOL_CONTRACTS, validate_plan,
)
from .agent_state import StepCheckpoint, TaskSnapshot
from .agent_tasks import PlanningLessonRef, TaskConflict, TaskState
from .agent_workspace import ToolNotApplied, ToolRejected, observe_workspace, verify_observation
from .agent_project import DockerProjectRunner, project_snapshot
from .sqlite_store import SqliteLilaStore


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


class AgentExecution:
    def __init__(
        self, store: SqliteLilaStore, roots: dict[str, dict[str, Path]], *, stop_file: Path | None = None,
        project_runner: DockerProjectRunner | None = None,
    ) -> None:
        self.store = store
        self.project_runner = project_runner
        self.roots = {owner: dict(workspaces) for owner, workspaces in roots.items()}
        if stop_file is not None:
            if (
                not stop_file.is_absolute() or ".." in stop_file.parts or len(stop_file.parts) < 2
                or (os.name == "nt" and len(stop_file.drive) != 2)
                or any(stop_file.is_relative_to(path) for workspaces in roots.values() for path in workspaces.values())
            ):
                raise ValueError("The emergency stop file must be absolute and outside tool workspaces")
        self.policy = PolicyGate({
            owner: {key: str(path) for key, path in workspaces.items()}
            for owner, workspaces in roots.items()
        }, stop_file=stop_file, project_image=project_runner.image_id if project_runner else None)

    async def _change(self, owner: str, task: TaskSnapshot, **changes) -> TaskSnapshot:
        return await self.store.mutate_agent_task(owner, task.task_id, task.revision, lambda _: changes)

    async def save_plan(
        self, owner: str, task: TaskSnapshot, proposal: AgentPlanProposal,
        *, planning_lesson: PlanningLessonRef | None = None,
    ) -> TaskSnapshot:
        if planning_lesson is not None and (
            await self.store.agent_planning_lesson(owner, task.goal, self.policy.workspace_binding(owner, task.goal.workspace_id)) != planning_lesson
        ):
            raise PlanRejected("Planning lesson is no longer active")
        plan = validate_plan(
            task.goal, proposal, revision=1 if task.plan is None else task.plan.revision + 1,
            plan_id=None if task.plan is None else task.plan.plan_id,
            planning_lesson=planning_lesson,
            recovery_generation=await self.store.agent_recovery_generation() if planning_lesson is not None else None,
        )
        runs_project = any(
            TOOL_CONTRACTS[step.tool_id].capability == "workspace.project" for step in plan.steps
        )
        if self.project_runner is None and runs_project:
            raise PlanRejected("Project isolation is not enabled")
        planned_acceptance = {(step.arguments.path, step.verification) for step in plan.steps}
        if any((requirement.path, requirement.check) not in planned_acceptance for requirement in task.goal.evidence):
            raise PlanRejected("Plan omits owner-supplied evidence requirements")
        return await self._change(
            owner, task, state=TaskState.PLANNED if task.goal.autonomy == "A0" else TaskState.AWAITING_APPROVAL,
            plan=plan, grant=None, project_image_id=self.project_runner.image_id if runs_project else None,
            checkpoints=[], active_step=None, attempts=0,
            lease_id=None, lease_expires_ms=0, lease_effect="none", retry_after_ms=0, error_code=None,
        )

    async def approve(
        self, owner: str, task: TaskSnapshot, digest: str, *, ttl_seconds: int,
    ) -> TaskSnapshot:
        if task.state is not TaskState.AWAITING_APPROVAL or task.plan is None or task.plan.digest != digest:
            raise TaskConflict("Approval no longer matches the current task plan")
        if task.plan.planning_lesson is not None and (
            task.plan.recovery_generation != await self.store.agent_recovery_generation()
            or await self.store.agent_planning_lesson(owner, task.goal, self.policy.workspace_binding(owner, task.goal.workspace_id)) != task.plan.planning_lesson
        ):
            raise TaskConflict("Planning lesson is no longer active; replan before approval")
        if not task.goal.evidence or len(task.goal.acceptance) != len(task.goal.evidence):
            raise PlanRejected("Executable tasks require explicit evidence for each acceptance criterion")
        if task.project_image_id is not None and (
            self.project_runner is None or self.project_runner.image_id != task.project_image_id
        ):
            raise TaskConflict("The configured project runner changed; review a new plan")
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
        if task.lease_id is not None and task.lease_effect != "none" and task.lease_expires_ms <= now:
            return await self._unknown(owner, task)
        if self.policy.is_stopped():
            return task
        if task.state is TaskState.INTERRUPTED and task.plan is not None and task.grant is not None:
            task = await self._change(
                owner, task, state=TaskState.QUEUED, active_step=None, lease_id=None, lease_expires_ms=0,
            )
        if task.state not in {TaskState.QUEUED, TaskState.RUNNING} or task.plan is None:
            return task
        if task.lease_id is not None and task.lease_expires_ms > now:
            return task
        if task.plan.planning_lesson is not None and (
            task.plan.recovery_generation != await self.store.agent_recovery_generation()
            or await self.store.agent_planning_lesson(owner, task.goal, self.policy.workspace_binding(owner, task.goal.workspace_id)) != task.plan.planning_lesson
        ):
            return await self._fail(owner, task, "policy")
        if task.deadline_ms and now >= task.deadline_ms:
            return await self._fail(owner, task, "budget")
        if len(task.checkpoints) == len(task.plan.steps):
            return await self._change(owner, task, state=TaskState.VERIFYING, active_step=None)
        step = task.plan.steps[len(task.checkpoints)]
        contract = TOOL_CONTRACTS.get(step.tool_id)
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
        assert contract is not None  # The policy gate verifies the versioned contract.
        waiting_for_dependency = False
        for dependency in task.goal.dependencies:
            parent = await self.store.get_agent_task(owner, dependency)
            if parent is None:
                return await self._fail(owner, task, "dependencies")
            if parent.state is TaskState.COMPLETED:
                continue
            if parent.state not in {
                TaskState.QUEUED, TaskState.RUNNING, TaskState.VERIFYING, TaskState.INTERRUPTED,
            }:
                return await self._fail(owner, task, "dependencies")
            waiting_for_dependency = True
        if waiting_for_dependency:
            return task
        deadline = task.deadline_ms or now + task.goal.budget.seconds * 1000
        lease = uuid4()
        task = await self._change(
            owner, task, state=TaskState.RUNNING, active_step=step.id, lease_id=lease,
            lease_expires_ms=min(deadline, now + step.timeout_seconds * 1000) + 5000,
            lease_effect=contract.side_effects, deadline_ms=deadline, attempts=task.attempts + 1, error_code=None,
        )
        # A concurrent revocation, cancellation or pause before dispatch must win.
        await self._assert_current(owner, task)
        workspace = self.roots[owner][task.goal.workspace_id]
        dispatched = False
        try:
            self.policy.authorize(
                owner=owner, task_id=str(task_id), goal=task.goal, plan=task.plan,
                step=step, grant=task.grant, now_ms=_now_ms(),
            )
            step_timeout = min(step.timeout_seconds, max(0, deadline - _now_ms()) / 1000)
            step_deadline = time.monotonic() + step_timeout
            async with asyncio.timeout(step_timeout):
                dispatched = True
                observed = await asyncio.to_thread(
                    self._observe, owner, task, workspace, step.tool_id, step.arguments,
                    step_deadline=step_deadline,
                )
                await self._assert_current(owner, task)
                self.policy.authorize(
                    owner=owner, task_id=str(task_id), goal=task.goal, plan=task.plan,
                    step=step, grant=task.grant, now_ms=_now_ms(),
                )
                verified = await asyncio.to_thread(
                    self._verify, workspace, step.tool_id, step.arguments, step.verification, observed, step_deadline,
                    expected_git_commit=task.goal.project_git_commit,
                )
                self.policy.authorize(
                    owner=owner, task_id=str(task_id), goal=task.goal, plan=task.plan,
                    step=step, grant=task.grant, now_ms=_now_ms(),
                )
        except PolicyDenied:
            if dispatched and task.lease_effect != "none":
                return await self._unknown(owner, task)
            return await self._fail(owner, task, "policy")
        except ToolNotApplied:
            return await self._fail(owner, task, "tool")
        except (ToolRejected, TimeoutError):
            if task.lease_effect != "none":
                return await self._unknown(owner, task)
            if task.attempts <= step.retry_limit and _now_ms() < deadline:
                return await self._change(
                    owner, task, active_step=None, lease_id=None, lease_expires_ms=0, error_code="tool",
                )
            return await self._fail(owner, task, "tool")
        if not verified:
            if task.lease_effect != "none":
                return await self._unknown(owner, task)
            return await self._change(
                owner, task, state=TaskState.FAILED, active_step=None, lease_id=None,
                lease_expires_ms=0, grant=None, error_code="verification", last_observation=observed,
            )
        checkpoints = [*task.checkpoints, StepCheckpoint(step_id=step.id, observation=observed)]
        state = TaskState.VERIFYING if len(checkpoints) == len(task.plan.steps) else TaskState.RUNNING
        return await self._change(
            owner, task, state=state, checkpoints=checkpoints,
            active_step=None, lease_id=None, lease_expires_ms=0, lease_effect="none", attempts=0, error_code=None,
        )

    def _observe(self, owner, task, workspace, tool_id, arguments, *, step_deadline):
        def stopped_by_policy():
            now = _now_ms()
            return (
                self.policy.is_stopped() or task.grant is None or now >= task.grant.expires_ms
                or now >= task.deadline_ms or time.monotonic() >= step_deadline
            )

        effect_guard_held = False

        def stopped():
            return stopped_by_policy() or (not effect_guard_held and not self.store.agent_claim_is_current(
                owner, task.task_id, task.revision, task.lease_id,
            ))

        @contextmanager
        def effect_guard():
            nonlocal effect_guard_held
            with self.store.guard_agent_effect(owner, task.task_id, task.revision, task.lease_id) as current:
                if not current or stopped_by_policy():
                    raise ToolNotApplied("Execution is stopped")
                effect_guard_held = True
                try:
                    yield
                finally:
                    effect_guard_held = False

        if stopped():
            raise ToolNotApplied("Execution is stopped")
        if TOOL_CONTRACTS[tool_id].capability == "workspace.project":
            if self.project_runner is None:
                raise ToolNotApplied("Project isolation is not enabled")
            commit = task.goal.project_git_commit
            snapshot = project_snapshot(workspace, stopped, expected_git_commit=commit)
            fingerprint = hashlib.sha256(snapshot).hexdigest()
            if any(
                item.observation.sandbox_image is not None and item.observation.sha256 != fingerprint
                for item in task.checkpoints
            ):
                raise ToolNotApplied("Project changed after a verified command")
            if stopped():
                raise ToolNotApplied("Project operation stopped")
            result = self.project_runner.run(
                tool_id, snapshot, timeout=step_deadline - time.monotonic(), stop_requested=stopped,
                dispatch_guard=effect_guard if task.plan.planning_lesson is not None else nullcontext,
            )
            return result.model_copy(update={"project_git_commit": commit})
        return observe_workspace(
            workspace, tool_id, arguments, timeout_seconds=max(0, step_deadline - time.monotonic()),
            stop_requested=stopped,
            effect_guard=effect_guard if task.plan.planning_lesson is not None or tool_id == "workspace.create_empty" else nullcontext,
        )

    def _verify(self, workspace, tool_id, arguments, criterion, observed, step_deadline, *, expected_git_commit):
        if TOOL_CONTRACTS[tool_id].capability == "workspace.project":
            return (
                self.project_runner is not None
                and observed.project_git_commit == expected_git_commit
                and self.project_runner.verifies(
                    observed, project_snapshot(
                        workspace, lambda: time.monotonic() >= step_deadline, expected_git_commit=expected_git_commit,
                    ),
                )
            )
        return verify_observation(workspace, tool_id, arguments, criterion, observed)

    async def _unknown(self, owner: str, task: TaskSnapshot) -> TaskSnapshot:
        return await self._change(owner, task, **task.interrupt_changes(TaskState.OUTCOME_UNKNOWN))

    async def _assert_current(self, owner: str, task: TaskSnapshot) -> None:
        current = await self.store.get_agent_task(owner, task.task_id)
        if current is None or current.revision != task.revision:
            raise TaskConflict("Task changed before tool dispatch")

    async def _fail(self, owner: str, task: TaskSnapshot, code: str) -> TaskSnapshot:
        return await self._change(
            owner, task, state=TaskState.FAILED, active_step=None, lease_id=None,
            lease_expires_ms=0, lease_effect="none", grant=None, error_code=code,
        )
