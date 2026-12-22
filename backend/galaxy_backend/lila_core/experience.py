"""Evidence-backed outcome records for the Core learning cycle."""

from typing import Annotated, Literal
from uuid import UUID, uuid5

from pydantic import Field, StringConstraints, model_validator

from .agent_state import TaskSnapshot, observation_matches_requirement
from .agent_tasks import AgentContract, TaskEvidenceRequirement, TaskKey, TaskState
from .agent_workspace import GitInfo


_EXPERIENCE_NAMESPACE = UUID("58b1f111-efeb-4bc5-8e85-aec0cd82fd7e")
AGENT_EXPERIENCE_STATES = frozenset({
    TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED,
    TaskState.INTERRUPTED, TaskState.OUTCOME_UNKNOWN,
})


class ChatFeedback(AgentContract):
    conversation_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    assistant_sequence: int = Field(ge=2, le=2**63 - 1)
    verdict: Literal["helpful", "unhelpful", "correction"]
    correction_sequence: int | None = Field(default=None, ge=3, le=2**63 - 1)

    @model_validator(mode="after")
    def check_correction_source(self) -> "ChatFeedback":
        if self.verdict == "correction":
            if self.correction_sequence is None or self.correction_sequence <= self.assistant_sequence:
                raise ValueError("A correction must refer to a later user message")
        elif self.correction_sequence is not None:
            raise ValueError("Only a correction can reference a supporting user message")
        return self


class ChatExperience(ChatFeedback):
    protocol_version: Literal[1] = 1
    experience_id: UUID
    identity_id: UUID
    feedback_identity_revision: int = Field(ge=1)
    recorded_at_ms: int = Field(ge=0)


def chat_experience_id(owner_key: str, feedback: ChatFeedback) -> UUID:
    event = feedback.model_dump_json(include=set(ChatFeedback.model_fields))
    return uuid5(_EXPERIENCE_NAMESPACE, f"chat:{owner_key}:{event}")


class ExperienceCheck(AgentContract):
    criterion_index: int = Field(ge=0, lt=8)
    check: str
    step_id: TaskKey | None = None
    assessment: Literal["satisfied", "mismatch", "not_observed"]
    expected_sha256: str | None = None
    observed_sha256: str | None = None
    expected_git_commit: str | None = None
    observed_git_commit: str | None = None


class TaskExperience(AgentContract):
    protocol_version: Literal[1] = 1
    experience_id: UUID
    source_id: UUID
    source_revision: int = Field(ge=1)
    identity_id: UUID
    identity_revision: int = Field(ge=1)
    recorded_at_ms: int = Field(ge=0)
    state: TaskState
    error_code: TaskKey | None
    assessment: Literal["verified", "discrepancy", "inconclusive"]
    checks: tuple[ExperienceCheck, ...]
    verified_step_ids: Annotated[tuple[TaskKey, ...], Field(max_length=16)]


def _assess_requirement(task: TaskSnapshot, index: int, requirement: TaskEvidenceRequirement) -> ExperienceCheck:
    steps = task.plan.steps if task.plan is not None else []
    matching_steps = {
        step.id for step in steps
        if (step.arguments.path, step.verification) == (requirement.path, requirement.check)
    }
    matches = [item for item in task.checkpoints if item.step_id in matching_steps]
    expected = requirement.expected_sha256 if requirement.check == "sha256" else None
    satisfying = next((
        entry for entry in matches if observation_matches_requirement(requirement, entry.observation)
    ), None)
    observed = satisfying or next(iter(matches), None)
    observed_commit = None
    if requirement.expected_git_commit and observed is not None:
        git_info = observed.observation.git
        observed_commit = git_info.head if isinstance(git_info, GitInfo) else observed.observation.project_git_commit
    return ExperienceCheck(
        criterion_index=index,
        check=requirement.check,
        step_id=observed.step_id if observed else None,
        assessment="satisfied" if satisfying else "mismatch" if observed else "not_observed",
        expected_sha256=expected,
        observed_sha256=observed.observation.sha256 if observed else None,
        expected_git_commit=requirement.expected_git_commit,
        observed_git_commit=observed_commit,
    )


def task_experience_id(task_id: UUID, revision: int) -> UUID:
    return uuid5(_EXPERIENCE_NAMESPACE, f"{task_id}:{revision}")


def task_experience(task: TaskSnapshot) -> TaskExperience:
    if task.state not in AGENT_EXPERIENCE_STATES:
        raise ValueError("An agent experience requires a significant task outcome")
    checks = tuple(_assess_requirement(task, i, item) for i, item in enumerate(task.goal.evidence))
    if task.state is TaskState.COMPLETED and task.evidence_is_complete():
        assessment = "verified"
    elif any(check.assessment == "mismatch" for check in checks):
        assessment = "discrepancy"
    else:
        assessment = "inconclusive"
    return TaskExperience(
        experience_id=task_experience_id(task.task_id, task.revision),
        source_id=task.task_id,
        source_revision=task.revision,
        identity_id=task.identity_id,
        identity_revision=task.identity_revision,
        recorded_at_ms=task.recorded_at_ms,
        state=task.state,
        error_code=task.error_code,
        assessment=assessment,
        checks=checks,
        verified_step_ids=tuple(item.step_id for item in task.checkpoints),
    )
