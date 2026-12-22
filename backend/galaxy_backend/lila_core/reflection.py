"""Deterministic reflection grounded in durable Core experience."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from .agent_tasks import AgentContract
from .experience import TaskExperience


Finding = Literal["verified_outcome", "criterion_mismatch", "missing_verification", "cause_unconfirmed"]


class TaskReflection(AgentContract):
    protocol_version: Literal[1] = 1
    experience_id: UUID
    status: Literal["completed", "cancelled"] = "completed"
    findings: tuple[Finding, ...]
    mismatch_criteria: tuple[int, ...]
    recorded_at_ms: int = Field(ge=0)


class TaskExperienceReview(AgentContract):
    experience: TaskExperience
    reflection: TaskReflection | None = None


def reflect_task(experience: TaskExperience, recorded_at_ms: int, *, cancel: bool = False) -> TaskReflection:
    if cancel:
        return TaskReflection(
            experience_id=experience.experience_id, status="cancelled", findings=(),
            mismatch_criteria=(), recorded_at_ms=recorded_at_ms,
        )
    mismatches = tuple(item.criterion_index for item in experience.checks if item.assessment == "mismatch")
    findings: list[Finding] = []
    if experience.assessment == "verified":
        findings.append("verified_outcome")
    else:
        if mismatches:
            findings.append("criterion_mismatch")
        else:
            findings.append("missing_verification")
        findings.append("cause_unconfirmed")
    return TaskReflection(
        experience_id=experience.experience_id,
        findings=tuple(findings),
        mismatch_criteria=mismatches,
        recorded_at_ms=recorded_at_ms,
    )
