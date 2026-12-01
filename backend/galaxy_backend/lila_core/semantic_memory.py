"""Bounded semantic and hybrid retrieval over the existing owner-scoped memory store."""
from __future__ import annotations

import math
import time
from typing import Protocol, Sequence

from .embeddings import (
    EmbeddingAdapter,
    EmbeddingAdapterContractError,
    validate_embedding_vectors,
)
from .memory import MemorySnippet


class RecentMemoryReader(Protocol):
    """Read a bounded recent candidate window for one authenticated owner."""

    async def load_recent_memories(
        self, *, principal_id: str, limit: int
    ) -> Sequence[MemorySnippet]:
        ...


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if not left or len(left) != len(right):
        raise EmbeddingAdapterContractError(
            "Embedding vectors have incompatible dimensions"
        )
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    score = dot / (left_norm * right_norm)
    if not math.isfinite(score):
        raise EmbeddingAdapterContractError(
            "Embedding similarity is not finite"
        )
    return max(-1.0, min(1.0, score))


class SemanticMemorySearch:
    """Embed a query and a small recent owner-only window; never persist vectors.

    This is the first semantic retrieval stage. It deliberately avoids a
    plaintext or unencrypted vector index. A later encrypted persistent index
    can replace the bounded recent scan without changing the adapter contract.
    """

    def __init__(
        self,
        reader: RecentMemoryReader,
        adapter: EmbeddingAdapter,
        *,
        candidate_limit: int = 31,
    ) -> None:
        if not 1 <= candidate_limit <= 31:
            raise ValueError("semantic candidate limit must be between 1 and 31")
        self._reader = reader
        self._adapter = adapter
        self._candidate_limit = candidate_limit

    async def search(
        self,
        *,
        principal_id: str,
        query: str,
        limit: int,
    ) -> tuple[MemorySnippet, ...]:
        if not isinstance(principal_id, str) or not principal_id.strip() or len(principal_id) > 256:
            raise ValueError("principal_id must be an authenticated owner")
        if not isinstance(query, str) or len(query) > 512:
            raise ValueError("semantic memory query is invalid")
        if not 0 <= limit <= 20:
            raise ValueError("semantic memory limit must be between 0 and 20")
        if limit == 0 or not query.strip():
            return ()

        loaded = await self._reader.load_recent_memories(
            principal_id=principal_id,
            limit=self._candidate_limit,
        )
        now_epoch_millis = time.time_ns() // 1_000_000
        validated = tuple(
            MemorySnippet.model_validate(memory)
            for memory in loaded[: self._candidate_limit]
        )
        candidates = tuple(
            memory
            for memory in validated
            if memory.status != "superseded"
            and (
                memory.valid_from_epoch_millis is None
                or memory.valid_from_epoch_millis <= now_epoch_millis
            )
        )
        if not candidates:
            return ()

        vectors = validate_embedding_vectors(
            await self._adapter.embed((query, *(item.content for item in candidates))),
            expected_count=len(candidates) + 1,
        )
        query_vector = vectors[0]
        ranked = []
        for memory, vector in zip(candidates, vectors[1:], strict=True):
            similarity = cosine_similarity(query_vector, vector)
            confidence = 0.5 if memory.confidence is None else memory.confidence
            ranked.append(
                (
                    -similarity,
                    -memory.importance,
                    -confidence,
                    memory.memory_id,
                    memory,
                )
            )
        ranked.sort(key=lambda item: item[:-1])
        return tuple(item[-1] for item in ranked[:limit])


def merge_memory_rankings(
    lexical: Sequence[MemorySnippet],
    semantic: Sequence[MemorySnippet],
    *,
    limit: int,
) -> tuple[MemorySnippet, ...]:
    """Fuse lexical and semantic ranks while keeping lexical matches slightly dominant."""
    if not 0 <= limit <= 20:
        raise ValueError("hybrid memory limit must be between 0 and 20")
    if limit == 0:
        return ()

    reciprocal_rank_constant = 10.0
    weights = ((lexical, 0.55), (semantic, 0.45))
    memories: dict[str, MemorySnippet] = {}
    scores: dict[str, float] = {}
    for ranked_items, weight in weights:
        for rank, raw_memory in enumerate(ranked_items, start=1):
            memory = MemorySnippet.model_validate(raw_memory)
            memories.setdefault(memory.memory_id, memory)
            scores[memory.memory_id] = scores.get(memory.memory_id, 0.0) + (
                weight / (reciprocal_rank_constant + rank)
            )

    ordered_ids = sorted(
        memories,
        key=lambda memory_id: (
            -scores[memory_id],
            -memories[memory_id].importance,
            memory_id,
        ),
    )
    return tuple(memories[memory_id] for memory_id in ordered_ids[:limit])
