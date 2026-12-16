"""Narrow response-format lessons with separate evidence and owner confirmation."""

from typing import Annotated, Literal
from uuid import UUID, uuid5

from pydantic import Field, model_validator

from .agent_tasks import AgentContract, TaskKey


ResponseFormat = Literal["single_line", "bullet_list"]
MAX_CHAT_LESSON_EVIDENCE = 16
CHAT_FORMAT_PROCEDURE_STATEMENT = (
    "Core can supply a confirmed response-format lesson for its scope and check the returned format."
)


class ChatLessonConflict(RuntimeError):
    """The owner must review the latest revision or a supported format."""


class ChatLessonProposal(AgentContract):
    experience_id: Annotated[UUID, Field(strict=False)]
    response_format: ResponseFormat


class ChatLessonConfirmation(AgentContract):
    revision: int = Field(ge=1, le=2**63 - 1)
    response_format: ResponseFormat


class ChatLessonReference(AgentContract):
    lesson_id: Annotated[UUID, Field(strict=False)]
    revision: int = Field(ge=1)
    scope: TaskKey


class ChatLessonGuide(ChatLessonReference):
    response_format: ResponseFormat


class ChatLessonObservation(ChatLessonGuide):
    observed_matches_format: bool


class ChatLesson(AgentContract):
    lesson_id: UUID
    scope: TaskKey
    revision: int = Field(ge=1)
    status: Literal["candidate", "validated", "disputed", "deactivated"]
    approved_format: ResponseFormat | None = None
    evidence: tuple[ChatLessonProposal, ...] = Field(min_length=1, max_length=MAX_CHAT_LESSON_EVIDENCE)
    recorded_at_ms: int = Field(ge=0)

    @model_validator(mode="after")
    def check_confirmation(self) -> "ChatLesson":
        if len({item.experience_id for item in self.evidence}) != len(self.evidence):
            raise ValueError("A correction can appear only once in a lesson revision")
        if (self.status == "validated") != (self.approved_format is not None):
            raise ValueError("Only a validated lesson can have an approved format")
        if self.approved_format is not None and not any(
            item.response_format == self.approved_format for item in self.evidence
        ):
            raise ValueError("The approved format must have supporting evidence")
        return self


def chat_lesson_id(owner: str, scope: str) -> UUID:
    return uuid5(UUID("79f802cb-aab5-42ed-8907-e01ffb221c27"), f"{owner}:{scope}")


def matches_response_format(text: str, response_format: ResponseFormat) -> bool:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if response_format == "single_line":
        return len(lines) == 1
    return len(lines) >= 2 and all(line.startswith(("- ", "* ")) for line in lines)


def add_chat_lesson_evidence(
    lesson: ChatLesson, proposal: ChatLessonProposal, recorded_at_ms: int,
) -> ChatLesson:
    for existing in lesson.evidence:
        if existing.experience_id == proposal.experience_id:
            if existing != proposal:
                raise ChatLessonConflict("One correction cannot support two proposed formats")
            return lesson
    if lesson.status == "deactivated":
        raise ChatLessonConflict("This lesson scope has been deactivated")
    previous_formats = {item.response_format for item in lesson.evidence}
    conflicting = (
        proposal.response_format != lesson.approved_format if lesson.status == "validated"
        else lesson.status == "disputed" or proposal.response_format not in previous_formats
    )
    evidence = (*lesson.evidence, proposal)[-MAX_CHAT_LESSON_EVIDENCE:]
    return ChatLesson(
        lesson_id=lesson.lesson_id, scope=lesson.scope, revision=lesson.revision + 1,
        status="disputed" if conflicting else lesson.status,
        approved_format=None if conflicting else lesson.approved_format,
        evidence=evidence, recorded_at_ms=recorded_at_ms,
    )
