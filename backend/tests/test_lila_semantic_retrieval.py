import json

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

    async def handler(request):
        assert request.url.host == "127.0.0.1"
        inputs = json.loads(request.content)["input"]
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
        offline = True
        assert await reader.search_relevant_memories(principal_id="owner", query="beacon", limit=5) == (target,)


def test_embedding_adapter_rejects_non_loopback_endpoints():
    with pytest.raises(ValueError, match="loopback"):
        OpenAICompatibleEmbeddingAdapter(
            object(), OpenAICompatibleConfig(
                provider_id="test", base_url="https://provider.example/v1", model_id="embedding-model",
            ),
        )
