"""Bounded semantic and hybrid retrieval over the existing owner-scoped memory store."""
from __future__ import annotations

import math
import time
import unicodedata
from itertools import combinations
from typing import Protocol, Sequence

from .embeddings import (
    EmbeddingAdapter,
    EmbeddingAdapterContractError,
    validate_embedding_vectors,
)
from .memory import (
    IndexedMemoryCandidatePage,
    MemoryConsolidationPlan,
    MemoryConsolidationProposal,
    MemorySnippet,
    MemoryVectorBackfillBatch,
    MemoryVectorBackfillResult,
    MemoryVectorCursor,
)


class RecentMemoryReader(Protocol):
    """Read a bounded recent candidate window for one authenticated owner."""

    async def load_recent_memories(
        self, *, principal_id: str, limit: int
    ) -> Sequence[MemorySnippet]:
        ...


class PersistentMemoryVectorStore(Protocol):
    """Encrypted, owner-scoped vector cache implemented by the canonical Lila store."""

    async def load_memory_vectors(
        self,
        *,
        principal_id: str,
        memories: Sequence[MemorySnippet],
        provider_id: str,
        model_id: str,
        dimensions: int,
    ) -> dict[str, tuple[float, ...]]:
        ...

    async def save_memory_vectors(
        self,
        *,
        principal_id: str,
        embeddings: Sequence[tuple[MemorySnippet, Sequence[float]]],
        provider_id: str,
        model_id: str,
    ) -> Sequence[str]:
        ...

    async def load_indexed_memory_candidates(
        self,
        *,
        principal_id: str,
        provider_id: str,
        model_id: str,
        dimensions: int,
        limit: int,
        cursor: MemoryVectorCursor | None = None,
    ) -> IndexedMemoryCandidatePage:
        """Load the next bounded page for this owner and exact embedding profile."""
        ...


    async def claim_memory_vector_backfill_batch(
        self,
        *,
        principal_id: str,
        provider_id: str,
        model_id: str,
        dimensions: int,
        limit: int,
    ) -> MemoryVectorBackfillBatch:
        """Claim one durable owner/profile-scoped batch without provider egress."""
        ...

    async def complete_memory_vector_backfill_batch(
        self,
        *,
        principal_id: str,
        provider_id: str,
        model_id: str,
        dimensions: int,
        batch: MemoryVectorBackfillBatch,
        embeddings: Sequence[tuple[MemorySnippet, Sequence[float]]],
    ) -> MemoryVectorBackfillResult:
        """Persist encrypted vectors and advance the matching durable checkpoint."""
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


def _normalized_memory_content(content: str) -> str:
    """Normalize only for duplicate detection; never persist this representation."""
    return " ".join(unicodedata.normalize("NFKC", content).casefold().split())


def _memory_validity_intervals_overlap(
    left: MemorySnippet,
    right: MemorySnippet,
) -> bool:
    left_start = left.valid_from_epoch_millis or 0
    right_start = right.valid_from_epoch_millis or 0
    return (
        (left.valid_until_epoch_millis is None
         or right_start <= left.valid_until_epoch_millis)
        and
        (right.valid_until_epoch_millis is None
         or left_start <= right.valid_until_epoch_millis)
    )


def _memory_pair_already_linked(
    left: MemorySnippet,
    right: MemorySnippet,
) -> bool:
    return (
        any(link.target_memory_id == right.memory_id for link in left.links)
        or any(link.target_memory_id == left.memory_id for link in right.links)
    )


class SemanticMemorySearch:
    """Hybrid retrieval with a bounded, encrypted persistent vector cache.

    Only the query and missing recent candidates are sent to the embedding
    provider. Cached vectors are scoped to the authenticated owner and exact
    provider/model/dimension profile; plaintext vectors are never persisted.
    """

    def __init__(
        self,
        reader: RecentMemoryReader,
        adapter: EmbeddingAdapter,
        *,
        candidate_limit: int = 31,
        historical_candidate_limit: int = 128,
        historical_page_limit: int = 3,
    ) -> None:
        if not 1 <= candidate_limit <= 31:
            raise ValueError("semantic candidate limit must be between 1 and 31")
        if not 1 <= historical_candidate_limit <= 128:
            raise ValueError(
                "historical semantic page size must be between 1 and 128"
            )
        if not 1 <= historical_page_limit <= 3:
            raise ValueError("historical semantic page count must be between 1 and 3")
        self._reader = reader
        self._adapter = adapter
        self._candidate_limit = candidate_limit
        self._historical_candidate_limit = historical_candidate_limit
        self._historical_page_limit = historical_page_limit

    async def backfill_once(
        self,
        *,
        principal_id: str,
        dimensions: int,
        batch_size: int = 16,
    ) -> MemoryVectorBackfillResult:
        """Embed one durable batch of previously unindexed owner memories.

        This is an explicit maintenance operation, not part of chat retrieval.
        Provider failures leave the lease to expire before another worker can
        retry, avoiding an immediate duplicate request after an ambiguous outcome.
        """
        if not isinstance(principal_id, str) or not principal_id.strip() or len(principal_id) > 256:
            raise ValueError("principal_id must be an authenticated owner")
        if (
            isinstance(dimensions, bool)
            or not isinstance(dimensions, int)
            or not 1 <= dimensions <= 4_096
        ):
            raise ValueError("memory backfill embedding dimensions are invalid")
        if (
            isinstance(batch_size, bool)
            or not isinstance(batch_size, int)
            or not 1 <= batch_size <= 16
        ):
            raise ValueError("memory backfill batch size must be between 1 and 16")

        claim_memory = getattr(self._reader, "claim_memory_vector_backfill_batch", None)
        complete_memory = getattr(self._reader, "complete_memory_vector_backfill_batch", None)
        if not callable(claim_memory) or not callable(complete_memory):
            raise EmbeddingAdapterContractError(
                "Persistent memory store does not support durable vector backfill"
            )

        batch = await claim_memory(
            principal_id=principal_id,
            provider_id=self._adapter.provider_id,
            model_id=self._adapter.model_id,
            dimensions=dimensions,
            limit=batch_size,
        )
        if not isinstance(batch, MemoryVectorBackfillBatch):
            raise EmbeddingAdapterContractError(
                "Persistent memory store returned an invalid backfill batch"
            )
        if batch.state == "busy":
            return MemoryVectorBackfillResult(state="busy")
        if batch.state == "complete":
            return MemoryVectorBackfillResult(state="complete", complete=True)

        eligible = tuple(
            memory for memory in batch.memories
            if memory.status != "superseded"
        )
        embeddings: tuple[tuple[MemorySnippet, tuple[float, ...]], ...] = ()
        if eligible:
            generated = validate_embedding_vectors(
                await self._adapter.embed(tuple(memory.content for memory in eligible)),
                expected_count=len(eligible),
            )
            if any(len(vector) != dimensions for vector in generated):
                raise EmbeddingAdapterContractError(
                    "Embedding provider dimensions do not match the backfill profile"
                )
            embeddings = tuple(zip(eligible, generated, strict=True))

        result = await complete_memory(
            principal_id=principal_id,
            provider_id=self._adapter.provider_id,
            model_id=self._adapter.model_id,
            dimensions=dimensions,
            batch=batch,
            embeddings=embeddings,
        )
        if not isinstance(result, MemoryVectorBackfillResult):
            raise EmbeddingAdapterContractError(
                "Persistent memory store returned invalid backfill progress"
            )
        return result

    async def propose_consolidation(
        self,
        *,
        principal_id: str,
        dimensions: int,
        min_similarity: float = 0.985,
        candidate_limit: int = 128,
        proposal_limit: int = 32,
    ) -> MemoryConsolidationPlan:
        """Suggest likely duplicate/overlapping memories without changing storage.

        The planner reads only already-indexed vectors for the exact owner and
        embedding profile. It performs no embedding-provider request, write,
        correction, link creation, or deletion. Every result requires review.
        """
        if (
            not isinstance(principal_id, str)
            or not principal_id.strip()
            or len(principal_id) > 256
        ):
            raise ValueError("principal_id must be an authenticated owner")
        if (
            isinstance(dimensions, bool)
            or not isinstance(dimensions, int)
            or not 1 <= dimensions <= 4_096
        ):
            raise ValueError("consolidation embedding dimensions are invalid")
        if (
            isinstance(min_similarity, bool)
            or not isinstance(min_similarity, (int, float))
            or not math.isfinite(min_similarity)
            or not 0.95 <= min_similarity <= 1.0
        ):
            raise ValueError("consolidation similarity threshold must be between 0.95 and 1.0")
        if (
            isinstance(candidate_limit, bool)
            or not isinstance(candidate_limit, int)
            or not 1 <= candidate_limit <= 128
        ):
            raise ValueError("consolidation candidate limit must be between 1 and 128")
        if (
            isinstance(proposal_limit, bool)
            or not isinstance(proposal_limit, int)
            or not 1 <= proposal_limit <= 32
        ):
            raise ValueError("consolidation proposal limit must be between 1 and 32")

        load_candidates = getattr(
            self._reader,
            "load_indexed_memory_candidates",
            None,
        )
        if not callable(load_candidates):
            raise EmbeddingAdapterContractError(
                "Persistent memory store does not support indexed consolidation review"
            )

        page = await load_candidates(
            principal_id=principal_id,
            provider_id=self._adapter.provider_id,
            model_id=self._adapter.model_id,
            dimensions=dimensions,
            limit=candidate_limit,
            cursor=None,
        )
        if not isinstance(page, IndexedMemoryCandidatePage):
            raise EmbeddingAdapterContractError(
                "Persistent memory store returned an invalid consolidation page"
            )
        if len(page) > candidate_limit:
            raise EmbeddingAdapterContractError(
                "Persistent memory store exceeded the consolidation candidate bound"
            )
        if page.next_cursor is not None and not isinstance(
            page.next_cursor,
            MemoryVectorCursor,
        ):
            raise EmbeddingAdapterContractError(
                "Persistent memory store returned an invalid consolidation cursor"
            )

        now_epoch_millis = time.time_ns() // 1_000_000
        candidates: list[tuple[MemorySnippet, tuple[float, ...], str]] = []
        seen_ids: set[str] = set()
        for entry in page:
            try:
                raw_memory, raw_vector = entry
            except (TypeError, ValueError):
                raise EmbeddingAdapterContractError(
                    "Persistent memory store returned an invalid consolidation candidate"
                ) from None
            memory = MemorySnippet.model_validate(raw_memory)
            if memory.memory_id in seen_ids:
                raise EmbeddingAdapterContractError(
                    "Persistent memory store repeated a consolidation candidate"
                )
            seen_ids.add(memory.memory_id)
            if (
                memory.status == "superseded"
                or (
                    memory.valid_from_epoch_millis is not None
                    and memory.valid_from_epoch_millis > now_epoch_millis
                )
            ):
                continue
            vector = validate_embedding_vectors(
                (raw_vector,),
                expected_count=1,
            )[0]
            if len(vector) != dimensions:
                raise EmbeddingAdapterContractError(
                    "Consolidation candidate has an incompatible embedding dimension"
                )
            normalized_content = _normalized_memory_content(memory.content)
            if normalized_content:
                candidates.append((memory, vector, normalized_content))

        proposals: list[MemoryConsolidationProposal] = []
        for left_entry, right_entry in combinations(candidates, 2):
            left, left_vector, left_text = left_entry
            right, right_vector, right_text = right_entry
            if left.memory_type != right.memory_type:
                continue
            if not _memory_validity_intervals_overlap(left, right):
                continue
            if _memory_pair_already_linked(left, right):
                continue

            similarity = cosine_similarity(left_vector, right_vector)
            if left_text == right_text:
                reason = "exact_text_duplicate"
            elif similarity >= min_similarity:
                reason = "semantic_overlap"
            else:
                continue

            first_id, second_id = sorted((left.memory_id, right.memory_id))
            proposals.append(
                MemoryConsolidationProposal(
                    first_memory_id=first_id,
                    second_memory_id=second_id,
                    memory_type=left.memory_type,
                    similarity=similarity,
                    reason=reason,
                )
            )

        proposals.sort(
            key=lambda proposal: (
                -proposal.similarity,
                proposal.first_memory_id,
                proposal.second_memory_id,
            )
        )
        return MemoryConsolidationPlan(
            candidate_count=len(candidates),
            proposals=tuple(proposals[:proposal_limit]),
            truncated=(
                page.next_cursor is not None
                or len(proposals) > proposal_limit
            ),
        )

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

        load_vectors = getattr(self._reader, "load_memory_vectors", None)
        save_vectors = getattr(self._reader, "save_memory_vectors", None)
        load_indexed_candidates = getattr(
            self._reader, "load_indexed_memory_candidates", None
        )
        persistent_cache = callable(load_vectors) and callable(save_vectors)
        if not candidates and not (
            persistent_cache and callable(load_indexed_candidates)
        ):
            return ()

        vectors_by_id: dict[str, tuple[float, ...]] = {}
        memories_by_id = {memory.memory_id: memory for memory in candidates}

        if persistent_cache:
            query_vector = validate_embedding_vectors(
                await self._adapter.embed((query,)),
                expected_count=1,
            )[0]

            if candidates:
                cached = await load_vectors(
                    principal_id=principal_id,
                    memories=candidates,
                    provider_id=self._adapter.provider_id,
                    model_id=self._adapter.model_id,
                    dimensions=len(query_vector),
                )
                for memory in candidates:
                    vector = cached.get(memory.memory_id)
                    if vector is None:
                        continue
                    normalized = validate_embedding_vectors(
                        (vector,),
                        expected_count=1,
                    )[0]
                    if len(normalized) == len(query_vector):
                        vectors_by_id[memory.memory_id] = normalized

                missing = tuple(
                    memory for memory in candidates
                    if memory.memory_id not in vectors_by_id
                )
                if missing:
                    generated = validate_embedding_vectors(
                        await self._adapter.embed(
                            tuple(memory.content for memory in missing)
                        ),
                        expected_count=len(missing),
                    )
                    if any(
                        len(vector) != len(query_vector)
                        for vector in generated
                    ):
                        raise EmbeddingAdapterContractError(
                            "Embedding provider changed vector dimensions within one profile"
                        )
                    saved_ids = set(
                        await save_vectors(
                            principal_id=principal_id,
                            embeddings=tuple(
                                zip(missing, generated, strict=True)
                            ),
                            provider_id=self._adapter.provider_id,
                            model_id=self._adapter.model_id,
                        )
                    )
                    for memory, vector in zip(
                        missing, generated, strict=True
                    ):
                        # A concurrent correction may invalidate this candidate
                        # while the provider request is in flight.
                        if memory.memory_id in saved_ids:
                            vectors_by_id[memory.memory_id] = vector

            if callable(load_indexed_candidates):
                cursor: MemoryVectorCursor | None = None
                seen_historical_ids: set[str] = set()
                for _ in range(self._historical_page_limit):
                    page = await load_indexed_candidates(
                        principal_id=principal_id,
                        provider_id=self._adapter.provider_id,
                        model_id=self._adapter.model_id,
                        dimensions=len(query_vector),
                        limit=self._historical_candidate_limit,
                        cursor=cursor,
                    )
                    if not isinstance(page, IndexedMemoryCandidatePage):
                        raise EmbeddingAdapterContractError(
                            "Persistent memory index returned an invalid candidate page"
                        )
                    if len(page) > self._historical_candidate_limit:
                        raise EmbeddingAdapterContractError(
                            "Persistent memory index exceeded its page bound"
                        )
                    for entry in page:
                        try:
                            raw_memory, raw_vector = entry
                        except (TypeError, ValueError):
                            raise EmbeddingAdapterContractError(
                                "Persistent memory index returned an invalid candidate"
                            ) from None
                        memory = MemorySnippet.model_validate(raw_memory)
                        if memory.memory_id in seen_historical_ids:
                            raise EmbeddingAdapterContractError(
                                "Persistent memory index repeated a candidate across pages"
                            )
                        seen_historical_ids.add(memory.memory_id)
                        if (
                            memory.status == "superseded"
                            or (
                                memory.valid_from_epoch_millis is not None
                                and memory.valid_from_epoch_millis > now_epoch_millis
                            )
                        ):
                            continue
                        normalized = validate_embedding_vectors(
                            (raw_vector,),
                            expected_count=1,
                        )[0]
                        if len(normalized) != len(query_vector):
                            raise EmbeddingAdapterContractError(
                                "Persistent memory index returned an incompatible vector dimension"
                            )
                        # The store decrypts and validates the current source record
                        # against its HMAC digest. Prefer that current snapshot if a
                        # correction raced with the recent-window read.
                        memories_by_id[memory.memory_id] = memory
                        vectors_by_id[memory.memory_id] = normalized

                    next_cursor = page.next_cursor
                    if next_cursor is None:
                        break
                    if not isinstance(next_cursor, MemoryVectorCursor):
                        raise EmbeddingAdapterContractError(
                            "Persistent memory index returned an invalid keyset cursor"
                        )
                    if cursor is not None and (
                        next_cursor.scope_key != cursor.scope_key
                        or not (
                            next_cursor.updated_at_epoch_millis < cursor.updated_at_epoch_millis
                            or (
                                next_cursor.updated_at_epoch_millis
                                == cursor.updated_at_epoch_millis
                                and next_cursor.resource_key > cursor.resource_key
                            )
                        )
                    ):
                        raise EmbeddingAdapterContractError(
                            "Persistent memory index cursor did not advance"
                        )
                    cursor = next_cursor
        else:
            generated = validate_embedding_vectors(
                await self._adapter.embed(
                    (query, *(item.content for item in candidates))
                ),
                expected_count=len(candidates) + 1,
            )
            query_vector = generated[0]
            vectors_by_id = {
                memory.memory_id: vector
                for memory, vector in zip(
                    candidates, generated[1:], strict=True
                )
            }

        ranked = []
        for memory_id, memory in memories_by_id.items():
            vector = vectors_by_id.get(memory_id)
            if vector is None:
                continue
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
