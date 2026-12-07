"""Bounded local embedding retrieval with a lexical fallback."""

import asyncio
import math
import time

from .embeddings import EmbeddingAdapter, EmbeddingError, validate_embedding_vectors
from .memory import MemorySnippet
from .sqlite_store import SqliteLilaStore


class HybridMemoryReader:
    def __init__(self, store: SqliteLilaStore, adapter: EmbeddingAdapter) -> None:
        self._store = store
        self._adapter = adapter

    async def search_relevant_memories(
        self, *, principal_id: str, query: str, limit: int
    ) -> tuple[MemorySnippet, ...]:
        lexical = tuple(await self._store.search_relevant_memories(
            principal_id=principal_id, query=query, limit=limit,
        ))
        if len(lexical) >= limit or not query.strip() or len(query) > 4000:
            return lexical
        direct_ids = {record.memory_id for record in lexical}
        candidates = tuple(
            record for record in await self._store.load_semantic_candidates(principal_id=principal_id)
            if record.memory_id not in direct_ids and record.content.strip()
        )
        if not candidates:
            return lexical
        try:
            async with asyncio.timeout(3):
                vectors = validate_embedding_vectors(
                    await self._adapter.embed((query, *(record.content for record in candidates))),
                    expected_count=len(candidates) + 1,
                )
        except (EmbeddingError, TimeoutError):
            return lexical
        scored = [
            (_cosine_similarity(vectors[0], vector), record)
            for record, vector in zip(candidates, vectors[1:], strict=True)
        ]
        scored.sort(key=lambda pair: (-pair[0], pair[1].memory_id))
        combined = []
        for record in (*lexical, *(record for score, record in scored if score >= 0.60)):
            current = await self._store.get_memory(principal_id=principal_id, memory_id=record.memory_id)
            if current == record and current.is_searchable_at("active", time.time_ns() // 1_000_000):
                combined.append(current)
                if len(combined) == limit:
                    break
        return tuple(combined)


def _cosine_similarity(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    left_norm, right_norm = math.hypot(*left), math.hypot(*right)
    if not left_norm or not right_norm:
        return 0.0
    return sum(a / left_norm * (b / right_norm) for a, b in zip(left, right, strict=True))
