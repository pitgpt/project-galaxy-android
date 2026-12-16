import asyncio
import io
import json
import sqlite3
from contextlib import closing
from uuid import uuid4

import httpx

from test_lila_core_api import make_client
from desktop.lila_windows.client import (
    AuthSession,
    ConnectionSettings,
    LilaClient,
)
from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.openai_compatible import (
    OpenAICompatibleConfig,
    OpenAICompatibleModelAdapter,
)
from galaxy_backend.lila_core.service import CoreTurnService
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore

def test_explicit_memory_rejects_empty_command(tmp_path):
    owner = "user-a"
    fact = "Идентификатор проекта Orion — ZK731"
    db_path = tmp_path / "explicit_negative.sqlite3"

    store = SqliteLilaStore(
        db_path,
        bytes(range(32)),
        model_extraction_enabled=False,
    )

    config = OpenAICompatibleConfig(
        provider_id="explicit-negative-fixture",
        base_url="http://127.0.0.1:1234/v1",
        model_id="fixture",
    )

    def offline(req):
        assert req.url.host == "127.0.0.1"
        assert req.url.port == 1234

        body = json.loads(req.content)

        assert body.get("stream") is True, (
            "Unexpected non-stream model request"
        )

        chunks = (
            {"choices": [{"delta": {"content": "OK"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        )
        sse = "".join(
            "data: " + json.dumps(chunk) + "\n\n"
            for chunk in chunks
        ) + "data: [DONE]\n\n"

        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=sse.encode(),
        )

    upstream = httpx.AsyncClient(
        transport=httpx.MockTransport(offline),
        timeout=45.0,
        trust_env=False,
    )

    service = CoreTurnService(
        ContextAssembler(store, store),
        OpenAICompatibleModelAdapter(upstream, config),
        store,
    )

    def count_persisted_memories():
        uri = db_path.resolve().as_uri() + "?mode=ro"

        with closing(sqlite3.connect(uri, uri=True)) as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM lila_memories"
            ).fetchone()[0]

    try:
        with make_client(service, history_reader=store) as api:

            def opener(req, timeout):
                result = api.request(
                    req.get_method(),
                    req.selector,
                    headers=dict(req.header_items()),
                    content=req.data,
                )
                assert result.status_code == 200
                return io.BytesIO(result.content)

            client = LilaClient(
                ConnectionSettings("http://127.0.0.1:18766"),
                opener=opener,
            )
            client.session = AuthSession("user-a-token", owner)

            def send(conversation_id, text):
                client.stream_turn(
                    conversation_id,
                    text,
                    str(uuid4()),
                    lambda _delta: None,
                )

            negative_id = str(uuid4())
            positive_id = str(uuid4())

            # 1. Baseline: empty isolated SQLite.
            asyncio.run(store.initialize())
            assert count_persisted_memories() == 0, "baseline"

            # 2. Negative: whitespace-only explicit command.
            send(negative_id, "Запомни:   ")
            asyncio.run(store.search_relevant_memories(principal_id=owner, query=fact, limit=8))

            assert count_persisted_memories() == 0, (
                "empty explicit command persisted a memory"
            )

            # 3. Positive: same explicit command path.
            send(positive_id, "Запомни: " + fact)
            asyncio.run(store.search_relevant_memories(principal_id=owner, query=fact, limit=8))

            assert count_persisted_memories() == 1, (
                "explicit command must persist exactly one memory"
            )

            # 4. Verify decrypted content and provenance.
            memories = asyncio.run(
                store.search_relevant_memories(
                    principal_id=owner,
                    query=fact,
                    limit=8,
                )
            )

            memory, = memories

            assert memory.content == fact, (
                "persisted fact differs from explicit payload"
            )

            assert [
                (e.conversation_id, e.sequence)
                for e in memory.metadata.evidence
            ] == [(positive_id, 1)], (
                "memory evidence must identify the positive command"
            )

            assert count_persisted_memories() == 1, (
                "memory lookup unexpectedly changed row count"
            )

    finally:
        asyncio.run(upstream.aclose())

