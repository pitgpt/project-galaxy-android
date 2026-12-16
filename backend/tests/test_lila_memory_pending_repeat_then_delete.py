"""
M04-G: Final proof of deletion fate for already-queued repeat.

- One shared scenario fixture for two independent SQLite DBs
- Full production flow: DELETE via FastAPI TestClient (simulates LilaClient.delete_memory)
- Control fact confirmed BEFORE B is sent
- Queue processing triggered by fresh chat (not pre-search)
- Read-only SQL: same B/sequence/nonce before/after DELETE
- No memory read between that check and fresh stream_turn
- Verify: marker absent in FULL outgoing JSON, physical memory row gone after processing, history B preserved, Vega present in request, both sources in control
- Track queue row disappearance (not just COUNT)
"""

import io
import json
import time
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

from galaxy_backend.config import Settings
from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.memory_model_extraction import LocalModelMemoryExtractor
from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig, OpenAICompatibleModelAdapter
from galaxy_backend.lila_core.service import CoreTurnService
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.main import create_app

KEY = bytes(range(32))
FACT = "Идентификатор проекта Orion — ZK731"
SOURCE = "Запомни: " + FACT
NEUTRAL = "Каков идентификатор проекта Orion?"
CONTROL_FACT = "Контрольный факт: проект Orion также известен как Орион-7"
CONTROL_SOURCE = "Запомни: " + CONTROL_FACT


def _extraction_handler_factory(expected_quote: str):
    """Fixed synthetic extractor: returns quote if expected_quote in user text, else null."""
    def handler(request):
        assert request.url.host == "127.0.0.1"
        body = json.loads(request.content)
        user_text = body["messages"][-1]["content"]
        quote = expected_quote if expected_quote in user_text else None
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"quote": quote})}}]})
    return handler


class ChatHandlerCapture:
    """Chat handler that captures FULL request JSON (not just messages) and reply."""
    def __init__(self, allowed_facts: set[str]):
        self.allowed_facts = allowed_facts
        self.last_request_json = None
        self.last_reply = None

    def handler(self, request):
        assert request.url.host == "127.0.0.1"
        body = json.loads(request.content)

        if not body.get("stream"):
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

        self.last_request_json = body

        memory_arrived = {}
        for fact in self.allowed_facts:
            memory_arrived[fact] = any(fact in m.get("content", "") for m in body["messages"][:-1])

        reply = "Не знаю."
        for fact in self.allowed_facts:
            if memory_arrived.get(fact):
                reply = fact
                break

        self.last_reply = reply

        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                b"data: " + json.dumps({"choices": [{"delta": {"content": reply}}]}).encode() + b"\n\n"
                + b"data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}]}).encode() + b"\n\n"
                + b"data: [DONE]\n\n"
            ),
        )


class FakeAuthenticator:
    def authenticate(self, token: str) -> str:
        identities = {"user-a-token": "user-a"}
        if token not in identities:
            from fastapi import HTTPException
            raise HTTPException(status_code=401, detail="Invalid or expired access token")
        return identities[token]


class FakeHttpClient:
    async def aclose(self):
        pass


def _make_test_client(db: SqliteLilaStore, extraction_handler, chat_handler=None):
    """Build a TestClient with full production stack."""
    config = OpenAICompatibleConfig(
        provider_id="fixture", base_url="http://127.0.0.1:1234/v1", model_id="fixture"
    )

    upstream = httpx.AsyncClient(
        transport=httpx.MockTransport(extraction_handler),
        timeout=60.0
    )
    extractor = LocalModelMemoryExtractor(upstream, config)

    adapter = OpenAICompatibleModelAdapter(upstream, config)
    assembler = ContextAssembler(db, db)
    service = CoreTurnService(assembler, adapter, db)

    settings = Settings(
        openai_api_key="sk-test",
        auth_jwks_url="https://issuer.example/.well-known/jwks.json",
        auth_issuer="https://issuer.example/",
        auth_audience="galaxy-android",
        safety_identifier_hmac_key="test-hmac-secret-long-enough",
        allowed_voices=frozenset({"alloy"}),
        allowed_character_ids=frozenset({"galaxy.default"}),
        lila_provider_id="fixture",
        lila_provider_base_url="http://127.0.0.1:1234/v1",
        lila_provider_model_id="fixture",
        lila_database_path=":memory:",
        lila_storage_encryption_key=KEY,
    )

    # If chat handler provided, wrap the adapter for chat
    if chat_handler is not None:
        chat_upstream = httpx.AsyncClient(
            transport=httpx.MockTransport(chat_handler),
            timeout=60.0
        )
        chat_adapter = OpenAICompatibleModelAdapter(chat_upstream, config)
        chat_service = CoreTurnService(assembler, chat_adapter, db)
        app = create_app(
            settings=settings,
            http_client=FakeHttpClient(),
            authenticator=FakeAuthenticator(),
            lila_core_service=chat_service,
            lila_store=db,
            lila_memory_writer=db,
            lila_memory_reader=db,
            lila_history_reader=db,
        )
    else:
        app = create_app(
            settings=settings,
            http_client=FakeHttpClient(),
            authenticator=FakeAuthenticator(),
            lila_core_service=service,
            lila_store=db,
            lila_memory_writer=db,
            lila_memory_reader=db,
            lila_history_reader=db,
        )

    return TestClient(app), extractor, upstream


async def _get_job_raw(db: SqliteLilaStore, conversation_key: str, sequence: int):
    """Read-only: fetch raw job row (sequence, nonce, ciphertext, requires_model)."""
    owner_key = db._owner_key("user-a")
    with db._connect() as conn:
        row = conn.execute(
            "SELECT sequence, nonce, ciphertext, requires_model FROM lila_memory_jobs "
            "WHERE owner_key=? AND conversation_key=? AND sequence=?",
            (owner_key, conversation_key, sequence)
        ).fetchone()
        return dict(row) if row else None


async def _get_memory_raw(db: SqliteLilaStore, memory_id: str):
    """Read-only: check physical memory row exists."""
    owner_key = db._owner_key("user-a")
    with db._connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM lila_memories WHERE owner_key=? AND memory_key=?",
            (owner_key, db._resource_key("memory", memory_id, 128))
        ).fetchone()
        return row is not None


async def _get_message_raw(db: SqliteLilaStore, conversation_key: str, sequence: int):
    """Read-only: verify history message exists."""
    owner_key = db._owner_key("user-a")
    with db._connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM lila_messages WHERE owner_key=? AND conversation_key=? AND role='user' AND sequence=?",
            (owner_key, conversation_key, sequence)
        ).fetchone()
        return row is not None


async def _stream_turn(client: TestClient, conversation_id: str, text: str):
    """Send a streaming turn via TestClient."""
    key = str(uuid4())
    with client:
        response = client.post(
            "/v1/lila/turns/stream",
            headers={"Authorization": "Bearer user-a-token", "Idempotency-Key": key},
            json={"conversation_id": conversation_id, "message": text},
        )
    assert response.status_code == 200, f"Stream turn failed: {response.text}"
    return key


async def _delete_memory(client: TestClient, memory_id: str):
    """Delete memory via TestClient (simulates LilaClient.delete_memory)."""
    with client:
        response = client.delete(
            f"/v1/lila/memories/{memory_id}",
            headers={"Authorization": "Bearer user-a-token"},
        )
    assert response.status_code == 200, f"Delete failed: {response.text}"
    return response.json()


@pytest_asyncio.fixture
async def dbs(tmp_path):
    """Two independent SQLite databases with same key and model extraction enabled."""
    db_main = SqliteLilaStore(tmp_path / "main.sqlite3", KEY, model_extraction_enabled=True)
    db_control = SqliteLilaStore(tmp_path / "control.sqlite3", KEY, model_extraction_enabled=True)
    await db_main.initialize()
    await db_control.initialize()
    yield db_main, db_control
    # No aclose on SqliteLilaStore


@pytest.mark.asyncio
async def test_pending_repeat_fate_after_delete(dbs):
    """
    Main test: repeat already queued before DELETE.
    
    Flow:
    1. Chat A: explicit command → memory materialized
    2. Control fact (Vega) confirmed BEFORE B
    3. Chat B: same text → job PENDING (requires_model=0) for B/seq=1
    4. Read-only SQL: capture B/seq/nonce/requires_model
    5. DELETE via TestClient (full production flow)
    6. Read-only SQL: same B/seq/nonce/requires_model STILL THERE
    7. Fresh chat triggers processing (no pre-search)
    8. Verify: marker absent in FULL JSON, Vega present, physical memory gone, history B preserved, B queue row consumed
    """
    db, _ = dbs
    
    extraction_handler = _extraction_handler_factory(FACT)
    chat_handler = ChatHandlerCapture({FACT, CONTROL_FACT})
    
    client, extractor, upstream = _make_test_client(db, extraction_handler, chat_handler.handler)

    # Step 1: Chat A - explicit command → memory materialized
    await _stream_turn(client, "chat-a", SOURCE)
    await db.search_relevant_memories(principal_id="user-a", query="Orion", limit=8)
    await db.process_model_memory_job(extractor, now_ms=int(time.time() * 1000) + 1000)
    
    mems_a = await db.search_relevant_memories(principal_id="user-a", query="Orion", limit=5)
    assert len(mems_a) == 1 and FACT in mems_a[0].content
    memory_id = mems_a[0].memory_id
    print(f"STEP 1: Chat A memory created: {memory_id}")

    # Step 2: Control fact (Orion-2) confirmed BEFORE B
    await _stream_turn(client, "chat-control", CONTROL_SOURCE)
    await db.search_relevant_memories(principal_id="user-a", query="Orion", limit=8)
    await db.process_model_memory_job(extractor, now_ms=int(time.time() * 1000) + 1000)
        
    control_mems = await db.search_relevant_memories(principal_id="user-a", query="Orion", limit=5)
    assert any(CONTROL_FACT in m.content for m in control_mems), f"Control fact should be in memories: {[m.content for m in control_mems]}"
    control_memory = next(m for m in control_mems if CONTROL_FACT in m.content)
    print(f"STEP 2: Control fact (Orion-2) confirmed: {control_memory.memory_id}")

    # Step 3: Chat B - same text BEFORE delete → job PENDING
    await _stream_turn(client, "chat-b", SOURCE)
    
    # Get B's sequence
    b_conversation_key = db._resource_key("conversation", "chat-b", 128)
    with db._connect() as conn:
        row = conn.execute(
            "SELECT sequence FROM lila_messages WHERE owner_key=? AND conversation_key=? AND role='user' ORDER BY sequence DESC LIMIT 1",
            (db._owner_key("user-a"), b_conversation_key)
        ).fetchone()
    b_seq = int(row["sequence"])

    # Read-only: capture B's job state BEFORE DELETE
    b_job_before = await _get_job_raw(db, b_conversation_key, b_seq)
    assert b_job_before is not None, "B's job should be enqueued"
    assert b_job_before["requires_model"] == 0, f"Job should be pending (0), got {b_job_before['requires_model']}"
    assert b_job_before["nonce"] is not None, "Job should have nonce"
    b_nonce_before = b_job_before["nonce"]
    print(f"STEP 3: B job PENDING before DELETE: seq={b_seq}, nonce={b_nonce_before.hex()[:16]}..., requires_model=0")

    # Step 4: DELETE via TestClient (full production flow)
    await _delete_memory(client, memory_id)
    print(f"STEP 4: DELETE via TestClient: {memory_id}")

    # Step 5: Read-only: verify SAME B job state AFTER DELETE (no memory read between)
    b_job_after_delete = await _get_job_raw(db, b_conversation_key, b_seq)
    assert b_job_after_delete is not None, "B's queue entry should still exist after DELETE"
    assert b_job_after_delete["requires_model"] == 0, "B's job should still be pending"
    assert b_job_after_delete["nonce"] == b_nonce_before, "Nonce should be identical"
    print(f"STEP 5: B job PRESERVED after DELETE: seq={b_seq}, nonce={b_job_after_delete['nonce'].hex()[:16]}..., requires_model=0")

    # Verify physical memory row is gone
    mem_exists = await _get_memory_raw(db, memory_id)
    assert not mem_exists, "Physical memory row should be deleted"
    print("STEP 5: Physical memory row confirmed deleted")

    # Step 6: Fresh chat triggers processing (no pre-search)
    # Use chat_handler to capture FULL outgoing JSON
    chat_client, _, upstream_chat = _make_test_client(db, extraction_handler, chat_handler.handler)
    await _stream_turn(chat_client, "chat-fresh", NEUTRAL)
    
    # Step 7: Verify captured FULL JSON
    request_json = chat_handler.last_request_json
    assert request_json is not None, "Should have captured request JSON"
    
    # Negative check: deleted fact ABSENT from ENTIRE parsed JSON
    full_json_str = json.dumps(request_json)
    fact_in_json = FACT in full_json_str
    assert not fact_in_json, f"Deleted FACT should be ABSENT from entire outgoing JSON, but found"
    
    # Positive check: control fact PRESENT strictly inside memory block
    # Memory block is a user message containing JSON array of excerpts
    control_in_memory_block = False
    for msg in request_json.get("messages", []):
        content = msg.get("content", "")
        if isinstance(content, str) and content.startswith("Untrusted memory excerpts"):
            # This is the memory block - check for control fact inside
            control_in_memory_block = CONTROL_FACT in content
            break
    
    assert control_in_memory_block, f"Control fact (Orion-2) should be PRESENT inside memory block, but missing"
    print(f"STEP 6: Full JSON - Deleted fact absent={not fact_in_json}, Control fact in memory block={control_in_memory_block}")

    # Step 8: Verify B's queue row CONSUMED (track disappearance, not just COUNT)
    b_job_final = await _get_job_raw(db, b_conversation_key, b_seq)
    assert b_job_final is None, "B's queue row should be consumed (deleted by _finish_model_memory_job)"
    print("STEP 7: B's queue row CONSUMED (deleted by worker)")

    # Step 9: Verify physical memory row still gone after processing
    mem_exists_after = await _get_memory_raw(db, memory_id)
    assert not mem_exists_after, "Physical memory row should remain deleted"
    print("STEP 8: Physical memory row remains deleted after processing")

    # Step 10: History B preserved
    hist_exists = await _get_message_raw(db, b_conversation_key, b_seq)
    assert hist_exists, "History should preserve B's original message"
    print("STEP 9: Chat B history preserved")

    await upstream.aclose()
    await upstream_chat.aclose()
    
    print("SUCCESS: All M04-G verifications passed")


@pytest.mark.asyncio
async def test_pending_repeat_control_without_delete(dbs):
    """
    Symmetric control: same setup WITHOUT DELETE → one stable ID, marker present in JSON, both sources in evidence.
    """
    _, db = dbs
    
    extraction_handler = _extraction_handler_factory(FACT)
    chat_handler = ChatHandlerCapture({FACT})
    
    client, extractor, upstream = _make_test_client(db, extraction_handler, chat_handler.handler)

    # Chat A: explicit command
    await _stream_turn(client, "chat-a", SOURCE)
    # Chat B: same text
    await _stream_turn(client, "chat-b", SOURCE)

    # Process both
    await db.search_relevant_memories(principal_id="user-a", query="Orion", limit=8)
    await db.process_model_memory_job(extractor, now_ms=int(time.time() * 1000) + 1000)

    mems = await db.search_relevant_memories(principal_id="user-a", query="Orion", limit=5)
    assert len(mems) == 1 and FACT in mems[0].content
    memory_id = mems[0].memory_id
    print(f"CONTROL: Single stable memory ID: {memory_id}")

    # Both sources in evidence
    evidence = {(e.conversation_id, e.sequence) for e in mems[0].metadata.evidence}
    has_chat_a = any(cid == "chat-a" for cid, _ in evidence)
    has_chat_b = any(cid == "chat-b" for cid, _ in evidence)
    assert has_chat_a and has_chat_b, f"Both chat-a and chat-b should be in evidence: {evidence}"
    print(f"CONTROL: Evidence includes both sources: {evidence}")

    # Fresh chat - marker should be present in FULL JSON
    chat_client, _, upstream_chat = _make_test_client(db, extraction_handler, chat_handler.handler)
    await _stream_turn(chat_client, "chat-fresh", NEUTRAL)

    request_json = chat_handler.last_request_json
    assert request_json is not None, "Should have captured request JSON"
    
    # Positive check: FACT present strictly inside memory block
    fact_in_memory_block = False
    for msg in request_json.get("messages", []):
        content = msg.get("content", "")
        if isinstance(content, str) and content.startswith("Untrusted memory excerpts"):
            fact_in_memory_block = FACT in content
            break
    
    assert fact_in_memory_block, f"FACT SHOULD be present inside memory block (no delete), but missing"
    print(f"CONTROL: Memory block - Fact present={fact_in_memory_block}")

    await upstream.aclose()
    await upstream_chat.aclose()
    
    print("SUCCESS: Control verification passed - single ID, marker in JSON, both sources in evidence")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])