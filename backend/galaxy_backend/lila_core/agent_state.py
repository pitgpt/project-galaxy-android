"""Authenticated task snapshots, execution checkpoints and completion guards."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from .agent_planning import AgentPlan, StepGrant
from .agent_tasks import AgentContract, AgentGoal, TASK_TRANSITIONS, TaskConflict, TaskKey, TaskState
from .agent_workspace import WorkspaceObservation


class StepCheckpoint(AgentContract):
    step_id: TaskKey
    observation: WorkspaceObservation


class TaskView(AgentContract):
    task_id: UUID
    identity_id: UUID
    identity_revision: int = Field(ge=1)
    revision: int = Field(ge=1)
    recorded_at_ms: int = Field(ge=0)
    state: TaskState
    goal: AgentGoal
    plan: AgentPlan | None = None
    project_image_id: str | None = Field(default=None, pattern=r"^sha256:[a-f0-9]{64}$")
    checkpoints: list[StepCheckpoint] = Field(default_factory=list, max_length=16)
    active_step: TaskKey | None = None
    last_observation: WorkspaceObservation | None = None
    error_code: Literal[
        "interrupted", "budget", "policy", "tool", "verification", "planner", "dependencies",
        "ambiguous_effect", "provider_retry",
    ] | None = None


class TaskSnapshot(TaskView):
    grant: StepGrant | None = None
    lease_id: UUID | None = None
    lease_expires_ms: int = Field(default=0, ge=0)
    lease_effect: Literal["none", "workspace_create"] = "none"
    deadline_ms: int = Field(default=0, ge=0)
    attempts: int = Field(default=0, ge=0, le=3)
    planning_attempts: int = Field(default=0, ge=0, le=3)
    planning_deadline_ms: int = Field(default=0, ge=0)
    retry_after_ms: int = Field(default=0, ge=0)

    def evidence_is_complete(self) -> bool:
        if self.plan is None or self.active_step is not None or (
            [checkpoint.step_id for checkpoint in self.checkpoints] != [step.id for step in self.plan.steps]
        ):
            return False
        if not self.goal.evidence or len(self.goal.evidence) != len(self.goal.acceptance):
            return False
        project_hashes = {
            entry.observation.sha256 for entry in self.checkpoints if entry.observation.sandbox_image is not None
        }
        if len(project_hashes) > 1 or None in project_hashes:
            return False
        for requirement in self.goal.evidence:
            if not any(
                requirement.path == step.arguments.path and requirement.check == step.verification
                and (requirement.check not in {"exit_zero", "project_build", "project_tests"}
                     or checkpoint.observation.exit_code == 0)
                and (requirement.check != "created_empty_file" or checkpoint.observation.created)
                and (
                    requirement.check != "sha256" or requirement.expected_sha256 is None
                    or requirement.expected_sha256 == checkpoint.observation.sha256
                )
                for step, checkpoint in zip(self.plan.steps, self.checkpoints, strict=True)
            ):
                return False
        return True

    def interrupt_changes(self, requested: TaskState, **fields) -> dict:
        if self.lease_id is not None and self.lease_effect != "none":
            return {
                "state": TaskState.OUTCOME_UNKNOWN, "grant": None, "lease_id": None, "lease_expires_ms": 0,
                "lease_effect": "none", "error_code": "ambiguous_effect",
            }
        return {"state": requested, **fields}


def check_successor(previous: TaskSnapshot, record: TaskSnapshot) -> None:
    if (
        record.revision != previous.revision + 1
        or record.goal != previous.goal
        or record.identity_id != previous.identity_id
        or record.identity_revision != previous.identity_revision
        or record.task_id != previous.task_id
    ):
        raise TaskConflict("Task identity, goal or revision is inconsistent")
    if record.state == previous.state:
        allowed = {TaskState.PLANNING, TaskState.RUNNING, TaskState.VERIFYING}
        if record.state not in allowed:
            raise TaskConflict("Task state does not allow checkpoints")
    elif record.state not in TASK_TRANSITIONS.get(previous.state, ()):
        raise TaskConflict("Task transition is not available")
    if record.state is TaskState.COMPLETED and not record.evidence_is_complete():
        raise TaskConflict("Completion requires verified evidence")
