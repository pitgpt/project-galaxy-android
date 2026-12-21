import httpx
import pytest

from galaxy_backend.lila_core.memory_model_extraction import LocalModelMemoryExtractor
from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore


@pytest.mark.asyncio
async def test_local_extraction_retries_after_restart_and_only_accepts_original_user_quotes(tmp_path):
    database_path = tmp_path / "memory.sqlite3"
    key = bytes(range(32))
    store = SqliteLilaStore(database_path, key, model_extraction_enabled=True)
    quote = "I use the cobalt stencil for the lantern register."
    for chat, text in (("chat-1", quote), ("chat-2", "Tell me a story.")):
        await store.append_turn(
            principal_id="owner", conversation_id=chat, user_message=text,
            assistant_message="I use an invented violet pen.",
        )
    await store.search_relevant_memories(principal_id="owner", query="cobalt", limit=8)
    assert not await store.search_relevant_memories(principal_id="owner", query="cobalt", limit=8)
    reopened = SqliteLilaStore(database_path, key, model_extraction_enabled=True)
    await reopened.initialize()
    failure = True

    async def handler(request):
        body = request.content.decode()
        assert request.url.host == "127.0.0.1"
        assert "invented violet pen" not in body
        if failure:
            return httpx.Response(503)
        candidate = quote if "cobalt stencil" in body else "invented violet pen"
        return httpx.Response(200, json={"choices": [{"message": {"content": (
            '{"quote": "' + candidate + '"}'
        )}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        extractor = LocalModelMemoryExtractor(client, OpenAICompatibleConfig(
            provider_id="test", base_url="http://127.0.0.1:1234/v1", model_id="test-extractor",
        ))
        await reopened.process_model_memory_job(extractor, now_ms=1000)
        failure = False
        for _ in range(2):
            await reopened.process_model_memory_job(extractor, now_ms=100_000)
    memory, = await reopened.search_relevant_memories(principal_id="owner", query="cobalt", limit=8)
    assert memory.content == quote
    assert memory.metadata.kind == "observation"
    assert memory.metadata.origin == "model_selected_user_quote"
    assert [(ref.conversation_id, ref.sequence) for ref in memory.metadata.evidence] == [("chat-1", 1)]
    assert not await reopened.search_relevant_memories(principal_id="owner", query="violet", limit=8)
