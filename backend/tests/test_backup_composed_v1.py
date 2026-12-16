"""
BACKUP-COMPOSED-V1: Functional backup/restore test for Galaxy/Lila Core.

Tests the complete round-trip: startup → synthetic data (owners, history, memory, image asset)
→ backup → restore to new path → reopen full app → verify integrity & owner isolation.
Uses only synthetic transport, no live services, no production DB.
"""

import asyncio
import hashlib
import json
import os
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from test_lila_core_api import FakeAuthenticator, FakeHttpClient, make_settings
from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.memory import MemorySnippet
from galaxy_backend.lila_core.memory_model_extraction import LocalModelMemoryExtractor
from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig, OpenAICompatibleModelAdapter
from galaxy_backend.lila_core.service import CoreTurnService
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.main import create_app

from dataclasses import replace

# ──────────────────────────────────────────────────────────────────────────────
# Test constants & synthetic transport
# ──────────────────────────────────────────────────────────────────────────────

KEY = bytes(range(32))
OWNER_A = "owner-a"
OWNER_B = "owner-b"
BASE = "http://127.0.0.1:1234/v1"
MODEL = "fixture"

# Synthetic image asset (sha256 + dummy bytes)
SYNTH_IMAGE_ID = "sha256:" + "a" * 64
SYNTH_IMAGE_BYTES = b"synthetic-image-asset-bytes-" + os.urandom(32)
SYNTH_IMAGE_SHA256 = hashlib.sha256(SYNTH_IMAGE_BYTES).hexdigest()

# Synthetic facts
FACT_A = "Owner A preference: dark theme is default."
FACT_B = "Owner B project codename is NEBULA."
SOURCE_A = "Запомни: " + FACT_A
SOURCE_B = "Запомни: " + FACT_B

# Memory extraction & chat handlers
def _extraction_handler_factory(expected_quote: str):
    def handler(request):
        assert str(request.url).startswith(BASE)
        body = json.loads(request.content)
        user_text = body["messages"][-1]["content"]
        quote = expected_quote if expected_quote in user_text else None
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"quote": quote})}}]})
    return handler


class ChatHandler:
    def __init__(self, allowed_facts: dict[str, str]):
        self.allowed_facts = allowed_facts
        self.last_request_json = None
        self.last_reply = None

    def handler(self, request):
        assert str(request.url).startswith(BASE)
        body = json.loads(request.content)

        if not body.get("stream"):
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

        self.last_request_json = body
        user_text = body["messages"][-1]["content"]

        reply = "Не знаю."
        for fact, owner in self.allowed_facts.items():
            if fact in body["messages"][-1].get("content", ""):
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


# ──────────────────────────────────────────────────────────────────────────────
# Fixtures & helpers
# ──────────────────────────────────────────────────────────────────────────────

def _make_test_app(db: SqliteLilaStore, extraction_handler, chat_handler=None):
    """Build a TestClient with full production stack."""
    config = OpenAICompatibleConfig(provider_id="fixture", base_url=BASE, model_id=MODEL)

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(extraction_handler), trust_env=False)
    extractor = LocalModelMemoryExtractor(upstream, config)

    adapter = OpenAICompatibleModelAdapter(upstream, config)
    assembler = ContextAssembler(db, db)
    service = CoreTurnService(assembler, adapter, db)

    settings = replace(make_settings(), lila_database_path=":memory:", lila_storage_encryption_key=KEY)

    if chat_handler is not None:
        chat_upstream = httpx.AsyncClient(transport=httpx.MockTransport(chat_handler), trust_env=False)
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


async def _send_stream_turn(client: TestClient, conversation_id: str, text: str, owner: str = "owner-a"):
    """Send a streaming turn via TestClient."""
    key = str(uuid4())
    with client:
        response = client.post(
            "/v1/lila/turns/stream",
            headers={"Authorization": f"Bearer {owner}-token", "Idempotency-Key": key},
            json={"conversation_id": conversation_id, "message": text},
        )
    assert response.status_code == 200, f"Stream turn failed: {response.text}"
    return key


async def _delete_memory(client: TestClient, memory_id: str, owner: str = "owner-a"):
    with client:
        response = client.delete(
            f"/v1/lila/memories/{memory_id}",
            headers={"Authorization": f"Bearer {owner}-token"},
        )
    assert response.status_code == 200, f"Delete failed: {response.text}"
    return response.json()


# ──────────────────────────────────────────────────────────────────────────────
# Main test
# ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_backup_restore_functional_roundtrip(tmp_path):
    """
    Functional backup/restore round-trip:
    1. Start app with synthetic data (2 owners, history, memory, image asset)
    2. Create backup via backup_to()
    3. Restore to new path via stage_restore()
    4. Reopen full app on restored copy
    5. Verify data integrity & owner isolation
    """
    db_path = tmp_path / "primary.sqlite3"
    backup_path = tmp_path / "backup.sqlite3"
    restore_path = tmp_path / "restored.sqlite3"

    # ── 1. Start app & populate synthetic data ──────────────────────────────
    db = SqliteLilaStore(tmp_path / "primary.sqlite3", KEY, model_extraction_enabled=True)
    await db.initialize()

    # Create synthetic image asset table
    with db._connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS lila_project_images (
                owner_key TEXT NOT NULL,
                image_id TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                byte_count INTEGER NOT NULL,
                created_at_ms INTEGER NOT NULL,
                PRIMARY KEY (owner_key, image_id)
            )
        """)

    extraction_handler = _extraction_handler_factory("Owner A preference: dark theme is default.")
    chat_facts = {
        "Owner A preference: dark theme is default.": "user-a",
        "Owner B project codename is NEBULA.": "user-b",
    }
    chat_handler = ChatHandler(chat_facts)

    client, extractor, upstream = _make_test_app(db, extraction_handler, chat_handler.handler)

    # Owner A: explicit command → memory
    await _send_stream_turn(client, "chat-a", "Запомни: Owner A preference: dark theme is default.", "user-a")
    await db.search_relevant_memories(principal_id="user-a", query="Owner A", limit=8)
    await db.process_model_memory_job(extractor, now_ms=int(time.time() * 1000) + 1000)

    mems_a = await db.search_relevant_memories(principal_id="user-a", query="Owner A", limit=5)
    assert len(mems_a) == 1 and "Owner A preference" in mems_a[0].content
    memory_id_a = mems_a[0].memory_id

    # Owner A: history turns
    await _send_stream_turn(client, "chat-a-history", "Owner A says hello.", "user-a")
    await _send_stream_turn(client, "chat-a-history", "Owner A asks about preferences.", "user-a")

    # Owner B: explicit command → memory
    await _send_stream_turn(client, "chat-b", "Запомни: Owner B project codename is NEBULA.", "user-b")
    await db.search_relevant_memories(principal_id="user-b", query="Owner B", limit=8)
    await db.process_model_memory_job(extractor, now_ms=int(time.time() * 1000) + 2000)

    mems_b = await db.search_relevant_memories(principal_id="user-b", query="Owner B", limit=5)
    assert len(mems_b) == 1 and "Owner B project" in mems_b[0].content
    memory_id_b = mems_b[0].memory_id

    # Owner B: history turns
    await _send_stream_turn(client, "chat-b-history", "Owner B says hello.", "user-b")

    # Synthetic image asset (project image)
    SYNTH_IMAGE_ID = "sha256:" + "a" * 64
    SYNTH_IMAGE_BYTES = b"synthetic-image-asset-bytes-" + os.urandom(32)
    SYNTH_IMAGE_SHA256 = hashlib.sha256(SYNTH_IMAGE_BYTES).hexdigest()

    project_image_record = {
        "owner_key": db._owner_key("user-a"),
        "image_id": "sha256:" + "a" * 64,
        "sha256": hashlib.sha256(b"synthetic-image-asset-bytes-" + os.urandom(32)).hexdigest(),
        "bytes": 64,
        "created_at_ms": int(time.time() * 1000),
    }
    with db._connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS lila_project_images (
                owner_key TEXT NOT NULL,
                image_id TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                byte_count INTEGER NOT NULL,
                created_at_ms INTEGER NOT NULL,
                PRIMARY KEY (owner_key, image_id)
            )
        """)
        conn.execute(
            "INSERT INTO lila_project_images (owner_key, image_id, sha256, byte_count, created_at_ms) VALUES (?, ?, ?, ?, ?)",
            (project_image_record["owner_key"], project_image_record["image_id"],
             project_image_record["sha256"], project_image_record["bytes"],
             project_image_record["created_at_ms"])
        )

    # Verify image stored
    with db._connect() as conn:
        row = conn.execute(
            "SELECT sha256 FROM lila_project_images WHERE owner_key=? AND image_id=?",
            (project_image_record["owner_key"], "sha256:" + "a" * 64)
        ).fetchone()
        assert row is not None

    # ── 2. Create backup ────────────────────────────────────────────────────
    backup_path = tmp_path / "backup.sqlite3"
    restore_path = tmp_path / "restored.sqlite3"

    await db.backup_to(backup_path)
    assert backup_path.exists()

    # Verify backup integrity
    backup_version = SqliteLilaStore(backup_path, KEY).verify_backup()
    assert backup_version == SqliteLilaStore._SCHEMA_VERSION

    # ── 3. Restore to new path ──────────────────────────────────────────────
    restored_version = SqliteLilaStore(backup_path, KEY).stage_restore(tmp_path / "restored.sqlite3")
    assert restored_version == SqliteLilaStore._SCHEMA_VERSION
    assert (tmp_path / "restored.sqlite3").exists()

    # ── 4. Reopen full app on restored copy ─────────────────────────────────
    restored_db = SqliteLilaStore(tmp_path / "restored.sqlite3", KEY, model_extraction_enabled=True)
    await restored_db.initialize()

    # Fresh extraction & chat handlers for restored app
    extraction_handler2 = _extraction_handler_factory("Owner A preference: dark theme is default.")
    chat_handler2 = ChatHandler({
        "Owner A preference: dark theme is default.": "user-a",
        "Owner B project codename is NEBULA.": "user-b",
    })
    client2, extractor2, upstream2 = _make_test_app(restored_db, extraction_handler2, chat_handler2.handler)

    # ── 5. Verify data integrity & owner isolation ──────────────────────────

    # 5a. Memories present and owner-scoped
    mems_a_restored = await restored_db.search_relevant_memories(principal_id="user-a", query="Owner A", limit=5)
    assert len(mems_a_restored) == 1 and "Owner A preference" in mems_a_restored[0].content
    assert mems_a_restored[0].memory_id == memory_id_a

    mems_b_restored = await restored_db.search_relevant_memories(principal_id="user-b", query="Owner B", limit=5)
    assert len(mems_b_restored) == 1 and "Owner B project" in mems_b_restored[0].content
    assert mems_b_restored[0].memory_id == memory_id_b

    # Cross-owner isolation: Owner A cannot see B's memory
    cross_a = await restored_db.search_relevant_memories(principal_id="user-a", query="NEBULA", limit=5)
    assert len(cross_a) == 0

    cross_b = await restored_db.search_relevant_memories(principal_id="user-b", query="dark theme", limit=5)
    assert len(cross_b) == 0

    # 5b. History preserved per conversation & owner
    history_a = await restored_db.load_recent_messages(principal_id="user-a", conversation_id="chat-a", limit=10)
    assert any("Owner A" in msg.content for msg in history_a)

    history_b = await restored_db.load_recent_messages(principal_id="user-b", conversation_id="chat-b", limit=10)
    assert any("Owner B" in msg.content for msg in history_b)

    # 5c. Image asset preserved & owner-scoped
    with restored_db._connect() as conn:
        row = conn.execute(
            "SELECT sha256 FROM lila_project_images WHERE owner_key=? AND image_id=?",
            (restored_db._owner_key("user-a"), "sha256:" + "a" * 64)
        ).fetchone()
        assert row is not None

    # Owner B has no access to Owner A's image
    with restored_db._connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM lila_project_images WHERE owner_key=? AND image_id=?",
            (restored_db._owner_key("user-b"), "sha256:" + "a" * 64)
        ).fetchone()
        assert row is None

    # Cleanup
    await upstream.aclose()
    await upstream2.aclose()

    print("BACKUP-RESTORE: PASS — integrity & owner isolation verified")


# ──────────────────────────────────────────────────────────────────────────────
# Negative control: tampered backup should fail verification
# ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_backup_tampering_detected(tmp_path):
    """Tampered backup should be rejected by verify_backup."""
    db = SqliteLilaStore(tmp_path / "orig.sqlite3", KEY, model_extraction_enabled=True)
    await db.initialize()
    await db.backup_to(tmp_path / "backup.sqlite3")

    # Tamper: flip a byte in the backup
    backup = tmp_path / "backup.sqlite3"
    data = backup.read_bytes()
    data = bytearray(data)
    data[100] ^= 0xFF  # flip a byte
    backup.write_bytes(data)

    # Verification should fail
    with pytest.raises(Exception):
        SqliteLilaStore(backup, KEY).verify_backup()


# ──────────────────────────────────────────────────────────────────────────────
# Entry point
# ──────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])