"""Versioned contracts for owner-scoped Core tasks."""

from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


TaskText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
TaskKey = Annotated[str, StringConstraints(min_length=1, max_length=96, pattern=r"^[a-zA-Z0-9._-]+$")]
PROJECT_CHECKS = frozenset({"project_build", "project_tests"})


class AgentContract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class ProjectLessonRef(AgentContract):
    lesson_id: UUID
    revision: int = Field(ge=1)


class WorkspaceLessonRef(ProjectLessonRef):
    workspace_binding: str = Field(pattern=r"^[a-f0-9]{64}$")


PlanningLessonRef = WorkspaceLessonRef | ProjectLessonRef


class TaskBudget(AgentContract):
    seconds: int = Field(default=120, ge=1, le=900)
    tokens: int = Field(default=2048, ge=64, le=8192)
    steps: int = Field(default=8, ge=1, le=16)
    output_bytes: int = Field(default=32768, ge=1, le=262144)


class TaskEvidenceRequirement(AgentContract):
    path: Annotated[str, StringConstraints(min_length=1, max_length=240)]
    check: Literal[
        "directory", "regular_file", "sha256", "exit_zero", "created_empty_file", "git_head", "git_status", "git_diff",
        "project_build", "project_tests",
    ]
    expected_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    expected_git_commit: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}$")

    @model_validator(mode="after")
    def check_git_expectation(self) -> "TaskEvidenceRequirement":
        if self.expected_git_commit is not None and self.check not in PROJECT_CHECKS | {"git_head"}:
            raise ValueError("An exact Git commit requires a Git HEAD or project verification check")
        return self


class AgentGoal(AgentContract):
    protocol_version: Literal[1] = 1
    objective: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)]
    deliverables: list[TaskText] = Field(min_length=1, max_length=8)
    acceptance: list[TaskText] = Field(min_length=1, max_length=8)
    constraints: list[TaskText] = Field(default_factory=list, max_length=8)
    dependencies: list[Annotated[UUID, Field(strict=False)]] = Field(default_factory=list, max_length=8)
    evidence: list[TaskEvidenceRequirement] = Field(default_factory=list, max_length=8)
    workspace_id: TaskKey | None = None
    conversation_id: TaskText | None = Field(default=None, max_length=128)
    autonomy: Literal["A0", "A1", "A2"] = "A0"
    remember_verified_outcome: bool = False
    priority: int = Field(default=0, ge=0, le=9)
    budget: TaskBudget = Field(default_factory=TaskBudget)

    @model_validator(mode="after")
    def check_project_revision(self) -> "AgentGoal":
        commits = {item.expected_git_commit for item in self.evidence if item.check in PROJECT_CHECKS}
        if len(commits - {None}) > 1:
            raise ValueError("Project commands must use one requested Git commit")
        return self

    @property
    def project_git_commit(self) -> str | None:
        return next((
            item.expected_git_commit for item in self.evidence
            if item.check in PROJECT_CHECKS and item.expected_git_commit is not None
        ), None)


class TaskState(StrEnum):
    CREATED = "created"
    PLANNING = "planning"
    PLANNED = "planned"
    AWAITING_APPROVAL = "awaiting_approval"
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"
    OUTCOME_UNKNOWN = "outcome_unknown"


TASK_TRANSITIONS = {
    TaskState.CREATED: {TaskState.PLANNING, TaskState.CANCELLED},
    TaskState.PLANNING: {
        TaskState.PLANNED, TaskState.AWAITING_APPROVAL, TaskState.FAILED, TaskState.INTERRUPTED, TaskState.CANCELLED,
    },
    TaskState.PLANNED: {TaskState.AWAITING_APPROVAL, TaskState.PLANNING, TaskState.CANCELLED},
    TaskState.AWAITING_APPROVAL: {TaskState.QUEUED, TaskState.PLANNING, TaskState.CANCELLED},
    TaskState.QUEUED: {
        TaskState.RUNNING, TaskState.VERIFYING, TaskState.AWAITING_APPROVAL,
        TaskState.PAUSED, TaskState.CANCELLED, TaskState.FAILED,
    },
    TaskState.RUNNING: {
        TaskState.VERIFYING, TaskState.AWAITING_APPROVAL, TaskState.PAUSED, TaskState.FAILED, TaskState.CANCELLED,
        TaskState.INTERRUPTED, TaskState.OUTCOME_UNKNOWN,
    },
    TaskState.PAUSED: {TaskState.QUEUED, TaskState.AWAITING_APPROVAL, TaskState.CANCELLED},
    TaskState.VERIFYING: {
        TaskState.COMPLETED, TaskState.FAILED, TaskState.INTERRUPTED, TaskState.CANCELLED,
    },
    TaskState.INTERRUPTED: {TaskState.PLANNING, TaskState.QUEUED, TaskState.CANCELLED, TaskState.FAILED},
    TaskState.FAILED: {TaskState.PLANNING},
}


class TaskConflict(RuntimeError):
    """The supplied task revision, idempotency key or transition conflicts."""
