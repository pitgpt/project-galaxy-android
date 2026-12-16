"""Authenticated task snapshots, execution checkpoints and completion guards."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from .agent_planning import AgentPlan, StepGrant
from .agent_tasks import (
    AgentContract, AgentGoal, PROJECT_CHECKS, TASK_TRANSITIONS, TaskConflict, TaskEvidenceRequirement, TaskKey,
    TaskState,
)
from .agent_workspace import GitInfo, WorkspaceObservation


class StepCheckpoint(AgentContract):
    step_id: TaskKey
    observation: WorkspaceObservation


def observation_matches_requirement(requirement: TaskEvidenceRequirement, observation: WorkspaceObservation) -> bool:
    if requirement.check in PROJECT_CHECKS:
        return observation.exit_code == 0 and (
            requirement.expected_git_commit is None or observation.project_git_commit == requirement.expected_git_commit
        )
    if requirement.check == "exit_zero":
        return observation.exit_code == 0
    if requirement.check == "created_empty_file":
        return observation.created
    if requirement.check == "sha256" and requirement.expected_sha256 is not None:
        return observation.sha256 == requirement.expected_sha256
    if requirement.expected_git_commit is not None:
        return isinstance(observation.git, GitInfo) and observation.git.head == requirement.expected_git_commit
    return True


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
                and observation_matches_requirement(requirement, checkpoint.observation)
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
