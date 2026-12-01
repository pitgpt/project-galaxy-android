"""Bounded assembly of conversation history and user-scoped memory."""

from __future__ import annotations

import json
import time

from pydantic import BaseModel, ConfigDict, Field

from .contracts import CoreTurnRequest
from .identity import CanonicalIdentityRepository, IdentityRepository, IdentitySnapshot
from .memory import (
    ConversationHistoryReader,
    ConversationMessage,
    MemoryAssociation,
    MemoryReader,
    MemorySnippet,
    StoredMemoryRecord,
)
from .embeddings import EmbeddingError
from .semantic_memory import SemanticMemorySearch, merge_memory_rankings


class AssembledContext(BaseModel):
    """Provider-neutral context; memory remains structurally separate from chat."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conversation_id: str = Field(min_length=1, max_length=128)
    identity: IdentitySnapshot
    messages: tuple[ConversationMessage, ...]
    relevant_memories: tuple[MemorySnippet, ...] = ()
    memory_associations: tuple[MemoryAssociation, ...] = ()


class ContextAssembler:
    """Build a bounded context without owning persistence or provider behavior."""

    def __init__(
        self,
        history_reader: ConversationHistoryReader,
        memory_reader: MemoryReader,
        identity_repository: IdentityRepository,
        *,
        history_limit: int = 20,
        memory_limit: int = 8,
        memory_association_limit: int = 8,
        semantic_memory_search: SemanticMemorySearch | None = None,
    ) -> None:
        if not 0 <= history_limit <= 100:
            raise ValueError("history_limit must be between 0 and 100")
        if not 0 <= memory_limit <= 20:
            raise ValueError("memory_limit must be between 0 and 20")
        if not 0 <= memory_association_limit <= 16:
            raise ValueError("memory_association_limit must be between 0 and 16")

        self._history_reader = history_reader
        self._memory_reader = memory_reader
        self._identity_repository = identity_repository
        self._history_limit = history_limit
        self._memory_limit = memory_limit
        self._memory_association_limit = memory_association_limit
        self._semantic_memory_search = semantic_memory_search

    async def assemble(
        self,
        request: CoreTurnRequest,
        *,
        principal_id: str,
    ) -> AssembledContext:
        """Load only the authenticated owner's history and relevant memories.

        principal_id must come from the authenticated server dependency, never
        from CoreTurnRequest or another client-controlled field.
        """
        if not isinstance(principal_id, str) or not principal_id.strip():
            raise ValueError("principal_id must be a non-empty authenticated subject")
        if len(principal_id) > 256:
            raise ValueError("principal_id exceeds the supported length")

        # Identity is resolved and digest-validated before any owner data is read.
        # Failure is fail-closed: no generic/provider persona is substituted.
        identity = IdentitySnapshot.model_validate(
            self._identity_repository.get_primary_identity()
        )

        history: tuple[ConversationMessage, ...] = ()
        if self._history_limit:
            loaded_history = await self._history_reader.load_recent_messages(
                principal_id=principal_id,
                conversation_id=request.conversation_id,
                limit=self._history_limit,
            )
            validated_history = tuple(
                ConversationMessage.model_validate(message)
                for message in loaded_history
            )
            # Reader contract is chronological. Keep the newest bounded window
            # if an implementation accidentally returns more than requested.
            history = validated_history[-self._history_limit :]

        memories: tuple[MemorySnippet, ...] = ()
        if self._memory_limit:
            loaded_memories = await self._memory_reader.search_relevant_memories(
                principal_id=principal_id,
                query=request.message,
                limit=self._memory_limit,
            )
            lexical_memories = tuple(
                MemorySnippet.model_validate(memory)
                for memory in loaded_memories
            )[: self._memory_limit]
            memories = lexical_memories
            if self._semantic_memory_search is not None and request.message.strip():
                try:
                    semantic_memories = await self._semantic_memory_search.search(
                        principal_id=principal_id,
                        query=request.message,
                        limit=self._memory_limit,
                    )
                    memories = merge_memory_rankings(
                        lexical_memories,
                        semantic_memories,
                        limit=self._memory_limit,
                    )
                except EmbeddingError:
                    # Memory embeddings are an optional retrieval enhancement.
                    # A provider outage must not prevent a normal lexical chat turn.
                    memories = lexical_memories

        associations: tuple[MemoryAssociation, ...] = ()
        get_memory = getattr(self._memory_reader, "get_memory", None)
        if memories and self._memory_association_limit and callable(get_memory):
            direct_ids = {memory.memory_id for memory in memories}
            seen_targets: set[str] = set()
            collected: list[MemoryAssociation] = []
            now_epoch_millis = time.time_ns() // 1_000_000
            for source in memories:
                if source.status == "superseded":
                    continue
                for link in source.links:
                    if len(collected) >= self._memory_association_limit:
                        break
                    # A correction points to its superseded predecessor. Keep
                    # that record in history, but do not reintroduce it as active
                    # context for the corrected fact.
                    if link.relation == "supersedes":
                        continue
                    target_id = link.target_memory_id
                    if target_id in direct_ids or target_id in seen_targets:
                        continue
                    seen_targets.add(target_id)
                    stored = await get_memory(
                        principal_id=principal_id,
                        memory_id=target_id,
                    )
                    if stored is None:
                        continue
                    record = StoredMemoryRecord.model_validate(stored)
                    target = MemorySnippet.model_validate(record.memory)
                    if target.status == "superseded":
                        continue
                    if (
                        target.valid_from_epoch_millis is not None
                        and target.valid_from_epoch_millis > now_epoch_millis
                    ):
                        continue
                    collected.append(
                        MemoryAssociation(
                            source_memory_id=source.memory_id,
                            relation=link.relation,
                            target=target,
                        )
                    )
                if len(collected) >= self._memory_association_limit:
                    break
            associations = tuple(collected)

        current_message = ConversationMessage(
            role="user",
            content=request.message,
        )
        return AssembledContext(
            conversation_id=request.conversation_id,
            identity=identity,
            messages=history + (current_message,),
            relevant_memories=memories,
            memory_associations=associations,
        )



def render_memory_context(context: AssembledContext) -> str:
    """Serialize retrieved memories and one-hop edges without exposing internal IDs."""

    def memory_payload(memory: MemorySnippet) -> dict[str, object]:
        return {
            "content": memory.content,
            "memory_type": memory.memory_type,
            "status": memory.status,
            "confidence": memory.confidence,
            "importance": memory.importance,
            "provenance_source": memory.provenance.source,
            "recorded_at_epoch_millis": memory.provenance.recorded_at_epoch_millis,
            "valid_from_epoch_millis": memory.valid_from_epoch_millis,
            "valid_until_epoch_millis": memory.valid_until_epoch_millis,
        }

    source_indexes = {
        memory.memory_id: index
        for index, memory in enumerate(context.relevant_memories)
    }
    associations = []
    for association in context.memory_associations:
        source_index = source_indexes.get(association.source_memory_id)
        if source_index is None:
            continue
        associations.append(
            {
                "source_index": source_index,
                "relation": association.relation,
                "target": memory_payload(association.target),
            }
        )
    payload = {
        "memories": [
            memory_payload(memory) for memory in context.relevant_memories
        ],
        "associations": associations,
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
