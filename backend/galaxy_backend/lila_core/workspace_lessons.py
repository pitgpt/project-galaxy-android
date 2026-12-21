"""Eligibility and verified provenance for workspace checksum lessons."""

from typing import Literal
from uuid import UUID

from pydantic import Field, ValidationError

from .agent_planning import WorkspacePath
from .agent_state import TaskSnapshot, observation_matches_requirement
from .agent_tasks import AgentContract, AgentGoal, TaskEvidenceRequirement, TaskKey, TaskState


class WorkspaceLessonSource(AgentContract):
    task_id: UUID
    revision: int = Field(ge=2)


class WorkspaceChecksumLesson(AgentContract):
    lesson_id: UUID
    revision: int = Field(ge=1)
    workspace_id: TaskKey
    workspace_binding: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: Literal["validated", "deactivated"] = "validated"
    sources: tuple[WorkspaceLessonSource, ...] = Field(min_length=1, max_length=16)


def checksum_requirement(goal: AgentGoal) -> TaskEvidenceRequirement | None:
    if goal.autonomy != "A2" or goal.workspace_id is None or len(goal.evidence) not in {1, 2}:
        return None
    checksums = [item for item in goal.evidence if item.check == "sha256"]
    if len(checksums) != 1:
        return None
    requirement = checksums[0]
    if requirement.expected_sha256 is None or requirement.path == ".":
        return None
    if any(item != requirement and (item.check != "regular_file" or item.path != requirement.path
                                    or item.expected_sha256 is not None) for item in goal.evidence):
        return None
    try:
        WorkspacePath(path=requirement.path)
    except ValidationError:
        return None
    return requirement


def checksum_evidence(completed: TaskSnapshot, verifying: TaskSnapshot) -> str | None:
    """Return the binding from the grant that governed the verified source action."""
    requirement = checksum_requirement(completed.goal)
    plan = completed.plan
    grant = verifying.grant
    if (
        requirement is None or len(completed.goal.evidence) != 1 or plan is None or grant is None or grant.revoked
        or completed.state is not TaskState.COMPLETED or verifying.state is not TaskState.VERIFYING
        or completed.revision != verifying.revision + 1 or completed.task_id != verifying.task_id
        or completed.goal != verifying.goal or plan != verifying.plan
        or completed.checkpoints != verifying.checkpoints or not completed.evidence_is_complete()
        or grant.task_id != str(completed.task_id) or grant.plan_digest != plan.digest
        or grant.workspace_id != completed.goal.workspace_id
    ):
        return None
    for step, checkpoint in zip(plan.steps, completed.checkpoints, strict=True):
        if (
            step.tool_id == "workspace.read" and step.id in grant.step_ids
            and step.verification == requirement.check and step.arguments.path == requirement.path
            and checkpoint.observation.kind == "file"
            and observation_matches_requirement(requirement, checkpoint.observation)
        ):
            return grant.workspace_binding
    return None
