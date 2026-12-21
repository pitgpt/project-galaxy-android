"""Check report preference recall through the streaming client and provider payload."""

import asyncio
import io
import json
import time
from uuid import uuid4

import httpx
from test_lila_core_api import make_client

from desktop.lila_windows.client import AuthSession, ConnectionSettings, LilaClient
from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.memory_model_extraction import LocalModelMemoryExtractor
from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig, OpenAICompatibleModelAdapter
from galaxy_backend.lila_core.service import CoreTurnService
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore


def test_report_preference_cross_chat_uses_request_purpose(tmp_path):
    quote = "В отчётах о тестах сначала указываю упавшие тесты, потом пройденные, потом пропущенные."
    report = "Подведи итоги тестов сборки: 38 прошли, 2 пропущены, 3 упали."
    report_direct = "Составь краткий отчёт о тестах этой сборки."
    near_control = "В чём разница между модульными и интеграционными тестами?"
    far_control = "Что такое SSD?"
    source = "Запомни моё рабочее предпочтение: " + quote
    captured = []

    def event(data):
        return b"data: " + json.dumps(data).encode() + b"\n\n"

    def handler(request):
        assert request.url.host == "127.0.0.1"
        body = json.loads(request.content)
        user_text = body["messages"][-1]["content"]
        if not body.get("stream"):
            answer = json.dumps({"quote": quote if quote in user_text else None}, ensure_ascii=False)
            return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})
        captured.append((user_text, any(quote in m["content"] for m in body["messages"][:-1])))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                event({"choices": [{"delta": {"content": "Synthetic reply."}}]})
                + event({"choices": [{"delta": {}, "finish_reason": "stop"}]})
                + b"data: [DONE]\n\n"
            ),
        )

    store = SqliteLilaStore(tmp_path / "synthetic.sqlite3", bytes(range(32)), model_extraction_enabled=True)
    asyncio.run(store.initialize())
    config = OpenAICompatibleConfig(
        provider_id="fixture", base_url="http://127.0.0.1:1234/v1", model_id="fixture",
    )
    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = CoreTurnService(ContextAssembler(store, store), OpenAICompatibleModelAdapter(upstream, config), store)

    async def process_memory():
        # Let the normal lexical queue defer source messages to the model worker.
        await store.search_relevant_memories(principal_id="user-a", query="отчётах тестах", limit=8)
        extractor = LocalModelMemoryExtractor(upstream, config)
        for _ in range(3):
            await store.process_model_memory_job(extractor, now_ms=int(time.time() * 1000) + 10_000)
        return await store.search_relevant_memories(principal_id="user-a", query="отчётах тестах", limit=8)

    try:
        with make_client(service, history_reader=store) as api:
            def opener(request, timeout):
                response = api.request(
                    request.get_method(), request.selector, headers=dict(request.header_items()), content=request.data,
                )
                assert response.status_code == 200
                return io.BytesIO(response.content)

            client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
            client.session = AuthSession("user-a-token", "user-a")

            def send(conversation_id, content):
                client.stream_turn(conversation_id, content, str(uuid4()), lambda _delta: None)

            send("baseline", report)
            send("source-a", source)
            memory, = (m for m in asyncio.run(process_memory()) if m.content == quote)
            assert memory.metadata is not None
            assert [(ref.conversation_id, ref.sequence) for ref in memory.metadata.evidence] == [("source-a", 1)]
            assert client.get_history("recall-b") == []
            send("recall-b", report)
            send("near-c", near_control)
            send("far-d", far_control)
            send("direct-e", report_direct)
    finally:
        asyncio.run(upstream.aclose())

    assert captured == [
        (report, False), (source, False), (report, True),
        (near_control, False), (far_control, False), (report_direct, True),
    ]
