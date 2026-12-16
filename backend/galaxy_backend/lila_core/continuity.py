"""Typed, owner-scoped state used by the continuity manager."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .chat_lessons import ChatLessonReference
from .contracts import LilaCharacterProfile
from .identity import IdentityAttributes, IdentityRevision
from .memory import MemoryEvidence, MemoryId


RecordId = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9._-]+$")]
Summary = Annotated[str, Field(min_length=1, max_length=1000)]


class ContinuityValue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class SelfModelFact(ContinuityValue):
    kind: Literal["self_model_fact"] = "self_model_fact"
    domain: Literal["skill", "procedure", "limitation", "weakness", "milestone", "autobiography"]
    statement: Summary
    status: Literal["owner_reported", "hypothesis", "evidence_backed", "unknown"]
    memory_ids: tuple[MemoryId, ...] = Field(default=(), max_length=8)
    evidence: tuple[MemoryEvidence, ...] = Field(default=(), max_length=8)
    chat_lesson: ChatLessonReference | None = None


class Goal(ContinuityValue):
    kind: Literal["goal"] = "goal"
    origin: Literal["owner", "system_proposal"] = "owner"
    title: Summary
    scope: Summary
    status: Literal["proposed", "active", "paused", "blocked", "completed", "cancelled"]
    priority: int = Field(default=0, ge=0, le=10)
    commitments: tuple[Summary, ...] = Field(default=(), max_length=8)
    dependencies: tuple[RecordId, ...] = Field(default=(), max_length=8)
    progress: Summary | None = None
    change_reason: Summary | None = None


class Decision(ContinuityValue):
    kind: Literal["decision"] = "decision"
    context: Summary
    evaluation: Summary
    intention: Summary
    choice: Summary
    assumptions: tuple[Summary, ...] = Field(default=(), max_length=8)
    alternatives: tuple[Summary, ...] = Field(default=(), max_length=8)
    evidence: tuple[MemoryEvidence, ...] = Field(default=(), max_length=8)
    action: Summary | None = None
    result: Summary | None = None
    lesson: Summary | None = None
    correction_reason: Summary | None = None
    goal_id: RecordId | None = None


class Checkpoint(ContinuityValue):
    kind: Literal["checkpoint"] = "checkpoint"
    focus: Summary | None = None
    active_goal_ids: tuple[RecordId, ...] = Field(default=(), max_length=12)
    pending_commitments: tuple[Summary, ...] = Field(default=(), max_length=8)
    confidence: float | None = Field(default=None, ge=0, le=1)
    uncertainty: Summary | None = None


class IdentityProposalRequest(ContinuityValue):
    expected_identity_revision: int = Field(ge=1)
    attributes: IdentityAttributes
    origin: Literal["owner", "model_hypothesis"]
    rationale: Summary
    evidence: tuple[MemoryEvidence, ...] = Field(default=(), max_length=8)
    confidence: float | None = Field(default=None, ge=0, le=1)
    significance: Literal["minor", "material"]
    lifetime: Literal["temporary", "persistent"]


class IdentityProposal(IdentityProposalRequest):
    kind: Literal["identity_proposal"] = "identity_proposal"
    status: Literal["pending", "accepted", "rejected"] = "pending"


class IdentityProposalReview(ContinuityValue):
    accept: bool = Field(strict=True)


ContinuityData = Annotated[
    SelfModelFact | Goal | Decision | Checkpoint | IdentityProposal, Field(discriminator="kind"),
]
RevisionNumber = Annotated[int, Field(ge=0, le=2**63 - 1)]


class ContinuityChange(ContinuityValue):
    record_id: RecordId
    expected_revision: RevisionNumber
    value: ContinuityData


class ContinuityTransition(ContinuityValue):
    changes: tuple[ContinuityChange, ...] = Field(min_length=1, max_length=16)


class ContinuityRevision(ContinuityValue):
    record_id: RecordId
    revision: RevisionNumber
    value: ContinuityData
    recorded_at_ms: int = Field(ge=0)
    source: Literal["owner", "core_task"] = "owner"


class ContinuityConflict(RuntimeError):
    """The transition conflicts with current state."""


class RuntimeSelfModel(ContinuityValue):
    """Facts from the selected Core inference route, independent of model output."""

    selected_provider_id: str | None = None
    selected_model_id: str | None = None
    core_capabilities: tuple[str, ...] = ("owner_scoped_memory", "identity_continuity")
    generation_tools: tuple[str, ...] = ()
    model_availability: Literal["unverified"] = "unverified"


class SelfModelSnapshot(ContinuityValue):
    identity: IdentityRevision
    character_profile: LilaCharacterProfile
    records: tuple[ContinuityRevision, ...]
    runtime: RuntimeSelfModel = Field(default_factory=RuntimeSelfModel)
