import asyncio
import json
import sqlite3
import time

import httpx
import pytest

from galaxy_backend.config import Settings
from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.contracts import CoreTurnRequest
from galaxy_backend.lila_core.embeddings import (
    EmbeddingAdapterContractError,
    EmbeddingProviderRejected,
    EmbeddingProviderUnavailable,
    ManagedEmbeddingAdapter,
    OllamaEmbeddingAdapter,
    OpenAICompatibleEmbeddingAdapter,
)
from galaxy_backend.lila_core.identity import CanonicalIdentityRepository
from galaxy_backend.lila_core.memory import (
    IndexedMemoryCandidatePage,
    MemoryLink,
    MemorySnippet,
    MemoryVectorBackfillLeaseLost,
    MemoryVectorCursor,
)
from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig
from galaxy_backend.lila_core.semantic_memory import (
    SemanticMemorySearch,
    cosine_similarity,
    merge_memory_rankings,
)
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore


KEY = bytes.fromhex("3031323334353637383961626364656630313233343536373839616263646566")


def make_config(**overrides):
    values = {
        "provider_id": "memory-embedding",
        "base_url": "https://embeddings.vendor.com/v1",
        "model_id": "embed-small",
        "api_key": "embedding-secret",
        "timeout_seconds": 7,
    }
    values.update(overrides)
    return OpenAICompatibleConfig(**values)


def test_openai_compatible_embedding_adapter_restores_input_order_and_redacts_secret():
    captured = {}

    async def handler(request):
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "embedding": [0.0, 1.0]},
                    {"index": 0, "embedding": [1.0, 0.0]},
                ]
            },
        )

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            adapter = OpenAICompatibleEmbeddingAdapter(client, make_config())
            return await adapter.embed(("query", "memory")), repr(adapter)

    vectors, representation = asyncio.run(scenario())

    assert vectors == ((1.0, 0.0), (0.0, 1.0))
    assert "embedding-secret" not in representation
    assert captured["url"] == "https://embeddings.vendor.com/v1/embeddings"
    assert captured["authorization"] == "Bearer embedding-secret"
    assert captured["body"] == {
        "model": "embed-small",
        "input": ["query", "memory"],
    }


def test_ollama_embedding_adapter_uses_native_api_embed_shape():
    captured = {}

    async def handler(request):
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"embeddings": [[1.0, 0.0], [0.0, 1.0]]},
        )

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            adapter = OllamaEmbeddingAdapter(
                client,
                make_config(
                    base_url="http://127.0.0.1:11434",
                    model_id="nomic-embed-text",
                    api_key=None,
                ),
            )
            return await adapter.embed(("query", "memory"))

    vectors = asyncio.run(scenario())

    assert vectors == ((1.0, 0.0), (0.0, 1.0))
    assert captured["url"] == "http://127.0.0.1:11434/api/embed"
    assert captured["authorization"] is None
    assert captured["body"] == {
        "model": "nomic-embed-text",
        "input": ["query", "memory"],
    }


@pytest.mark.parametrize(
    ("status_code", "error_type"),
    [
        (307, EmbeddingProviderRejected),
        (401, EmbeddingProviderRejected),
        (403, EmbeddingProviderRejected),
        (404, EmbeddingProviderRejected),
        (429, EmbeddingProviderUnavailable),
        (503, EmbeddingProviderUnavailable),
    ],
)
def test_embedding_provider_statuses_are_classified_without_response_leakage(
    status_code, error_type
):
    async def handler(request):
        return httpx.Response(
            status_code,
            text="embedding-secret private-provider-diagnostic",
        )

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = OpenAICompatibleEmbeddingAdapter(client, make_config())
            with pytest.raises(error_type) as captured:
                await adapter.embed(("query",))
            assert "embedding-secret" not in str(captured.value)
            assert "private-provider-diagnostic" not in str(captured.value)

    asyncio.run(scenario())


def test_embedding_adapter_rejects_duplicate_indices_and_malformed_vectors():
    async def duplicate_handler(request):
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 0, "embedding": [1.0, 0.0]},
                    {"index": 0, "embedding": [0.0, 1.0]},
                ]
            },
        )

    async def malformed_handler(request):
        return httpx.Response(
            200,
            content=b'{"embeddings":[[1.0,NaN]]}',
            headers={"Content-Type": "application/json"},
        )

    async def scenario(handler, adapter_type=OpenAICompatibleEmbeddingAdapter, config=None):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = adapter_type(
                client,
                config or make_config(
                    base_url="http://127.0.0.1:11434",
                    api_key=None,
                ),
            )
            with pytest.raises(EmbeddingAdapterContractError):
                await adapter.embed(("query", "memory") if adapter_type is OpenAICompatibleEmbeddingAdapter else ("query",))

    asyncio.run(scenario(duplicate_handler))
    asyncio.run(scenario(malformed_handler, OllamaEmbeddingAdapter))


def test_embedding_adapter_rejects_oversized_response_and_input_batches():
    async def large_handler(request):
        return httpx.Response(200, content=b" " * (1_048_577))

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(large_handler)) as client:
            adapter = OpenAICompatibleEmbeddingAdapter(client, make_config())
            with pytest.raises(EmbeddingAdapterContractError):
                await adapter.embed(("query",))

    asyncio.run(scenario())

    async def bounded_scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(large_handler)) as client:
            adapter = OpenAICompatibleEmbeddingAdapter(client, make_config())
            with pytest.raises(ValueError, match="input count"):
                await adapter.embed(tuple("x" for _ in range(33)))

    asyncio.run(bounded_scenario())


class FakeHistoryReader:
    async def load_recent_messages(self, *, principal_id, conversation_id, limit):
        return ()


class FakeMemoryReader:
    def __init__(self, lexical=(), recent=()):
        self.lexical = tuple(lexical)
        self.recent = tuple(recent)
        self.recent_calls = []

    async def search_relevant_memories(self, *, principal_id, query, limit):
        return self.lexical[:limit]

    async def load_recent_memories(self, *, principal_id, limit):
        self.recent_calls.append({"principal_id": principal_id, "limit": limit})
        return self.recent[:limit]

    async def get_memory(self, *, principal_id, memory_id):
        return None


class FakePersistentMemoryReader(FakeMemoryReader):
    def __init__(self, lexical=(), recent=(), indexed=(), indexed_pages=None):
        super().__init__(lexical=lexical, recent=recent)
        if indexed_pages is None:
            self.indexed_pages = (
                IndexedMemoryCandidatePage(entries=tuple(indexed), next_cursor=None),
            )
        else:
            self.indexed_pages = tuple(indexed_pages)
        self.indexed_calls = []

    async def load_memory_vectors(
        self, *, principal_id, memories, provider_id, model_id, dimensions
    ):
        return {}

    async def save_memory_vectors(
        self, *, principal_id, embeddings, provider_id, model_id
    ):
        return tuple(memory.memory_id for memory, _ in embeddings)

    async def load_indexed_memory_candidates(
        self, *, principal_id, provider_id, model_id, dimensions, limit, cursor=None
    ):
        self.indexed_calls.append({
            "principal_id": principal_id,
            "provider_id": provider_id,
            "model_id": model_id,
            "dimensions": dimensions,
            "limit": limit,
            "cursor": cursor,
        })
        page_index = len(self.indexed_calls) - 1
        if page_index >= len(self.indexed_pages):
            return IndexedMemoryCandidatePage(entries=(), next_cursor=None)
        return self.indexed_pages[page_index]


class FakeEmbeddingAdapter:
    provider_id = "test-embedding"
    model_id = "test-embedding-model"

    def __init__(self, vectors):
        self.vectors = vectors
        self.inputs = []

    async def embed(self, inputs):
        self.inputs.append(tuple(inputs))
        return tuple(self.vectors[item] for item in inputs)


def test_consolidation_proposes_exact_duplicates_without_provider_calls_or_mutation():
    first = MemorySnippet(
        memory_id="duplicate-a",
        content="  Lila   remembers the Project Galaxy architecture. ",
        memory_type="semantic",
        status="confirmed",
    )
    second = MemorySnippet(
        memory_id="duplicate-b",
        content="lila remembers the project galaxy architecture.",
        memory_type="semantic",
        status="confirmed",
    )
    reader = FakePersistentMemoryReader(
        indexed=((first, (1.0, 0.0)), (second, (1.0, 0.0))),
    )
    adapter = FakeEmbeddingAdapter({})
    planner = SemanticMemorySearch(reader, adapter)

    plan = asyncio.run(planner.propose_consolidation(
        principal_id="owner-a",
        dimensions=2,
    ))

    assert plan.candidate_count == 2
    assert len(plan.proposals) == 1
    proposal = plan.proposals[0]
    assert (proposal.first_memory_id, proposal.second_memory_id) == (
        "duplicate-a",
        "duplicate-b",
    )
    assert proposal.reason == "exact_text_duplicate"
    assert proposal.requires_review is True
    assert proposal.mutation_applied is False
    assert adapter.inputs == []
    assert len(reader.indexed_calls) == 1


def test_consolidation_flags_high_similarity_as_review_only_and_reports_truncation():
    first = MemorySnippet(
        memory_id="semantic-a",
        content="LM Studio runs locally on the Windows workstation.",
        memory_type="procedural",
        status="confirmed",
    )
    second = MemorySnippet(
        memory_id="semantic-b",
        content="The Windows workstation hosts a local LM Studio endpoint.",
        memory_type="procedural",
        status="confirmed",
    )
    cursor = MemoryVectorCursor(
        updated_at_epoch_millis=10,
        resource_key="a" * 64,
        scope_key="b" * 64,
    )
    reader = FakePersistentMemoryReader(
        indexed_pages=(
            IndexedMemoryCandidatePage(
                entries=((first, (1.0, 0.0)), (second, (0.999, 0.0447))),
                next_cursor=cursor,
            ),
        ),
    )
    adapter = FakeEmbeddingAdapter({})
    plan = asyncio.run(SemanticMemorySearch(reader, adapter).propose_consolidation(
        principal_id="owner-a",
        dimensions=2,
        min_similarity=0.98,
    ))

    assert len(plan.proposals) == 1
    assert plan.proposals[0].reason == "semantic_overlap"
    assert plan.proposals[0].similarity >= 0.98
    assert plan.proposals[0].mutation_applied is False
    assert plan.truncated is True
    assert adapter.inputs == []


def test_consolidation_skips_cross_type_linked_superseded_future_and_disjoint_records():
    memories = (
        MemorySnippet(
            memory_id="linked-a",
            content="same linked memory",
            links=(MemoryLink(target_memory_id="linked-b", relation="related_to"),),
        ),
        MemorySnippet(memory_id="linked-b", content="same linked memory"),
        MemorySnippet(
            memory_id="type-a",
            content="same typed memory",
            memory_type="semantic",
        ),
        MemorySnippet(
            memory_id="type-b",
            content="same typed memory",
            memory_type="identity",
        ),
        MemorySnippet(
            memory_id="time-a",
            content="same time-scoped memory",
            valid_from_epoch_millis=1,
            valid_until_epoch_millis=2,
        ),
        MemorySnippet(
            memory_id="time-b",
            content="same time-scoped memory",
            valid_from_epoch_millis=3,
            valid_until_epoch_millis=4,
        ),
        MemorySnippet(
            memory_id="superseded",
            content="same superseded memory",
            status="superseded",
        ),
        MemorySnippet(
            memory_id="future",
            content="same future memory",
            valid_from_epoch_millis=9_999_999_999_999,
        ),
        MemorySnippet(memory_id="current", content="same superseded memory"),
        MemorySnippet(memory_id="current-future", content="same future memory"),
    )
    # Orthogonal vectors isolate the metadata/link filters from semantic overlap.
    vectors = tuple(
        tuple(
            1.0 if vector_index == index else 0.0
            for vector_index in range(len(memories))
        )
        for index in range(len(memories))
    )
    reader = FakePersistentMemoryReader(
        indexed=tuple(zip(memories, vectors, strict=True)),
    )
    plan = asyncio.run(SemanticMemorySearch(
        reader,
        FakeEmbeddingAdapter({}),
    ).propose_consolidation(
        principal_id="owner-a",
        dimensions=len(memories),
    ))

    assert plan.proposals == ()
    assert plan.candidate_count == 8


def test_consolidation_reads_only_the_authenticated_owners_indexed_memories(tmp_path):
    store = SqliteLilaStore(tmp_path / "consolidation-owner.sqlite3", KEY)
    owner_a = (
        MemorySnippet(memory_id="owner-a-1", content="same owner a memory"),
        MemorySnippet(memory_id="owner-a-2", content="same owner a memory"),
    )
    owner_b = MemorySnippet(
        memory_id="owner-b-1",
        content="same owner a memory",
    )
    for memory in owner_a:
        asyncio.run(store.save_memory(principal_id="owner-a", memory=memory))
        asyncio.run(store.save_memory_vectors(
            principal_id="owner-a",
            embeddings=((memory, (1.0, 0.0)),),
            provider_id="local:consolidation",
            model_id="embed-v1",
        ))
    asyncio.run(store.save_memory(principal_id="owner-b", memory=owner_b))
    asyncio.run(store.save_memory_vectors(
        principal_id="owner-b",
        embeddings=((owner_b, (1.0, 0.0)),),
        provider_id="local:consolidation",
        model_id="embed-v1",
    ))

    adapter = FakeEmbeddingAdapter({})
    adapter.provider_id = "local:consolidation"
    adapter.model_id = "embed-v1"
    planner = SemanticMemorySearch(store, adapter)
    owner_a_plan = asyncio.run(planner.propose_consolidation(
        principal_id="owner-a",
        dimensions=2,
    ))
    owner_b_plan = asyncio.run(planner.propose_consolidation(
        principal_id="owner-b",
        dimensions=2,
    ))

    assert owner_a_plan.candidate_count == 2
    assert len(owner_a_plan.proposals) == 1
    assert owner_b_plan.candidate_count == 1
    assert owner_b_plan.proposals == ()
    assert adapter.inputs == []


def test_cosine_similarity_handles_zero_vectors_and_rejects_dimension_mismatch():
    assert cosine_similarity((0.0, 0.0), (1.0, 0.0)) == 0.0
    assert cosine_similarity((1.0, 0.0), (0.8, 0.6)) == pytest.approx(0.8)
    with pytest.raises(EmbeddingAdapterContractError):
        cosine_similarity((1.0, 0.0), (1.0,))


def test_semantic_search_is_owner_scoped_bounded_and_filters_future_and_superseded():
    future = MemorySnippet(
        memory_id="future",
        content="future memory",
        valid_from_epoch_millis=time.time_ns() // 1_000_000 + 60_000,
    )
    superseded = MemorySnippet(
        memory_id="superseded",
        content="old memory",
        status="superseded",
    )
    semantic = MemorySnippet(
        memory_id="semantic",
        content="semantic project fact",
        importance=0.9,
    )
    unrelated = MemorySnippet(
        memory_id="unrelated",
        content="unrelated recipe",
    )
    reader = FakeMemoryReader(recent=(future, superseded, unrelated, semantic))
    adapter = FakeEmbeddingAdapter({
        "the project context": (1.0, 0.0),
        "unrelated recipe": (0.0, 1.0),
        "semantic project fact": (0.99, 0.01),
    })

    results = asyncio.run(
        SemanticMemorySearch(reader, adapter).search(
            principal_id="authenticated-owner",
            query="the project context",
            limit=4,
        )
    )

    assert [item.memory_id for item in results] == ["semantic", "unrelated"]
    assert reader.recent_calls == [
        {"principal_id": "authenticated-owner", "limit": 31}
    ]
    assert adapter.inputs == [
        ("the project context", "unrelated recipe", "semantic project fact")
    ]


def test_semantic_search_rejects_inconsistent_embedding_dimensions():
    reader = FakeMemoryReader(
        recent=(MemorySnippet(memory_id="m1", content="one"),)
    )

    class BadEmbeddingAdapter:
        provider_id = "bad"
        model_id = "bad"

        async def embed(self, inputs):
            return ((1.0, 0.0), (1.0,))

    with pytest.raises(EmbeddingAdapterContractError):
        asyncio.run(
            SemanticMemorySearch(reader, BadEmbeddingAdapter()).search(
                principal_id="owner",
                query="query",
                limit=4,
            )
        )


def test_hybrid_ranking_keeps_lexical_hits_and_adds_semantic_only_hits():
    lexical = (
        MemorySnippet(memory_id="lexical", content="lexical match"),
    )
    semantic = (
        MemorySnippet(memory_id="semantic", content="semantic match"),
        MemorySnippet(memory_id="lexical", content="lexical match"),
    )

    merged = merge_memory_rankings(lexical, semantic, limit=2)

    assert [item.memory_id for item in merged] == ["lexical", "semantic"]


def test_context_uses_hybrid_memory_retrieval_without_changing_provider_contract():
    lexical = MemorySnippet(memory_id="lexical", content="lexical match")
    semantic = MemorySnippet(memory_id="semantic", content="semantic match")
    reader = FakeMemoryReader(
        lexical=(lexical,),
        recent=(semantic, lexical),
    )
    adapter = FakeEmbeddingAdapter({
        "same conversation topic": (1.0, 0.0),
        "semantic match": (0.99, 0.01),
        "lexical match": (0.0, 1.0),
    })
    assembler = ContextAssembler(
        FakeHistoryReader(),
        reader,
        CanonicalIdentityRepository(),
        memory_limit=2,
        semantic_memory_search=SemanticMemorySearch(reader, adapter),
    )

    result = asyncio.run(
        assembler.assemble(
            CoreTurnRequest(
                conversation_id="semantic-conversation",
                message="same conversation topic",
            ),
            principal_id="owner",
        )
    )

    assert [item.memory_id for item in result.relevant_memories] == [
        "lexical",
        "semantic",
    ]
    assert result.messages[-1].content == "same conversation topic"


def test_semantic_search_uses_indexed_history_when_recent_window_is_empty():
    future = MemorySnippet(
        memory_id="future-indexed",
        content="future indexed fact",
        valid_from_epoch_millis=time.time_ns() // 1_000_000 + 60_000,
    )
    superseded = MemorySnippet(
        memory_id="superseded-indexed",
        content="superseded indexed fact",
        status="superseded",
    )
    historical = MemorySnippet(
        memory_id="historical-indexed",
        content="old but already indexed project fact",
        importance=0.9,
    )
    reader = FakePersistentMemoryReader(indexed=(
        (future, (0.99, 0.01)),
        (superseded, (0.98, 0.02)),
        (historical, (0.97, 0.03)),
    ))
    adapter = FakeEmbeddingAdapter({
        "current project question": (1.0, 0.0),
    })

    results = asyncio.run(
        SemanticMemorySearch(reader, adapter).search(
            principal_id="authenticated-owner",
            query="current project question",
            limit=3,
        )
    )

    assert [item.memory_id for item in results] == ["historical-indexed"]
    assert reader.recent_calls == [
        {"principal_id": "authenticated-owner", "limit": 31}
    ]
    assert reader.indexed_calls == [{
        "principal_id": "authenticated-owner",
        "provider_id": "test-embedding",
        "model_id": "test-embedding-model",
        "dimensions": 2,
        "limit": 128,
        "cursor": None,
    }]
    assert adapter.inputs == [("current project question",)]


def test_semantic_search_walks_bounded_keyset_pages_to_find_older_indexed_memory():
    first = (
        MemorySnippet(memory_id="page-one-a", content="first unrelated memory"),
        MemorySnippet(memory_id="page-one-b", content="second unrelated memory"),
    )
    target = MemorySnippet(
        memory_id="page-two-match",
        content="historical match on the second page",
        importance=1.0,
    )
    cursor = MemoryVectorCursor(
        updated_at_epoch_millis=1_000,
        resource_key="a" * 64,
        scope_key="b" * 64,
    )
    reader = FakePersistentMemoryReader(
        indexed_pages=(
            IndexedMemoryCandidatePage(
                entries=((first[0], (0.0, 1.0)), (first[1], (0.0, 1.0))),
                next_cursor=cursor,
            ),
            IndexedMemoryCandidatePage(
                entries=((target, (0.99, 0.01)),),
                next_cursor=None,
            ),
        )
    )
    adapter = FakeEmbeddingAdapter({"historical project query": (1.0, 0.0)})

    results = asyncio.run(
        SemanticMemorySearch(
            reader,
            adapter,
            historical_candidate_limit=2,
            historical_page_limit=2,
        ).search(
            principal_id="authenticated-owner",
            query="historical project query",
            limit=1,
        )
    )

    assert [item.memory_id for item in results] == ["page-two-match"]
    assert adapter.inputs == [("historical project query",)]
    assert [call["cursor"] for call in reader.indexed_calls] == [None, cursor]
    assert all(call["limit"] == 2 for call in reader.indexed_calls)


def test_semantic_search_rejects_non_advancing_historical_cursor():
    cursor = MemoryVectorCursor(
        updated_at_epoch_millis=1_000,
        resource_key="a" * 64,
        scope_key="b" * 64,
    )
    reader = FakePersistentMemoryReader(
        indexed_pages=(
            IndexedMemoryCandidatePage(entries=(), next_cursor=cursor),
            IndexedMemoryCandidatePage(entries=(), next_cursor=cursor),
        )
    )
    adapter = FakeEmbeddingAdapter({"historical project query": (1.0, 0.0)})

    with pytest.raises(EmbeddingAdapterContractError, match="cursor did not advance"):
        asyncio.run(
            SemanticMemorySearch(
                reader,
                adapter,
                historical_candidate_limit=2,
                historical_page_limit=2,
            ).search(
                principal_id="authenticated-owner",
                query="historical project query",
                limit=1,
            )
        )


def test_recent_semantic_candidates_are_bounded_and_owner_scoped(tmp_path):
    store = SqliteLilaStore(tmp_path / "semantic-memory.sqlite3", KEY)
    for index in range(4):
        asyncio.run(store.save_memory(
            principal_id="owner-a",
            memory=MemorySnippet(
                memory_id=f"owner-a-{index}",
                content=f"Private semantic candidate {index}",
            ),
        ))
    asyncio.run(store.save_memory(
        principal_id="owner-b",
        memory=MemorySnippet(
            memory_id="owner-b-only",
            content="Must never enter owner A's embedding batch",
        ),
    ))

    candidates = asyncio.run(store.load_recent_memories(
        principal_id="owner-a",
        limit=2,
    ))

    assert len(candidates) == 2
    assert all(memory.memory_id.startswith("owner-a-") for memory in candidates)
    with pytest.raises(ValueError, match="semantic candidate limit"):
        asyncio.run(store.load_recent_memories(
            principal_id="owner-a",
            limit=64,
        ))


def _set_minimal_settings_environment(monkeypatch):
    monkeypatch.setenv("AUTH_JWKS_URL", "https://issuer.example/.well-known/jwks.json")
    monkeypatch.setenv("AUTH_ISSUER", "https://issuer.example/")
    monkeypatch.setenv("AUTH_AUDIENCE", "galaxy-android")
    monkeypatch.setenv("GALAXY_ENVIRONMENT", "development")
    for name in (
        "LILA_DATABASE_PATH",
        "LILA_STORAGE_ENCRYPTION_KEY",
        "LILA_STORAGE_ENCRYPTION_KEY_FILE",
        "LILA_PROVIDER_BASE_URL",
        "LILA_MODEL_ID",
        "LILA_PROVIDER_API_KEY",
        "LILA_PROVIDER_API_KEY_FILE",
        "LILA_MEMORY_EMBEDDING_PROVIDER_TYPE",
        "LILA_MEMORY_EMBEDDING_BASE_URL",
        "LILA_MEMORY_EMBEDDING_MODEL_ID",
        "LILA_MEMORY_EMBEDDING_API_KEY",
        "LILA_MEMORY_EMBEDDING_API_KEY_FILE",
        "LILA_MEMORY_EMBEDDING_TIMEOUT_SECONDS",
        "LILA_LOCAL_PROVIDER_PORTS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_settings_configure_local_ollama_embeddings_only_with_encrypted_storage(
    monkeypatch, tmp_path
):
    _set_minimal_settings_environment(monkeypatch)
    monkeypatch.setenv("LILA_DATABASE_PATH", str(tmp_path / "lila.sqlite3"))
    monkeypatch.setenv("LILA_STORAGE_ENCRYPTION_KEY", "01" * 32)
    monkeypatch.setenv("LILA_MEMORY_EMBEDDING_PROVIDER_TYPE", "local")
    monkeypatch.setenv("LILA_MEMORY_EMBEDDING_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("LILA_MEMORY_EMBEDDING_MODEL_ID", "nomic-embed-text")

    settings = Settings.from_env()

    assert settings.lila_memory_embedding_is_configured is True
    assert settings.lila_memory_embedding_model_id == "nomic-embed-text"
    assert settings.lila_memory_embedding_api_key is None


def test_settings_reject_memory_embeddings_without_storage_or_with_cloud_cleartext(
    monkeypatch, tmp_path
):
    _set_minimal_settings_environment(monkeypatch)
    monkeypatch.setenv("LILA_MEMORY_EMBEDDING_PROVIDER_TYPE", "local")
    monkeypatch.setenv("LILA_MEMORY_EMBEDDING_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("LILA_MEMORY_EMBEDDING_MODEL_ID", "nomic-embed-text")
    with pytest.raises(RuntimeError, match="Lila memory embeddings require"):
        Settings.from_env()

    monkeypatch.setenv("LILA_DATABASE_PATH", str(tmp_path / "lila.sqlite3"))
    monkeypatch.setenv("LILA_STORAGE_ENCRYPTION_KEY", "01" * 32)
    monkeypatch.setenv("LILA_MEMORY_EMBEDDING_PROVIDER_TYPE", "cloud")
    monkeypatch.setenv("LILA_MEMORY_EMBEDDING_BASE_URL", "http://embeddings.vendor.com/v1")
    with pytest.raises(RuntimeError, match="LILA_MEMORY_EMBEDDING provider endpoint"):
        Settings.from_env()


def test_settings_load_embedding_secret_from_file_without_repr_leak(monkeypatch, tmp_path):
    _set_minimal_settings_environment(monkeypatch)
    monkeypatch.setenv("LILA_DATABASE_PATH", str(tmp_path / "lila.sqlite3"))
    monkeypatch.setenv("LILA_STORAGE_ENCRYPTION_KEY", "01" * 32)
    monkeypatch.setenv("LILA_MEMORY_EMBEDDING_PROVIDER_TYPE", "cloud")
    monkeypatch.setenv("LILA_MEMORY_EMBEDDING_BASE_URL", "https://embeddings.vendor.com/v1")
    monkeypatch.setenv("LILA_MEMORY_EMBEDDING_MODEL_ID", "embed-small")
    secret = "embedding-secret-from-file"
    secret_file = tmp_path / "embedding-key"
    secret_file.write_text(secret + "\n", encoding="ascii")
    monkeypatch.setenv("LILA_MEMORY_EMBEDDING_API_KEY_FILE", str(secret_file))

    settings = Settings.from_env()

    assert settings.lila_memory_embedding_api_key == secret
    assert secret not in repr(settings)


def test_semantic_search_persists_vectors_and_reuses_them_after_restart(tmp_path):
    path = tmp_path / "semantic-memory.sqlite3"
    memory = MemorySnippet(
        memory_id="persistent-semantic",
        content="persistent memory about the Galaxy project",
    )
    store = SqliteLilaStore(path, KEY)
    asyncio.run(store.save_memory(principal_id="owner", memory=memory))
    adapter = FakeEmbeddingAdapter({
        "the Galaxy project": (1.0, 0.0),
        "persistent memory about the Galaxy project": (0.98, 0.02),
    })

    first = asyncio.run(
        SemanticMemorySearch(store, adapter).search(
            principal_id="owner",
            query="the Galaxy project",
            limit=4,
        )
    )
    assert [item.memory_id for item in first] == ["persistent-semantic"]
    assert adapter.inputs == [
        ("the Galaxy project",),
        ("persistent memory about the Galaxy project",),
    ]

    adapter.inputs.clear()
    reopened = SqliteLilaStore(path, KEY)
    second = asyncio.run(
        SemanticMemorySearch(reopened, adapter).search(
            principal_id="owner",
            query="the Galaxy project",
            limit=4,
        )
    )
    assert [item.memory_id for item in second] == ["persistent-semantic"]
    assert adapter.inputs == [("the Galaxy project",)]

    adapter_v2 = FakeEmbeddingAdapter({
        "the Galaxy project": (1.0, 0.0),
        "persistent memory about the Galaxy project": (0.98, 0.02),
    })
    adapter_v2.model_id = "test-embedding-model-v2"
    third = asyncio.run(
        SemanticMemorySearch(reopened, adapter_v2).search(
            principal_id="owner",
            query="the Galaxy project",
            limit=4,
        )
    )
    assert [item.memory_id for item in third] == ["persistent-semantic"]
    assert adapter_v2.inputs == [
        ("the Galaxy project",),
        ("persistent memory about the Galaxy project",),
    ]


def test_semantic_search_retrieves_indexed_history_beyond_recent_window_owner_scoped(tmp_path):
    path = tmp_path / "historical-semantic-memory.sqlite3"
    store = SqliteLilaStore(path, KEY)
    provider_id = "test-embedding"
    model_id = "test-embedding-model"
    historical = MemorySnippet(
        memory_id="historical-match",
        content="an older indexed memory about the project",
        importance=1.0,
    )
    asyncio.run(store.save_memory(
        principal_id="owner-a",
        memory=historical,
    ))
    asyncio.run(store.save_memory_vectors(
        principal_id="owner-a",
        embeddings=((historical, (1.0, 0.0)),),
        provider_id=provider_id,
        model_id=model_id,
    ))

    # Ensure all following records are newer than the historical record.
    time.sleep(0.003)
    for index in range(31):
        recent = MemorySnippet(
            memory_id=f"recent-{index}",
            content=f"recent unrelated memory {index}",
        )
        asyncio.run(store.save_memory(
            principal_id="owner-a",
            memory=recent,
        ))
        asyncio.run(store.save_memory_vectors(
            principal_id="owner-a",
            embeddings=((recent, (0.0, 1.0)),),
            provider_id=provider_id,
            model_id=model_id,
        ))

    other_owner = MemorySnippet(
        memory_id="owner-b-only",
        content="owner B private historical match",
        importance=1.0,
    )
    asyncio.run(store.save_memory(
        principal_id="owner-b",
        memory=other_owner,
    ))
    asyncio.run(store.save_memory_vectors(
        principal_id="owner-b",
        embeddings=((other_owner, (0.999, 0.001)),),
        provider_id=provider_id,
        model_id=model_id,
    ))

    recent_ids = {
        item.memory_id
        for item in asyncio.run(store.load_recent_memories(
            principal_id="owner-a",
            limit=31,
        ))
    }
    assert "historical-match" not in recent_ids

    adapter = FakeEmbeddingAdapter({
        "historical project query": (1.0, 0.0),
    })
    results = asyncio.run(
        SemanticMemorySearch(store, adapter).search(
            principal_id="owner-a",
            query="historical project query",
            limit=1,
        )
    )

    assert [item.memory_id for item in results] == ["historical-match"]
    assert adapter.inputs == [("historical project query",)]

    owner_b_candidates = asyncio.run(store.load_indexed_memory_candidates(
        principal_id="owner-b",
        provider_id=provider_id,
        model_id=model_id,
        dimensions=2,
        limit=128,
    ))
    assert [memory.memory_id for memory, _ in owner_b_candidates] == [
        "owner-b-only"
    ]
    with pytest.raises(ValueError, match="indexed semantic candidate limit"):
        asyncio.run(store.load_indexed_memory_candidates(
            principal_id="owner-a",
            provider_id=provider_id,
            model_id=model_id,
            dimensions=2,
            limit=129,
        ))


def test_indexed_memory_candidates_use_owner_profile_bound_keyset_pages(tmp_path):
    store = SqliteLilaStore(tmp_path / "semantic-keyset.sqlite3", KEY)
    provider_id = "test-embedding"
    model_id = "test-embedding-model"

    for index in range(5):
        memory = MemorySnippet(
            memory_id=f"keyset-{index}",
            content=f"indexed keyset memory {index}",
        )
        asyncio.run(store.save_memory(principal_id="owner-a", memory=memory))
        asyncio.run(
            store.save_memory_vectors(
                principal_id="owner-a",
                embeddings=((memory, (1.0, float(index))),),
                provider_id=provider_id,
                model_id=model_id,
            )
        )

    first = asyncio.run(
        store.load_indexed_memory_candidates(
            principal_id="owner-a",
            provider_id=provider_id,
            model_id=model_id,
            dimensions=2,
            limit=2,
        )
    )
    second = asyncio.run(
        store.load_indexed_memory_candidates(
            principal_id="owner-a",
            provider_id=provider_id,
            model_id=model_id,
            dimensions=2,
            limit=2,
            cursor=first.next_cursor,
        )
    )
    third = asyncio.run(
        store.load_indexed_memory_candidates(
            principal_id="owner-a",
            provider_id=provider_id,
            model_id=model_id,
            dimensions=2,
            limit=2,
            cursor=second.next_cursor,
        )
    )

    ids = [
        memory.memory_id
        for page in (first, second, third)
        for memory, _ in page
    ]
    assert len(ids) == 5
    assert len(set(ids)) == 5
    assert first.next_cursor is not None
    assert second.next_cursor is not None
    assert third.next_cursor is None

    owner_b = MemorySnippet(
        memory_id="owner-b-keyset",
        content="private owner B vector",
    )
    asyncio.run(store.save_memory(principal_id="owner-b", memory=owner_b))
    asyncio.run(
        store.save_memory_vectors(
            principal_id="owner-b",
            embeddings=((owner_b, (1.0, 0.0)),),
            provider_id=provider_id,
            model_id=model_id,
        )
    )
    with pytest.raises(ValueError, match="does not match owner/profile"):
        asyncio.run(
            store.load_indexed_memory_candidates(
                principal_id="owner-b",
                provider_id=provider_id,
                model_id=model_id,
                dimensions=2,
                limit=2,
                cursor=first.next_cursor,
            )
        )
    with pytest.raises(ValueError, match="does not match owner/profile"):
        asyncio.run(
            store.load_indexed_memory_candidates(
                principal_id="owner-a",
                provider_id=provider_id,
                model_id="different-embedding-model",
                dimensions=2,
                limit=2,
                cursor=first.next_cursor,
            )
        )


def test_managed_embedding_profile_namespace_is_endpoint_scoped():
    def factory(*_args):
        return None

    local = ManagedEmbeddingAdapter(
        provider_type="local",
        config=make_config(base_url="http://127.0.0.1:11434"),
        http_client_factory=factory,
    )
    same_local = ManagedEmbeddingAdapter(
        provider_type="local",
        config=make_config(base_url="http://127.0.0.1:11434/"),
        http_client_factory=factory,
    )
    cloud = ManagedEmbeddingAdapter(
        provider_type="cloud",
        config=make_config(base_url="https://embeddings.vendor.com/v1"),
        http_client_factory=factory,
    )
    assert local.provider_id == same_local.provider_id
    assert local.provider_id != cloud.provider_id
    assert "127.0.0.1" not in local.provider_id
    assert "embeddings.vendor.com" not in cloud.provider_id



def test_semantic_memory_backfill_is_bounded_durable_and_owner_profile_scoped(tmp_path):
    path = tmp_path / "semantic-backfill.sqlite3"
    store = SqliteLilaStore(path, KEY)
    memories = tuple(
        MemorySnippet(
            memory_id=f"backfill-{index}",
            content=f"private backfill source {index}",
            status="superseded" if index == 4 else "confirmed",
        )
        for index in range(5)
    )
    for memory in memories:
        asyncio.run(store.save_memory(principal_id="owner-a", memory=memory))
    other_owner = MemorySnippet(
        memory_id="other-owner-backfill",
        content="owner b private backfill source",
    )
    asyncio.run(store.save_memory(principal_id="owner-b", memory=other_owner))

    provider_id = "local:backfill-test"
    model_id = "embed-backfill-v1"
    adapter = FakeEmbeddingAdapter({
        memory.content: (1.0, float(index + 1))
        for index, memory in enumerate(memories)
        if memory.status != "superseded"
    })
    adapter.provider_id = provider_id
    adapter.model_id = model_id
    search = SemanticMemorySearch(store, adapter)
    first = asyncio.run(search.backfill_once(
        principal_id="owner-a",
        dimensions=2,
        batch_size=2,
    ))
    assert first.state == "progressed"
    assert first.scanned_count == 2
    assert first.complete is False

    database = sqlite3.connect(path)
    try:
        checkpoint = database.execute(
            "SELECT cursor_memory_key, lease_digest, completed, scanned_count "
            "FROM lila_memory_vector_backfills"
        ).fetchone()
        assert checkpoint is not None
        assert checkpoint[0] is not None
        assert checkpoint[1] is None
        assert checkpoint[2] == 0
        assert checkpoint[3] == 2
    finally:
        database.close()

    reopened = SqliteLilaStore(path, KEY)
    resumed_search = SemanticMemorySearch(reopened, adapter)
    progress = first
    for _ in range(4):
        if progress.complete:
            break
        progress = asyncio.run(resumed_search.backfill_once(
            principal_id="owner-a",
            dimensions=2,
            batch_size=2,
        ))
    assert progress.state == "progressed"
    assert progress.complete is True

    eligible = tuple(memory for memory in memories if memory.status != "superseded")
    indexed = asyncio.run(reopened.load_memory_vectors(
        principal_id="owner-a",
        memories=eligible,
        provider_id=provider_id,
        model_id=model_id,
        dimensions=2,
    ))
    assert set(indexed) == {memory.memory_id for memory in eligible}
    assert sum(len(call) for call in adapter.inputs) == len(eligible)
    assert all(
        content != other_owner.content
        for call in adapter.inputs
        for content in call
    )
    assert asyncio.run(reopened.load_memory_vectors(
        principal_id="owner-b",
        memories=(other_owner,),
        provider_id=provider_id,
        model_id=model_id,
        dimensions=2,
    )) == {}

    database_bytes = b"".join(
        candidate.read_bytes()
        for candidate in (
            path,
            path.with_name(path.name + "-wal"),
            path.with_name(path.name + "-shm"),
        )
        if candidate.exists()
    )
    for private_value in (
        b"private backfill source",
        b"owner b private backfill source",
        provider_id.encode(),
        model_id.encode(),
    ):
        assert private_value not in database_bytes


def test_memory_vector_backfill_lease_blocks_concurrent_worker_and_reclaims_after_expiry(tmp_path):
    path = tmp_path / "semantic-backfill-lease.sqlite3"
    store = SqliteLilaStore(path, KEY)
    memory = MemorySnippet(memory_id="leased-memory", content="leased private memory")
    asyncio.run(store.save_memory(principal_id="owner", memory=memory))

    claim = asyncio.run(store.claim_memory_vector_backfill_batch(
        principal_id="owner",
        provider_id="local:lease-test",
        model_id="embed-lease-v1",
        dimensions=2,
        limit=1,
    ))
    assert claim.state == "claimed"

    reopened = SqliteLilaStore(path, KEY)
    busy = asyncio.run(reopened.claim_memory_vector_backfill_batch(
        principal_id="owner",
        provider_id="local:lease-test",
        model_id="embed-lease-v1",
        dimensions=2,
        limit=1,
    ))
    assert busy.state == "busy"

    database = sqlite3.connect(path)
    database.execute("UPDATE lila_memory_vector_backfills SET lease_until_ms=0")
    database.commit()
    database.close()

    reclaimed = asyncio.run(reopened.claim_memory_vector_backfill_batch(
        principal_id="owner",
        provider_id="local:lease-test",
        model_id="embed-lease-v1",
        dimensions=2,
        limit=1,
    ))
    assert reclaimed.state == "claimed"
    assert reclaimed.memories == claim.memories
    assert reclaimed.lease_token != claim.lease_token


def test_memory_update_invalidates_inflight_backfill_lease_and_restarts_checkpoint(tmp_path):
    path = tmp_path / "semantic-backfill-reset.sqlite3"
    store = SqliteLilaStore(path, KEY)
    original = MemorySnippet(memory_id="mutable-backfill", content="original backfill source")
    asyncio.run(store.save_memory(principal_id="owner", memory=original))
    claim = asyncio.run(store.claim_memory_vector_backfill_batch(
        principal_id="owner",
        provider_id="local:backfill-reset",
        model_id="embed-reset-v1",
        dimensions=2,
        limit=1,
    ))
    assert claim.state == "claimed"

    replacement = MemorySnippet(
        memory_id=original.memory_id,
        content="corrected backfill source",
    )
    asyncio.run(store.save_memory(principal_id="owner", memory=replacement))
    with pytest.raises(MemoryVectorBackfillLeaseLost):
        asyncio.run(store.complete_memory_vector_backfill_batch(
            principal_id="owner",
            provider_id="local:backfill-reset",
            model_id="embed-reset-v1",
            dimensions=2,
            batch=claim,
            embeddings=((original, (1.0, 0.0)),),
        ))

    assert asyncio.run(store.load_memory_vectors(
        principal_id="owner",
        memories=(replacement,),
        provider_id="local:backfill-reset",
        model_id="embed-reset-v1",
        dimensions=2,
    )) == {}
    restarted = asyncio.run(store.claim_memory_vector_backfill_batch(
        principal_id="owner",
        provider_id="local:backfill-reset",
        model_id="embed-reset-v1",
        dimensions=2,
        limit=1,
    ))
    assert restarted.state == "claimed"
    assert restarted.memories == (replacement,)


def test_schema_v9_migration_adds_durable_backfill_checkpoint_without_losing_vectors(tmp_path):
    path = tmp_path / "semantic-backfill-migration.sqlite3"
    store = SqliteLilaStore(path, KEY)
    memory = MemorySnippet(
        memory_id="v9-memory",
        content="v9 encrypted memory survives",
    )
    asyncio.run(store.save_memory(principal_id="owner", memory=memory))
    asyncio.run(store.save_memory_vectors(
        principal_id="owner",
        embeddings=((memory, (0.6, 0.8)),),
        provider_id="local:migration-test",
        model_id="embed-v1",
    ))

    database = sqlite3.connect(path)
    database.execute("DROP TABLE lila_memory_vector_backfills")
    database.execute("PRAGMA user_version=9")
    database.commit()
    database.close()

    migrated = SqliteLilaStore(path, KEY)
    asyncio.run(migrated.initialize())
    record = asyncio.run(migrated.get_memory(
        principal_id="owner",
        memory_id="v9-memory",
    ))
    assert record is not None
    assert record.memory.content == "v9 encrypted memory survives"
    assert asyncio.run(migrated.load_memory_vectors(
        principal_id="owner",
        memories=(memory,),
        provider_id="local:migration-test",
        model_id="embed-v1",
        dimensions=2,
    )) == {"v9-memory": (0.6, 0.8)}

    database = sqlite3.connect(path)
    assert database.execute("PRAGMA user_version").fetchone()[0] == 12
    assert database.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name='lila_memory_vector_backfills'"
    ).fetchone() is not None
    database.close()



def test_memory_vector_backfill_status_is_profile_scoped_and_reports_lease_recovery(tmp_path):
    path = tmp_path / "semantic-backfill-status.sqlite3"
    store = SqliteLilaStore(path, KEY)
    memories = (
        MemorySnippet(memory_id="status-memory-a", content="status memory A"),
        MemorySnippet(memory_id="status-memory-b", content="status memory B"),
    )
    for memory in memories:
        asyncio.run(store.save_memory(principal_id="owner-a", memory=memory))
    asyncio.run(store.save_memory(
        principal_id="owner-b",
        memory=MemorySnippet(memory_id="other-owner", content="other owner memory"),
    ))

    def read_status(owner, model="embed-status-v1"):
        return asyncio.run(store.get_memory_vector_backfill_status(
            principal_id=owner,
            provider_id="local:status-test",
            model_id=model,
            dimensions=2,
        ))

    initial = read_status("owner-a")
    other_owner = read_status("owner-b")
    other_profile = read_status("owner-a", "embed-status-v2")
    assert initial.state == "not_started"
    assert initial.scanned_count == 0
    assert initial.remaining_count == 2
    assert other_owner.remaining_count == 1
    assert other_profile.state == "not_started"
    assert other_profile.remaining_count == 2

    claim = asyncio.run(store.claim_memory_vector_backfill_batch(
        principal_id="owner-a",
        provider_id="local:status-test",
        model_id="embed-status-v1",
        dimensions=2,
        limit=1,
    ))
    assert read_status("owner-a").state == "busy"

    database = sqlite3.connect(path)
    database.execute(
        "UPDATE lila_memory_vector_backfills SET lease_until_ms=0 "
        "WHERE lease_until_ms IS NOT NULL"
    )
    database.commit()
    database.close()
    assert read_status("owner-a").state == "running"

    first = asyncio.run(store.complete_memory_vector_backfill_batch(
        principal_id="owner-a",
        provider_id="local:status-test",
        model_id="embed-status-v1",
        dimensions=2,
        batch=claim,
        embeddings=((claim.memories[0], (1.0, 0.0)),),
    ))
    assert first.complete is False
    progress = read_status("owner-a")
    assert progress.state == "running"
    assert progress.scanned_count == 1
    assert progress.remaining_count == 1

    second_claim = asyncio.run(store.claim_memory_vector_backfill_batch(
        principal_id="owner-a",
        provider_id="local:status-test",
        model_id="embed-status-v1",
        dimensions=2,
        limit=1,
    ))
    second = asyncio.run(store.complete_memory_vector_backfill_batch(
        principal_id="owner-a",
        provider_id="local:status-test",
        model_id="embed-status-v1",
        dimensions=2,
        batch=second_claim,
        embeddings=((second_claim.memories[0], (0.0, 1.0)),),
    ))
    assert second.complete is True
    complete = read_status("owner-a")
    assert complete.state == "complete"
    assert complete.scanned_count == 2
    assert complete.remaining_count == 0

    reopened = SqliteLilaStore(path, KEY)
    restored = asyncio.run(reopened.get_memory_vector_backfill_status(
        principal_id="owner-a",
        provider_id="local:status-test",
        model_id="embed-status-v1",
        dimensions=2,
    ))
    assert restored == complete
