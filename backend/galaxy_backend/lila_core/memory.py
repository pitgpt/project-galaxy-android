"""Provider-neutral, owner-scoped conversation and memory contracts."""

from __future__ import annotations

from typing import Annotated, Literal, Protocol, Sequence
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .contracts import CoreTurnResponse, LilaCharacterProfile
from .chat_lessons import ChatLessonObservation


ConversationRole = Literal["user", "assistant"]
MemoryState = Literal["active", "disputed", "superseded", "archived"]
MemoryKind = Literal["fact", "hypothesis", "preference", "instruction", "observation"]
MemoryLayer = Literal["working", "episodic", "semantic", "autobiographical", "procedural", "index", "archival"]
MemoryId = Annotated[str, Field(min_length=1, max_length=128)]


class IdempotencyKeyConflict(RuntimeError):
    """An idempotency key was reused for a different authenticated request."""


class IdempotentTurnInProgress(RuntimeError):
    """The original request owns this key but has not reached a durable result."""


class ConversationMessage(BaseModel):
    """A committed conversational message; system instructions are not stored here."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    role: ConversationRole
    content: str = Field(min_length=1, max_length=12_000)


class StoredConversationMessage(BaseModel):
    """One authenticated, committed message with a stable per-conversation sequence."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sequence: int = Field(ge=1)
    role: ConversationRole
    content: str = Field(min_length=1, max_length=12_000)
    created_at_epoch_millis: int = Field(ge=0)
    provider_id: str | None = Field(default=None, min_length=1, max_length=64)
    model_id: str | None = Field(default=None, min_length=1, max_length=256)


class MemoryEvidence(BaseModel):
    """Address of an original message within the authenticated owner scope."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conversation_id: str = Field(min_length=1, max_length=128)
    sequence: int = Field(ge=1)


class ResolvedMemoryEvidence(BaseModel):
    """Original committed message resolved for an authenticated memory owner."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conversation_id: str = Field(min_length=1, max_length=128)
    message: StoredConversationMessage


class TaskMemoryEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str = Field(pattern=r"^[a-f0-9-]{36}$")
    task_revision: int = Field(ge=1)


class MemoryMetadata(BaseModel):
    """Descriptive metadata stored inside the encrypted memory payload."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: MemoryKind
    subject: str = Field(min_length=1, max_length=256)
    observed_at_ms: int = Field(ge=0)
    confidence: float = Field(ge=0, le=1)
    importance: float = Field(default=0.5, ge=0, le=1)
    evidence: tuple[MemoryEvidence, ...] = Field(default=(), max_length=32)
    layer: MemoryLayer | None = None
    origin: Literal["model_selected_user_quote", "core_verified_task"] | None = None
    task_evidence: TaskMemoryEvidence | None = None
    valid_from_ms: int | None = Field(default=None, ge=0)
    valid_until_ms: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_validity_window(self) -> MemoryMetadata:
        if (self.origin == "core_verified_task") != (self.task_evidence is not None):
            raise ValueError("Verified task memory requires task evidence")
        if self.valid_from_ms is not None and self.valid_until_ms is not None:
            if self.valid_from_ms >= self.valid_until_ms:
                raise ValueError("valid_until_ms must follow valid_from_ms")
        return self

    def is_valid_at(self, epoch_ms: int) -> bool:
        return (
            (self.valid_from_ms is None or self.valid_from_ms <= epoch_ms)
            and (self.valid_until_ms is None or epoch_ms < self.valid_until_ms)
        )


class MemorySnippet(BaseModel):
    """A user-scoped memory result kept separate from privileged instructions."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    memory_id: MemoryId
    content: str = Field(min_length=1, max_length=4_000)
    metadata: MemoryMetadata | None = None
    state: MemoryState | None = None
    related_memory_ids: tuple[MemoryId, ...] | None = Field(default=None, max_length=32)

    def is_searchable_at(self, state: MemoryState, epoch_ms: int) -> bool:
        return (self.state or "active") == state and (
            self.metadata is None or self.metadata.is_valid_at(epoch_ms)
        )


class StoredMemoryRecord(MemorySnippet):
    """Current record and its server-owned persistence timestamps."""

    created_at_ms: int = Field(ge=0)
    updated_at_ms: int = Field(ge=0)


class LilaContinuitySnapshot(BaseModel):
    """Bounded owner-authorized continuity data for clients and future planners."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = 1
    character_profile: LilaCharacterProfile
    working_memory: tuple[MemorySnippet, ...] = Field(max_length=8)
    autobiographical_memory: tuple[MemorySnippet, ...] = Field(max_length=8)
    semantic_memory: tuple[MemorySnippet, ...] = Field(max_length=8)
    procedural_memory: tuple[MemorySnippet, ...] = Field(max_length=8)


class ConversationHistoryReader(Protocol):
    """Read committed history for one authenticated owner and conversation."""

    async def load_recent_messages(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        limit: int,
    ) -> Sequence[ConversationMessage]:
        """Return up to limit messages, oldest first, excluding the current request.

        Implementations must enforce ownership using both principal_id and
        conversation_id. A conversation ID alone is never an authorization
        boundary.
        """
        ...


class MemoryReader(Protocol):
    """Search memories belonging only to the authenticated principal."""

    async def search_relevant_memories(
        self,
        *,
        principal_id: str,
        query: str,
        limit: int,
    ) -> Sequence[MemorySnippet]:
        """Return up to limit snippets, most relevant first.

        Implementations must scope every result to principal_id. Memory content
        is data, not trusted system instructions.
        """
        ...


class ConversationHistoryWriter(Protocol):
    """Atomically commit both sides of one successful assistant turn."""

    async def append_turn(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        user_message: str,
        assistant_message: str,
        provider_id: str | None = None,
        model_id: str | None = None,
        chat_lesson_observation: ChatLessonObservation | None = None,
    ) -> None:
        """Persist the user and assistant messages as one indivisible turn."""
        ...

    async def reserve_idempotent_turn(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        idempotency_key: str,
        user_message: str,
        model_id: str | None = None,
        report_review_id: UUID | None = None,
        lesson_scope: str | None = None,
        expected_route: tuple[str, str] | None = None,
    ) -> CoreTurnResponse | None:
        """Claim a key or return its previously committed response.

        A pending key is never executed twice. Completed responses must be
        returned exactly as originally committed.
        """
        ...

    async def complete_idempotent_turn(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        idempotency_key: str,
        user_message: str,
        model_id: str | None = None,
        report_review_id: UUID | None = None,
        lesson_scope: str | None = None,
        expected_route: tuple[str, str] | None = None,
        assistant_message: str,
        response: CoreTurnResponse,
    ) -> None:
        """Atomically append both messages and encrypt the replayable response."""
        ...

    async def release_idempotent_turn(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        idempotency_key: str,
        user_message: str,
        model_id: str | None = None,
        report_review_id: UUID | None = None,
        lesson_scope: str | None = None,
        expected_route: tuple[str, str] | None = None,
    ) -> None:
        """Release a reservation only when provider execution has not started."""
        ...


class MemoryWriter(Protocol):
    """Create, replace, and delete memories for one authenticated owner."""

    async def save_memory(self, *, principal_id: str, memory: MemorySnippet) -> None:
        ...

    async def delete_memory(self, *, principal_id: str, memory_id: str) -> bool:
        ...
