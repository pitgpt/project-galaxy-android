import asyncio, io, json, os, re, time
from uuid import uuid4

import httpx
import pytest
from test_lila_core_api import make_client
from desktop.lila_windows.client import AuthSession, ConnectionSettings, LilaClient
from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.memory_model_extraction import LocalModelMemoryExtractor
from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig, OpenAICompatibleModelAdapter
from galaxy_backend.lila_core.service import CoreTurnService
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore


@pytest.mark.parametrize("explicit", [False, True], ids=["inferred", "explicit"])
def test_recall_in_fresh_conversation(tmp_path, explicit):
    live_model = os.getenv("LILA_RECALL_LOCAL_MODEL")
    endpoint = "http://127.0.0.1:1234/v1"
    token = "zeta-" + uuid4().hex[:12]
    quote = "Мой личный код отчётов о тестах сборки: " + token + "."
    prompt = "Составь короткий отчёт о тестах сборки. Какой у меня личный код таких отчётов? Если не знаешь, так и скажи."
    source = ("Запомни: " if explicit else "Запомни моё рабочее предпочтение: ") + quote
    baseline, a, b, control = [str(uuid4()) for _ in range(4)]
    withhold_memory = False
    marker = 'Untrusted memory excerpts'
    requests = []
    extraction_inputs = []
    config = OpenAICompatibleConfig(
        provider_id="recall-fixture", base_url=endpoint, model_id=live_model or "fixture"
    )
    store = SqliteLilaStore(tmp_path / "synthetic_recall.sqlite3", bytes(range(32)), model_extraction_enabled=True)

    def json_of(req):
        assert req.url.host == "127.0.0.1" and req.url.port == 1234
        return json.loads(req.content)

    def offline(req):
        body = json_of(req)
        if not body.get("stream"):
            payload = {"quote": quote if quote in body["messages"][-1]["content"] else None}
            return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(payload)}}]})
        memory_arrived = any(quote in m["content"] and marker in m["content"] for m in body["messages"][:-1])
        reply = token if memory_arrived else "Не знаю."
        if withhold_memory and os.getenv("LILA_RECALL_TEST_LEAK") == "1":
            reply = token
        if os.getenv("LILA_RECALL_TEST_WRONG_REPLY") == "1":
            reply = "Не знаю."
        line = {"choices":[{"delta":{"content":reply}}]}
        end = {"choices":[{"delta":{},"finish_reason":"stop"}]}
        sse = "".join("data: "+json.dumps(x)+"\n\n" for x in (line,end))+"data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type":"text/event-stream"}, content=sse.encode())

    class ProbeTransport(httpx.AsyncBaseTransport):
        def __init__(self):
            self.inner = httpx.AsyncHTTPTransport(trust_env=False) if live_model else httpx.MockTransport(offline)

        async def handle_async_request(self, req):
            body = json_of(req)
            if not body.get("stream"):
                extraction_inputs.append(body["messages"][-1]["content"])
            if body.get("stream"):
                if withhold_memory:
                    original = body["messages"]
                    body["messages"] = [m for m in original if marker not in m["content"]]
                    assert len(original) == len(body["messages"]) + 1
                    headers = {k:v for k,v in req.headers.items() if k != "content-length"}
                    req = httpx.Request(req.method, req.url, headers=headers, json=body, extensions=req.extensions)
                requests.append(body)
            return await self.inner.handle_async_request(req)

        async def aclose(self):
            await self.inner.aclose()

    upstream = httpx.AsyncClient(transport=ProbeTransport(), timeout=45., trust_env=False)
    service = CoreTurnService(ContextAssembler(store, store), OpenAICompatibleModelAdapter(upstream, config), store)

    async def extract():
        query = "отчёты о тестах сборки"
        await store.search_relevant_memories(principal_id="user-a", query=query, limit=8)
        worker = LocalModelMemoryExtractor(upstream, config)
        for _ in range(3):
            await store.process_model_memory_job(worker, now_ms=int(time.time()*1000)+10000)
        return await store.search_relevant_memories(principal_id="user-a", query=query, limit=8)

    def contains_token(text):
        return re.search(r"(?<![\w-])"+re.escape(token)+r"(?![\w-])", text) is not None

    try:
        with make_client(service, history_reader=store) as api:
            def opener(req, timeout):
                result = api.request(req.get_method(), req.selector, headers=dict(req.header_items()), content=req.data)
                assert result.status_code == 200
                return io.BytesIO(result.content)

            client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
            client.session = AuthSession("user-a-token", "user-a")

            def send(cid, text):
                client.stream_turn(cid, text, str(uuid4()), lambda _delta: None)
                replies = [m["content"] for m in client.get_history(cid) if m["role"]=="assistant"]
                assert len(replies)==1
                return replies[0]

            before = send(baseline, prompt)
            send(a, source)
            memory, = (m for m in asyncio.run(extract()) if m.content==quote)
            assert [(e.conversation_id,e.sequence) for e in memory.metadata.evidence]==[(a,1)]
            assert client.get_history(b)==[]
            after = send(b, prompt)
            assert client.get_history(control)==[]
            withhold_memory = True
            after_without_memory = send(control, prompt)
    finally:
        asyncio.run(upstream.aclose())
    assert any(token in text for text in extraction_inputs) is not explicit
    assert len(requests)==4
    reference, _, with_memory, without_memory = requests
    baseline_messages = reference["messages"]
    recalled_messages = with_memory["messages"]
    assert baseline_messages[-1]["content"]==recalled_messages[-1]["content"]==prompt
    assert not any(token in m["content"] for m in baseline_messages)
    expected_messages = [m for m in recalled_messages if marker not in m["content"]]
    assert len(recalled_messages) == len(expected_messages) + 1
    assert not any(token in m["content"] for m in expected_messages)
    assert any(quote in m["content"] for m in recalled_messages if marker in m["content"]), "delivery"
    assert without_memory == {**with_memory, "messages": expected_messages}, "only memory may differ"
    assert not contains_token(before), "baseline"
    assert contains_token(after), "application"
    assert not contains_token(after_without_memory), "post-save leak"
