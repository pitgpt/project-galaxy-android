"""Bounded local embedding retrieval with a lexical fallback."""

import asyncio
import math
import sqlite3
import time

from .embeddings import EmbeddingAdapter, validate_embedding_vectors
from .memory import MemorySnippet
from .sqlite_store import SqliteLilaStore


class HybridMemoryReader:
    def __init__(self, store: SqliteLilaStore, adapter: EmbeddingAdapter) -> None:
        self._store = store
        self._adapter = adapter

    @property
    def consolidation_cache_namespace(self)->str:
        """Review reads only vectors already cached for this exact adapter profile."""
        return self._adapter.cache_namespace

    async def backfill_once(self) -> None:
        namespace = self._adapter.cache_namespace
        batch = await self._store.load_vector_index_batch(namespace)
        vectors = ()
        if batch.memories:
            async with asyncio.timeout(3):
                vectors = await self._adapter.embed(tuple(record.content for record in batch.memories))
        await self._store.complete_vector_index_batch(namespace, batch, vectors)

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
        try:
            namespace = self._adapter.cache_namespace
            historical = await self._store.load_historical_memory_vectors(
                principal_id=principal_id, cache_namespace=namespace,
                exclude=direct_ids | {record.memory_id for record in candidates},
            )
            if not candidates and not historical:
                return lexical
            cached = await self._store.load_cached_memory_vectors(
                principal_id=principal_id, cache_namespace=namespace, memories=candidates,
            )
            missing = tuple(record for record in candidates if record.memory_id not in cached)
            async with asyncio.timeout(3):
                vectors = validate_embedding_vectors(
                    await self._adapter.embed((query, *(record.content for record in missing))),
                    expected_count=len(missing) + 1,
                )
                if any(len(vector) != len(vectors[0]) for vector in cached.values()):
                    cached.clear()
                    missing = candidates
                    vectors = validate_embedding_vectors(
                        await self._adapter.embed((query, *(record.content for record in missing))),
                        expected_count=len(missing) + 1,
                    )
            populated = tuple(zip(missing, vectors[1:], strict=True))
            await self._store.save_cached_memory_vectors(
                principal_id=principal_id, cache_namespace=namespace, populated=populated,
            )
            cached.update((record.memory_id, vector) for record, vector in populated)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            return lexical
        scored = [
            (_cosine_similarity(vectors[0], cached[record.memory_id]), record) for record in candidates
        ]
        scored.extend(
            (_cosine_similarity(vectors[0], vector), record)
            for record, vector in historical if len(vector) == len(vectors[0])
        )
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
