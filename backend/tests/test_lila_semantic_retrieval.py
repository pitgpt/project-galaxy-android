import json
import sqlite3
from contextlib import closing

import httpx
import pytest

from galaxy_backend.lila_core.embeddings import OpenAICompatibleEmbeddingAdapter
from galaxy_backend.lila_core.memory import MemorySnippet
from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig
from galaxy_backend.lila_core.semantic_retrieval import HybridMemoryReader
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore


@pytest.mark.asyncio
async def test_local_semantic_search_recovers_paraphrase_and_falls_back(tmp_path):
    store = SqliteLilaStore(tmp_path / "memory.sqlite3", bytes(range(32)))
    target = MemorySnippet(memory_id="target", content="The beacon is made from cobalt glass.")
    distractor = MemorySnippet(memory_id="noise", content="The signpost was painted yellow.")
    await store.save_memory(principal_id="owner", memory=target)
    await store.save_memory(principal_id="owner", memory=distractor)
    await store.save_memory(
        principal_id="other", memory=MemorySnippet(memory_id="private", content="Private other owner"),
    )
    query = "What material forms our lighthouse lantern?"
    assert not await store.search_relevant_memories(principal_id="owner", query=query, limit=5)

    offline = False
    embedding_batches = []

    async def handler(request):
        assert request.url.host == "127.0.0.1"
        inputs = json.loads(request.content)["input"]
        embedding_batches.append(inputs)
        assert "Private other owner" not in inputs
        if offline:
            return httpx.Response(503)
        return httpx.Response(200, json={"data": [
            {"index": index, "embedding": [0.0, 1.0] if text == distractor.content else [1.0, 0.0]}
            for index, text in reversed(tuple(enumerate(inputs)))
        ]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = OpenAICompatibleEmbeddingAdapter(
            client, OpenAICompatibleConfig(
                provider_id="test", base_url="http://127.0.0.1:1234/v1", model_id="embedding-model",
            ),
        )
        reader = HybridMemoryReader(store, adapter)
        assert await reader.search_relevant_memories(principal_id="owner", query=query, limit=5) == (target,)
        reopened = SqliteLilaStore(tmp_path / "memory.sqlite3", bytes(range(32)))
        recovered_reader = HybridMemoryReader(reopened, adapter)
        assert await recovered_reader.search_relevant_memories(principal_id="owner", query=query, limit=5) == (target,)
        assert embedding_batches[-1] == [query]
        with closing(sqlite3.connect(tmp_path / "memory.sqlite3")) as connection:
            cached = connection.execute("SELECT ciphertext FROM lila_memory_vectors").fetchall()
            assert len(cached) == 2
            assert all(b"[1.0,0.0]" not in value for (value,) in cached)
        assert await reopened.load_cached_memory_vectors(
            principal_id="other", cache_namespace=adapter.cache_namespace, memories=(target,)
        ) == {}
        backup = tmp_path / "backup" / "semantic.sqlite3"
        await reopened.backup_to(backup)
        restored = SqliteLilaStore(backup, bytes(range(32)))
        assert restored.verify_backup() == SqliteLilaStore._SCHEMA_VERSION
        assert await restored.load_cached_memory_vectors(
            principal_id="owner", cache_namespace=adapter.cache_namespace, memories=(target,)
        ) == {"target": (1.0, 0.0)}
        await reopened.save_memory(principal_id="owner", memory=target.model_copy(update={"content": "Steel beacon."}))
        with closing(sqlite3.connect(tmp_path / "memory.sqlite3")) as connection:
            assert connection.execute("SELECT COUNT(*) FROM lila_memory_vectors").fetchone()[0] == 1
        assert await reopened.delete_memory(principal_id="owner", memory_id=distractor.memory_id)
        with closing(sqlite3.connect(tmp_path / "memory.sqlite3")) as connection:
            assert connection.execute("SELECT COUNT(*) FROM lila_memory_vectors").fetchone()[0] == 0
        offline = True
        fallback, = await recovered_reader.search_relevant_memories(principal_id="owner", query="beacon", limit=5)
        assert fallback.content == "Steel beacon."


@pytest.mark.asyncio
async def test_historical_semantic_index_resumes_after_restart_and_recalls_an_older_record(tmp_path):
    path = tmp_path / "long-history.sqlite3"
    key = bytes(range(32))
    owner = "owner"
    store = SqliteLilaStore(path, key)
    target = MemorySnippet(memory_id="old", content="The beacon is made from cobalt glass.")
    await store.save_memory(principal_id=owner, memory=target)
    for index in range(32):
        await store.save_memory(
            principal_id=owner, memory=MemorySnippet(memory_id=f"new-{index}", content=f"Inventory paper {index}."),
        )
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "UPDATE lila_memories SET updated_at_ms=1 WHERE memory_key=?",
            (store._resource_key("memory", target.memory_id, 128),),
        )
    assert target not in await store.load_semantic_candidates(principal_id=owner)
    query = "What material forms our lighthouse lantern?"
    batches = []

    async def handler(request):
        inputs = json.loads(request.content)["input"]
        batches.append(tuple(inputs))
        return httpx.Response(200, json={"data": [
            {"index": index, "embedding": [1.0, 0.0] if item in (target.content, query) else [0.0, 1.0]}
            for index, item in enumerate(inputs)
        ]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = OpenAICompatibleEmbeddingAdapter(client, OpenAICompatibleConfig(
            provider_id="test", base_url="http://127.0.0.1:1234/v1", model_id="test-embedding",
        ))
        reader = HybridMemoryReader(store, adapter)
        assert not await reader.search_relevant_memories(principal_id=owner, query=query, limit=5)
        await reader.backfill_once()
        reopened = SqliteLilaStore(path, key)
        reader = HybridMemoryReader(reopened, adapter)
        for _ in range(5):
            await reader.backfill_once()
        assert await reader.search_relevant_memories(principal_id=owner, query=query, limit=5) == (target,)
        assert batches[-1] == (query,)
        assert await reopened.delete_memory(principal_id=owner, memory_id=target.memory_id)
        assert not await reader.search_relevant_memories(principal_id=owner, query=query, limit=5)


def test_embedding_adapter_rejects_non_loopback_endpoints():
    with pytest.raises(ValueError, match="loopback"):
        OpenAICompatibleEmbeddingAdapter(
            object(), OpenAICompatibleConfig(
                provider_id="test", base_url="https://provider.example/v1", model_id="embedding-model",
            ),
        )
