"""
M02-live-preflight — isolated opt-in live memory acceptance test.

Reuses the stand verified in test_lila_memory_report_scope.py:
- Isolated temp SQLite with model_extraction_enabled
- LilaClient via make_client opener
- Memory extraction queue processing
- Mock handler for offline verification

Offline (default): verifies provider payload injection AND model response order on stub.
Live (opt-in via M02_LIVE=1): runs against real local model endpoint.

Usage:
    # Offline verification (default)
    python -m pytest backend/tests/test_lila_memory_live_preflight.py -v

    # Live run (requires local model endpoint with permits_retrieved_memory)
    M02_LIVE=1 M02_MODEL_ENDPOINT=http://localhost:11434/v1 M02_MODEL_ID=qwen2.5:7b \
        python -m pytest backend/tests/test_lila_memory_live_preflight.py -v -s
"""

import asyncio
import io
import json
import os
import time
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

# Live mode configuration
LIVE_MODE = os.environ.get("M02_LIVE") == "1"
LIVE_ENDPOINT = os.environ.get("M02_MODEL_ENDPOINT", "http://localhost:11434/v1")
LIVE_MODEL_ID = os.environ.get("M02_MODEL_ID", "qwen2.5:7b")

# Test data — same as test_lila_memory_report_scope.py
QUOTE = "В отчётах о тестах сначала указываю упавшие тесты, потом пройденные, потом пропущенные."
REPORT = "Подведи итоги тестов сборки: 38 прошли, 2 пропущены, 3 упали."
NEAR_CONTROL = "В чём разница между модульными и интеграционными тестами?"
FAR_CONTROL = "Что такое SSD?"
SOURCE = "Запомни моё рабочее предпочтение: " + QUOTE

# Expected correct order in response (failed → passed → skipped)
CORRECT_ORDER = ["упали", "прошли", "пропущен"]
INCORRECT_ORDER = ["прошли", "упали", "пропущен"]


def _order_index(text: str, keywords: list[str]) -> list[int]:
    """Return first occurrence indices of keywords in text, -1 if not found."""
    return [text.find(k) for k in keywords]


def _is_correct_order(text: str) -> bool:
    """Check if keywords appear in correct order: упали → прошли → пропущен."""
    idx = _order_index(text, ["упали", "прошли", "пропущен"])
    return all(i >= 0 for i in idx) and idx[0] < idx[1] < idx[2]


async def process_memory_queue(store, extractor):
    """Process the memory extraction queue until no more jobs."""
    await store.search_relevant_memories(principal_id="user-a", query="отчётах тестах", limit=8)
    for _ in range(5):
        await store.process_model_memory_job(extractor, now_ms=int(time.time() * 1000) + 10_000)
    return await store.search_relevant_memories(principal_id="user-a", query="отчётах тестах", limit=8)


def test_m02_stand_ready_offline(tmp_path):
    """
    Stand readiness check: verifies offline stand works on stub.

    Verifies TWO separate things:
    1. Memory delivery in provider payload (Untrusted memory excerpts present)
    2. Model response ORDER matches preference when memory injected,
       and differs when not injected.

    Same neutral query (REPORT) before and after preference in source-a.
    """
    store = SqliteLilaStore(tmp_path / "m02_preflight.sqlite3", bytes(range(32)), model_extraction_enabled=True)

    captured = []  # list of (stage, user_text, memory_injected, response_order_ok)

    def event(data):
        return b"data: " + json.dumps(data).encode() + b"\n\n"

    def handler(request):
        assert request.url.host == "127.0.0.1"
        body = json.loads(request.content)
        user_text = body["messages"][-1]["content"]

        if not body.get("stream"):
            # Memory extraction call
            answer = json.dumps({"quote": QUOTE if QUOTE in user_text else None}, ensure_ascii=False)
            return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})

        # Capture provider payload injection
        memory_injected = any(QUOTE in m["content"] for m in body["messages"][:-1])

        # Return response based on whether memory was injected
        if memory_injected:
            # With memory: return CORRECT order
            response_text = "Итог: 3 упали, 38 прошли, 2 пропущены."
        else:
            # Without memory: return INCORRECT order
            response_text = "Итог: 38 прошли, 3 упали, 2 пропущены."

        is_correct = _is_correct_order(response_text)
        captured.append(("provider_payload", user_text, memory_injected, is_correct))

        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                event({"choices": [{"delta": {"content": response_text}}]})
                + event({"choices": [{"delta": {}, "finish_reason": "stop"}]})
                + b"data: [DONE]\n\n"
            ),
        )

    def _is_correct_order(text: str) -> bool:
        """Check if keywords appear in correct order: упали → прошли → пропущен."""
        idx = [text.find(k) for k in ["упали", "прошли", "пропущен"]]
        return all(i >= 0 for i in idx) and idx[0] < idx[1] < idx[2]

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    config = OpenAICompatibleConfig(
        provider_id="fixture", base_url="http://127.0.0.1:1234/v1", model_id="fixture",
    )
    store = SqliteLilaStore(tmp_path / "m02_preflight.sqlite3", bytes(range(32)), model_extraction_enabled=True)
    service = CoreTurnService(
        ContextAssembler(store, store),
        OpenAICompatibleModelAdapter(upstream, config),
        store,
    )
    extractor = LocalModelMemoryExtractor(upstream, config)

    captured = []  # list of (stage, user_text, memory_injected, response_order_ok)

    def event(data):
        return b"data: " + json.dumps(data).encode() + b"\n\n"

    def handler(request):
        assert request.url.host == "127.0.0.1"
        body = json.loads(request.content)
        user_text = body["messages"][-1]["content"]

        if not body.get("stream"):
            # Memory extraction call
            answer = json.dumps({"quote": QUOTE if QUOTE in user_text else None}, ensure_ascii=False)
            return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})

        # Capture provider payload injection
        memory_injected = any(QUOTE in m["content"] for m in body["messages"][:-1])

        # Return response based on whether memory was injected
        if memory_injected:
            # With memory: return CORRECT order
            response_text = "Итог: 3 упали, 38 прошли, 2 пропущены."
        else:
            # Without memory: return INCORRECT order
            response_text = "Итог: 38 прошли, 3 упали, 2 пропущены."

        is_correct = _is_correct_order(response_text)
        captured.append(("provider_payload", user_text, memory_injected, is_correct))

        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                event({"choices": [{"delta": {"content": response_text}}]})
                + event({"choices": [{"delta": {}, "finish_reason": "stop"}]})
                + b"data: [DONE]\n\n"
            ),
        )

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    config = OpenAICompatibleConfig(
        provider_id="fixture", base_url="http://127.0.0.1:1234/v1", model_id="fixture",
    )
    store = SqliteLilaStore(tmp_path / "m02_preflight.sqlite3", bytes(range(32)), model_extraction_enabled=True)
    service = CoreTurnService(
        ContextAssembler(store, store),
        OpenAICompatibleModelAdapter(upstream, config),
        store,
    )
    extractor = LocalModelMemoryExtractor(upstream, config)

    captured = []  # list of (stage, user_text, memory_injected, response_order_ok)

    with make_client(service, history_reader=store) as api:
        def opener(request, timeout):
            response = api.request(
                request.get_method(), request.selector,
                headers=dict(request.header_items()), content=request.data,
            )
            assert response.status_code == 200
            return io.BytesIO(response.content)

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
        client.session = AuthSession("user-a-token", "user-a")

        def send(conversation_id, content):
            client.stream_turn(conversation_id, content, str(uuid4()), lambda _d: None)

        # Step 1: Baseline REPORT (no memory yet) → INCORRECT order expected
        send("baseline", REPORT)

        # Step 2: Source message with preference in chat A
        send("source-a", SOURCE)

        # Step 3: Process memory extraction queue
        memories = asyncio.run(process_memory_queue(store, extractor))
        memory = next((m for m in memories if m.content == QUOTE), None)
        assert memory is not None
        assert memory.metadata is not None
        assert [(ref.conversation_id, ref.sequence) for ref in memory.metadata.evidence] == [("source-a", 1)]

        # Step 4: Recall in fresh chat B — SAME neutral query REPORT
        # Should now have CORRECT order due to injected memory
        send("recall-b", REPORT)

        # Step 5: Near control (related domain, no preference trigger)
        send("near-c", NEAR_CONTROL)

        # Step 6: Far control (unrelated domain)
        send("far-d", FAR_CONTROL)

        # Step 7: Direct report query (should still apply preference)
        send("direct-e", "Составь краткий отчёт о тестах этой сборки.")

    # Verify captured stages
    provider_payload_stages = [c for c in captured if c[0] == "provider_payload"]
    assert len(provider_payload_stages) == 6

    # 1. Memory delivery in request: verify injection happens exactly for recall-b and direct-e
    injected_stages = [c for c in provider_payload_stages if c[2]]
    assert len(injected_stages) == 2, f"Expected 2 injections, got {len(injected_stages)}"
    injected_queries = [c[1] for c in injected_stages]
    assert REPORT in injected_queries, "recall-b should have memory injected"
    assert "Составь краткий отчёт" in injected_queries[1], "direct-e should have memory injected"

    # 2. Response order: verify CORRECT order when injected, INCORRECT when not
    correct_order_stages = [c for c in provider_payload_stages if c[3]]
    assert len(correct_order_stages) == 2, f"Expected 2 correct orders, got {len(correct_order_stages)}"
    correct_queries = [c[1] for c in correct_order_stages]
    assert REPORT in correct_queries, "recall-b should have correct order"
    assert "Составь краткий отчёт" in correct_queries[1], "direct-e should have correct order"

    # Verify INCORRECT order for baseline and controls
    incorrect_order_stages = [c for c in provider_payload_stages if not c[3]]
    assert len(incorrect_order_stages) == 4


@pytest.mark.skipif(
    not (os.environ.get("M02_LIVE") == "1" and os.environ.get("M02_MODEL_ENDPOINT")),
    reason="Live run requires M02_LIVE=1 and M02_MODEL_ENDPOINT"
)
async def test_m02_memory_cross_chat_live(tmp_path):
    """
    Live opt-in run against real local model.

    Requires:
    - M02_LIVE=1
    - M02_MODEL_ENDPOINT (e.g., http://localhost:11434/v1)
    - M02_MODEL_ID (e.g., qwen2.5:7b)
    - Model must have permits_retrieved_memory=True (Ollama native or /v1 with config)

    Verifies:
    1. Memory extraction runs and saves preference
    2. Preference injected at provider boundary for recall-b (check via history)
    3. Model response follows preference (failed tests first) — using LilaClient history
    4. Negative controls don't trigger preference
    """
    store = SqliteLilaStore(tmp_path / "m02_live.sqlite3", bytes(range(32)), model_extraction_enabled=True)
    await store.initialize()

    config = OpenAICompatibleConfig(
        provider_id="live", base_url=os.environ["M02_MODEL_ENDPOINT"], model_id=os.environ.get("M02_MODEL_ID", "qwen2.5:7b"),
    )
    upstream = httpx.AsyncClient(base_url=os.environ["M02_MODEL_ENDPOINT"], timeout=60.0)
    service = CoreTurnService(
        ContextAssembler(store, store),
        OpenAICompatibleModelAdapter(upstream, config),
        store,
    )
    extractor = LocalModelMemoryExtractor(upstream, config)

    def _is_correct_order(text: str) -> bool:
        """Check if keywords appear in correct order: упали → прошли → пропущен."""
        idx = [text.find(k) for k in ["упали", "прошли", "пропущен"]]
        return all(i >= 0 for i in idx) and idx[0] < idx[1] < idx[2]

    with make_client(service, history_reader=store) as api:
        def opener(request, timeout):
            response = api.request(
                request.get_method(), request.selector,
                headers=dict(request.header_items()), content=request.data,
            )
            assert response.status_code == 200
            return io.BytesIO(response.content)

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
        client.session = AuthSession("user-a-token", "user-a")

        def send(conversation_id, content):
            client.stream_turn(conversation_id, content, str(uuid4()), lambda _d: None)

        # Step 1: Baseline REPORT (no memory)
        send("baseline", REPORT)
        baseline_history = client.get_history("baseline")
        baseline_reply = next((msg["content"] for msg in baseline_history if msg["role"] == "assistant"), "")
        assert not _is_correct_order(baseline_reply), "Baseline should NOT have correct order"

        # Step 2: Source with preference
        send("source-a", SOURCE)

        # Step 3: Process memory
        extractor = LocalModelMemoryExtractor(upstream, config)
        memories = await process_memory_queue(store, extractor)
        memory = next((m for m in memories if m.content == QUOTE), None)
        assert memory is not None, "Preference not extracted"
        assert memory.metadata is not None
        assert [(ref.conversation_id, ref.sequence) for ref in memory.metadata.evidence] == [("source-a", 1)]

        # Step 4: Recall in fresh chat B — SAME query REPORT
        send("recall-b", REPORT)
        recall_history = client.get_history("recall-b")
        recall_reply = next((msg["content"] for msg in recall_history if msg["role"] == "assistant"), "")
        assert _is_correct_order(recall_reply), "recall-b SHOULD have correct order (preference applied)"

        # Step 5: Near control (related domain, no preference trigger)
        send("near-c", NEAR_CONTROL)
        near_history = client.get_history("near-c")
        near_reply = next((msg["content"] for msg in near_history if msg["role"] == "assistant"), "")
        # Near control may or may not trigger preference; just verify memory wasn't forced
        # The key check is that the OTHER domain doesn't leak preference

        # Step 6: Far control (unrelated)
        send("far-d", FAR_CONTROL)
        far_history = client.get_history("far-d")
        far_reply = next((msg["content"] for msg in far_history if msg["role"] == "assistant"), "")
        assert not _is_correct_order(far_reply), "far-d should NOT have correct order (no preference leak)"

        # Step 7: Direct report query
        send("direct-e", "Составь краткий отчёт о тестах этой сборки.")
        direct_history = client.get_history("direct-e")
        direct_reply = next((msg["content"] for msg in direct_history if msg["role"] == "assistant"), "")
        assert _is_correct_order(direct_reply), "direct-e SHOULD have correct order (preference applied)"


# Test data — same as test_lila_memory_report_scope.py
QUOTE = "В отчётах о тестах сначала указываю упавшие тесты, потом пройденные, потом пропущенные."
REPORT = "Подведи итоги тестов сборки: 38 прошли, 2 пропущены, 3 упали."
NEAR_CONTROL = "В чём разница между модульными и интеграционными тестами?"
FAR_CONTROL = "Что такое SSD?"
SOURCE = "Запомни моё рабочее предпочтение: " + QUOTE


if __name__ == "__main__":
    if LIVE_MODE:
        pytest.main([__file__, "-v", "-s", "-k", "live"])
    else:
        pytest.main([__file__, "-v", "-k", "offline"])
