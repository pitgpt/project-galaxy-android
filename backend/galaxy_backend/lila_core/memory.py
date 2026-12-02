"""Provider-neutral, owner-scoped conversation and memory contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol, Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .contracts import CoreTurnResponse


ConversationRole = Literal["user", "assistant"]


class IdempotencyKeyConflict(RuntimeError):
    """An idempotency key was reused for a different authenticated request."""


class IdempotentTurnInProgress(RuntimeError):
    """The original request owns this key but has not reached a durable result."""


class MemoryCorrectionConflict(RuntimeError):
    """A memory already has a correction or the replacement ID is not available."""


class MemoryLinkTargetNotFound(LookupError):
    """A memory link target is not visible inside the authenticated owner's store."""


class MemoryVectorBackfillLeaseLost(RuntimeError):
    """A backfill batch lost its durable lease before checkpoint advancement."""


class ConversationMessage(BaseModel):
    """A committed conversational message; system instructions are not stored here."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    role: ConversationRole
    content: str = Field(min_length=1, max_length=12_000)


class StoredConversationMessage(BaseModel):
    """One authenticated, committed message with stable sequence and actual model disclosure."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sequence: int = Field(ge=1)
    role: ConversationRole
    content: str = Field(min_length=1, max_length=12_000)
    created_at_epoch_millis: int = Field(ge=0)
    provider_id: str | None = Field(default=None, min_length=1, max_length=64)
    model_id: str | None = Field(default=None, min_length=1, max_length=256)
    fallback_used: bool = False
    fallback_from_provider_id: str | None = Field(default=None, min_length=1, max_length=64)
    fallback_from_model_id: str | None = Field(default=None, min_length=1, max_length=256)
    fallback_reason: Literal[
        "primary_connection_unavailable",
        "primary_provider_unavailable",
    ] | None = None
    identity_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def validate_fallback_disclosure(self):
        if self.identity_revision is not None and self.role != "assistant":
            raise ValueError("identity revision is only valid for assistant history")
        metadata = (
            self.fallback_from_provider_id,
            self.fallback_from_model_id,
            self.fallback_reason,
        )
        if self.fallback_used:
            if (
                self.role != "assistant"
                or self.provider_id is None
                or self.model_id is None
                or any(value is None for value in metadata)
                or self.provider_id == self.fallback_from_provider_id
            ):
                raise ValueError("fallback history must identify actual and primary models")
        elif any(value is not None for value in metadata):
            raise ValueError("fallback metadata is only valid when fallback_used is true")
        return self


class MemoryProvenance(BaseModel):
    """Encrypted origin metadata for one memory record."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal[
        "user_statement",
        "assistant_observation",
        "external_source",
        "system_generated",
        "legacy_unknown",
    ] = "legacy_unknown"
    reference: str | None = Field(default=None, min_length=1, max_length=256)
    recorded_at_epoch_millis: int | None = Field(default=None, ge=0)


class MemoryLink(BaseModel):
    """A typed association to another memory, never an embedded copy."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    target_memory_id: str = Field(min_length=1, max_length=128)
    relation: Literal[
        "related_to",
        "derived_from",
        "supports",
        "contradicts",
        "supersedes",
        "caused_by",
        "resulted_in",
    ]


class MemorySnippet(BaseModel):
    """A user-scoped, provenance-aware memory record.

    Defaults deliberately classify pre-metadata encrypted records as unreviewed
    with unknown provenance; they do not invent confidence or source details.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    memory_id: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=4_000)
    memory_type: Literal["episodic", "semantic", "identity", "procedural"] = "semantic"
    status: Literal[
        "confirmed",
        "hypothesis",
        "preference",
        "stale",
        "superseded",
        "unreviewed",
    ] = "unreviewed"
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    provenance: MemoryProvenance = Field(default_factory=MemoryProvenance)
    valid_from_epoch_millis: int | None = Field(default=None, ge=0)
    valid_until_epoch_millis: int | None = Field(default=None, ge=0)
    links: tuple[MemoryLink, ...] = Field(default_factory=tuple, max_length=32)

    @model_validator(mode="after")
    def validate_memory_metadata(self):
        if (
            self.valid_from_epoch_millis is not None
            and self.valid_until_epoch_millis is not None
            and self.valid_until_epoch_millis < self.valid_from_epoch_millis
        ):
            raise ValueError("memory validity end must not precede its start")
        targets = [link.target_memory_id for link in self.links]
        if self.memory_id in targets:
            raise ValueError("memory cannot link to itself")
        if len(targets) != len(set(targets)):
            raise ValueError("memory links must not repeat a target")
        return self


@dataclass(frozen=True, repr=False)
class MemoryVectorCursor:
    """Opaque keyset position scoped to one owner and embedding profile.

    resource_key and scope_key are HMAC-derived indexes. The cursor is an
    internal storage token and must never be logged or sent to a provider/client.
    """

    updated_at_epoch_millis: int
    resource_key: str
    scope_key: str

    def __post_init__(self) -> None:
        if type(self.updated_at_epoch_millis) is not int or self.updated_at_epoch_millis < 0:
            raise ValueError("memory vector cursor timestamp is invalid")
        for value in (self.resource_key, self.scope_key):
            if (
                not isinstance(value, str)
                or len(value) != 64
                or any(character not in "0123456789abcdef" for character in value)
            ):
                raise ValueError("memory vector cursor key is invalid")


@dataclass(frozen=True, repr=False)
class IndexedMemoryCandidatePage(
    Sequence[tuple[MemorySnippet, tuple[float, ...]]]
):
    """One bounded page; repr intentionally hides decrypted memories and vectors."""

    entries: tuple[tuple[MemorySnippet, tuple[float, ...]], ...]
    next_cursor: MemoryVectorCursor | None

    def __post_init__(self) -> None:
        if not isinstance(self.entries, tuple):
            raise TypeError("indexed memory page entries must be immutable")
        if self.next_cursor is not None and not isinstance(
            self.next_cursor, MemoryVectorCursor
        ):
            raise TypeError("indexed memory page cursor is invalid")

    def __len__(self) -> int:
        return len(self.entries)

    def __getitem__(self, index):
        return self.entries[index]

    def __iter__(self):
        return iter(self.entries)


@dataclass(frozen=True, repr=False)
class MemoryVectorBackfillBatch:
    """One leased, bounded batch from an owner's encrypted memory backfill."""

    state: Literal["claimed", "busy", "complete"]
    lease_token: str | None = None
    memories: tuple[MemorySnippet, ...] = ()
    cursor_memory_key: str | None = None
    has_more: bool = False
    scanned_count: int = 0

    def __post_init__(self) -> None:
        if self.state not in {"claimed", "busy", "complete"}:
            raise ValueError("memory backfill state is invalid")
        if self.state == "claimed":
            if (
                not isinstance(self.lease_token, str)
                or len(self.lease_token) != 64
                or any(c not in "0123456789abcdef" for c in self.lease_token)
            ):
                raise ValueError("memory backfill lease token is invalid")
            if (
                not isinstance(self.cursor_memory_key, str)
                or len(self.cursor_memory_key) != 64
                or any(c not in "0123456789abcdef" for c in self.cursor_memory_key)
            ):
                raise ValueError("memory backfill cursor is invalid")
            if (
                not isinstance(self.memories, tuple)
                or not self.memories
                or self.scanned_count != len(self.memories)
                or self.scanned_count < 1
                or type(self.has_more) is not bool
                or any(not isinstance(memory, MemorySnippet) for memory in self.memories)
                or len({memory.memory_id for memory in self.memories}) != len(self.memories)
            ):
                raise ValueError("memory backfill batch bounds are invalid")
        elif (
            self.lease_token is not None
            or self.memories
            or self.cursor_memory_key is not None
            or self.has_more
            or self.scanned_count != 0
        ):
            raise ValueError("inactive memory backfill batch contains a lease")


@dataclass(frozen=True)
class MemoryVectorBackfillResult:
    """Non-sensitive progress for one explicitly requested bounded backfill step."""

    state: Literal["progressed", "busy", "complete"]
    scanned_count: int = 0
    embedded_count: int = 0
    skipped_count: int = 0
    complete: bool = False

    def __post_init__(self) -> None:
        counts = (self.scanned_count, self.embedded_count, self.skipped_count)
        if any(type(value) is not int or value < 0 for value in counts):
            raise ValueError("memory backfill progress counts are invalid")
        if self.state == "busy":
            if any(counts) or self.complete:
                raise ValueError("busy memory backfill cannot report progress")
        elif self.state == "complete":
            if any(counts) or not self.complete:
                raise ValueError("completed memory backfill progress is invalid")
        elif (
            self.state != "progressed"
            or self.scanned_count < 1
            or self.embedded_count + self.skipped_count != self.scanned_count
        ):
            raise ValueError("memory backfill progress is inconsistent")


@dataclass(frozen=True)
class MemoryVectorBackfillStatus:
    """Owner/profile-scoped progress without exposing IDs, leases, or provider metadata."""

    state: Literal["not_started", "running", "busy", "complete"]
    scanned_count: int = 0
    remaining_count: int = 0
    updated_at_epoch_millis: int = 0

    def __post_init__(self) -> None:
        if self.state not in {"not_started", "running", "busy", "complete"}:
            raise ValueError("memory backfill status is invalid")
        counts = (
            self.scanned_count,
            self.remaining_count,
            self.updated_at_epoch_millis,
        )
        if any(type(value) is not int or value < 0 for value in counts):
            raise ValueError("memory backfill status counts are invalid")
        if self.state == "not_started" and (
            self.scanned_count != 0 or self.updated_at_epoch_millis != 0
        ):
            raise ValueError("unstarted memory backfill cannot report a checkpoint")
        if self.state == "complete" and self.remaining_count != 0:
            raise ValueError("completed memory backfill cannot report remaining records")


class MemoryAssociation(BaseModel):
    """One bounded, owner-scoped edge from a retrieved memory to another record."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_memory_id: str = Field(min_length=1, max_length=128)
    relation: Literal[
        "related_to",
        "derived_from",
        "supports",
        "contradicts",
        "caused_by",
        "resulted_in",
    ]
    target: MemorySnippet


class MemoryConsolidationProposal(BaseModel):
    """Review-only pair suggestion; it never mutates or deletes a memory."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    first_memory_id: str = Field(min_length=1, max_length=128)
    second_memory_id: str = Field(min_length=1, max_length=128)
    memory_type: Literal["episodic", "semantic", "identity", "procedural"]
    similarity: float = Field(ge=-1.0, le=1.0)
    reason: Literal["exact_text_duplicate", "semantic_overlap"]
    requires_review: Literal[True] = True
    mutation_applied: Literal[False] = False

    @model_validator(mode="after")
    def validate_canonical_pair(self):
        if self.first_memory_id >= self.second_memory_id:
            raise ValueError("consolidation proposal IDs must be distinct and canonical")
        return self


class MemoryConsolidationPlan(BaseModel):
    """Bounded, non-destructive consolidation candidates for one owner/profile."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_count: int = Field(ge=0, le=128)
    proposals: tuple[MemoryConsolidationProposal, ...] = Field(
        default_factory=tuple,
        max_length=32,
    )
    truncated: bool = False


class StoredMemoryRecord(BaseModel):
    """One owner-scoped memory record with durable storage timestamps."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    memory: MemorySnippet
    created_at_epoch_millis: int = Field(ge=0)
    updated_at_epoch_millis: int = Field(ge=0)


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


    async def get_memory(
        self, *, principal_id: str, memory_id: str
    ) -> StoredMemoryRecord | None:
        """Return the full record only when it belongs to principal_id.

        Missing and other-owner records are intentionally indistinguishable.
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
        identity_revision: str | None = None,
        fallback_from_provider_id: str | None = None,
        fallback_from_model_id: str | None = None,
        fallback_reason: Literal[
            "primary_connection_unavailable",
            "primary_provider_unavailable",
        ] | None = None,
    ) -> None:
        """Persist the user and assistant messages and explicit fallback disclosure atomically."""
        ...

    async def reserve_idempotent_turn(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        idempotency_key: str,
        user_message: str,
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
    ) -> None:
        """Release a reservation only when provider execution has not started."""
        ...


class MemoryWriter(Protocol):
    """Create, replace, and delete memories for one authenticated owner."""

    async def save_memory(self, *, principal_id: str, memory: MemorySnippet) -> None:
        ...

    async def correct_memory(
        self,
        *,
        principal_id: str,
        previous_memory_id: str,
        replacement: MemorySnippet,
    ) -> bool:
        """Atomically preserve the previous record and append its superseding correction.

        Return False when the previous record is not owned by principal_id.
        A second correction of an already superseded record raises
        MemoryCorrectionConflict.
        """
        ...

    async def delete_memory(self, *, principal_id: str, memory_id: str) -> bool:
        ...
