import asyncio
import hashlib
import hmac
import json
import os
import sqlite3
import stat
import time
from pathlib import Path

import pytest

from galaxy_backend.lila_core import sqlite_store as sqlite_store_module
from galaxy_backend.lila_core.contracts import CoreTurnResponse
from galaxy_backend.lila_core.memory import (
    IdempotencyKeyConflict,
    IdempotentTurnInProgress,
    MemoryCorrectionConflict,
    MemoryLink,
    MemorySnippet,
)
from galaxy_backend.lila_core.sqlite_store import (
    IDEMPOTENT_TURN_UNKNOWN_AFTER_MS,
    LilaStoreIntegrityError,
    LilaStorePublicationUncertainError,
    SqliteLilaStore,
)

KEY = bytes.fromhex("3031323334353637383961626364656630313233343536373839616263646566")


def run(coro):
    return asyncio.run(coro)


def rewrite_cached_response_fields(
    store,
    path,
    *,
    principal_id,
    conversation_id,
    idempotency_key,
    user_message,
    remove_fields,
):
    owner_key, _, request_key, _ = store._idempotency_material(
        principal_id, conversation_id, idempotency_key, user_message
    )
    aad = store._aad("turn_response", owner_key, request_key)
    database = sqlite3.connect(path)
    try:
        row = database.execute(
            "SELECT response_nonce, response_ciphertext FROM lila_turn_requests "
            "WHERE owner_key=? AND request_key=?",
            (owner_key, request_key),
        ).fetchone()
        assert row is not None
        plaintext = store._decrypt(row[0], row[1], aad)
        payload = json.loads(plaintext.decode("utf-8"))
        for field in remove_fields:
            payload.pop(field, None)
        encoded = json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        nonce, ciphertext = store._encrypt(encoded, aad)
        database.execute(
            "UPDATE lila_turn_requests SET response_nonce=?, response_ciphertext=? "
            "WHERE owner_key=? AND request_key=?",
            (nonce, ciphertext, owner_key, request_key),
        )
        database.commit()
    finally:
        database.close()


def test_history_and_memory_survive_recreation_and_are_owner_scoped(tmp_path):
    path = tmp_path / "lila.sqlite3"
    first = SqliteLilaStore(path, KEY)
    run(first.append_turn(
        principal_id="owner-a",
        conversation_id="shared",
        user_message="Привет",
        assistant_message="Здравствуй",
    ))
    run(first.append_turn(
        principal_id="owner-b",
        conversation_id="shared",
        user_message="Секрет B",
        assistant_message="Ответ B",
    ))
    run(first.save_memory(
        principal_id="owner-a",
        memory=MemorySnippet(memory_id="m1", content="Пользователь любит космос"),
    ))

    second = SqliteLilaStore(path, KEY)
    owner_a = run(second.load_recent_messages(
        principal_id="owner-a", conversation_id="shared", limit=10
    ))
    owner_b = run(second.load_recent_messages(
        principal_id="owner-b", conversation_id="shared", limit=10
    ))
    assert [message.content for message in owner_a] == ["Привет", "Здравствуй"]
    assert [message.content for message in owner_b] == ["Секрет B", "Ответ B"]
    assert run(second.search_relevant_memories(
        principal_id="owner-a", query="космос", limit=8
    ))[0].content == "Пользователь любит космос"
    assert run(second.search_relevant_memories(
        principal_id="owner-b", query="космос", limit=8
    )) == ()


def test_database_does_not_contain_plaintext_owner_ids_or_content(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.append_turn(
        principal_id="private-owner-123",
        conversation_id="private-conversation-456",
        user_message="private user phrase",
        assistant_message="private assistant phrase",
    ))
    run(store.save_memory(
        principal_id="private-owner-123",
        memory=MemorySnippet(memory_id="private-memory-id", content="private memory phrase classified nebula token"),
    ))
    database_bytes = b"".join(
        candidate.read_bytes()
        for candidate in (
            path,
            path.with_name(path.name + "-wal"),
            path.with_name(path.name + "-shm"),
        )
        if candidate.exists()
    )
    for value in (
        b"private-owner-123",
        b"private-conversation-456",
        b"private-memory-id",
        b"private user phrase",
        b"private assistant phrase",
        b"private memory phrase",
        b"classified",
        b"nebula",
        b"token",
    ):
        assert value not in database_bytes


def test_wrong_key_fails_closed(tmp_path):
    path = tmp_path / "lila.sqlite3"
    run(SqliteLilaStore(path, KEY).append_turn(
        principal_id="owner", conversation_id="chat",
        user_message="hello", assistant_message="world",
    ))
    wrong_key = bytes.fromhex("6665646362613938373635343332313066656463626139383736353433323130")
    with pytest.raises(LilaStoreIntegrityError):
        run(SqliteLilaStore(path, wrong_key).initialize())


def test_ciphertext_tampering_fails_closed(tmp_path):
    path = tmp_path / "lila.sqlite3"
    run(SqliteLilaStore(path, KEY).append_turn(
        principal_id="owner", conversation_id="chat",
        user_message="hello", assistant_message="world",
    ))
    database = sqlite3.connect(path)
    row = database.execute("SELECT ciphertext FROM lila_messages LIMIT 1").fetchone()
    damaged = bytearray(row[0])
    damaged[-1] ^= 0x01
    database.execute("UPDATE lila_messages SET ciphertext=?", (bytes(damaged),))
    database.commit()
    database.close()

    with pytest.raises(LilaStoreIntegrityError):
        run(SqliteLilaStore(path, KEY).load_recent_messages(
            principal_id="owner", conversation_id="chat", limit=10
        ))


def test_append_turn_rolls_back_both_messages_on_partial_failure(tmp_path, monkeypatch):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    original_encrypt = store._encrypt
    calls = 0

    def fail_second_encrypt(plaintext, aad):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected encryption failure")
        return original_encrypt(plaintext, aad)

    monkeypatch.setattr(store, "_encrypt", fail_second_encrypt)
    with pytest.raises(RuntimeError, match="injected encryption failure"):
        run(store.append_turn(
            principal_id="owner", conversation_id="chat",
            user_message="hello", assistant_message="world",
        ))
    monkeypatch.setattr(store, "_encrypt", original_encrypt)
    assert run(store.load_recent_messages(
        principal_id="owner", conversation_id="chat", limit=10
    )) == ()


def test_memory_upsert_and_delete_are_owner_scoped(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    run(store.save_memory(
        principal_id="owner-a",
        memory=MemorySnippet(memory_id="same-id", content="first fact"),
    ))
    run(store.save_memory(
        principal_id="owner-b",
        memory=MemorySnippet(memory_id="same-id", content="second fact"),
    ))
    run(store.save_memory(
        principal_id="owner-a",
        memory=MemorySnippet(memory_id="same-id", content="updated fact"),
    ))

    assert run(store.search_relevant_memories(
        principal_id="owner-a", query="updated", limit=5
    ))[0].content == "updated fact"
    assert run(store.search_relevant_memories(
        principal_id="owner-a", query="first", limit=5
    )) == ()
    assert run(store.search_relevant_memories(
        principal_id="owner-b", query="second", limit=5
    ))[0].content == "second fact"
    assert run(store.delete_memory(principal_id="owner-a", memory_id="same-id")) is True
    assert run(store.delete_memory(principal_id="owner-a", memory_id="same-id")) is False
    assert run(store.search_relevant_memories(
        principal_id="owner-b", query="second", limit=5
    ))[0].content == "second fact"


def test_memory_correction_preserves_previous_record_and_owner_scope(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    run(store.save_memory(
        principal_id="owner-a",
        memory=MemorySnippet(
            memory_id="shared-memory",
            content="nebula telescope calibration notes",
            status="confirmed",
            confidence=0.9,
        ),
    ))
    run(store.save_memory(
        principal_id="owner-b",
        memory=MemorySnippet(
            memory_id="shared-memory",
            content="owner b independent preference",
            status="confirmed",
            confidence=0.8,
        ),
    ))

    replacement = MemorySnippet(
        memory_id="owner-a-correction",
        content="local ComfyUI workflow settings",
        status="confirmed",
        confidence=0.99,
        links=(
            MemoryLink(
                target_memory_id="shared-memory",
                relation="supersedes",
            ),
        ),
    )
    assert run(store.correct_memory(
        principal_id="owner-a",
        previous_memory_id="shared-memory",
        replacement=replacement,
    )) is True

    previous = run(store.search_relevant_memories(
        principal_id="owner-a",
        query="nebula telescope calibration notes",
        limit=5,
    ))
    corrected = run(store.search_relevant_memories(
        principal_id="owner-a",
        query="local ComfyUI workflow settings",
        limit=5,
    ))
    other_owner = run(store.search_relevant_memories(
        principal_id="owner-b",
        query="owner b independent preference",
        limit=5,
    ))

    assert len(previous) == 1
    assert previous[0].memory_id == "shared-memory"
    assert previous[0].content == "nebula telescope calibration notes"
    assert previous[0].status == "superseded"
    assert corrected == (replacement,)
    assert corrected[0].links == (
        MemoryLink(target_memory_id="shared-memory", relation="supersedes"),
    )
    assert len(other_owner) == 1
    assert other_owner[0].content == "owner b independent preference"
    assert other_owner[0].status == "confirmed"

    with pytest.raises(MemoryCorrectionConflict):
        run(store.correct_memory(
            principal_id="owner-a",
            previous_memory_id="shared-memory",
            replacement=MemorySnippet(
                memory_id="second-correction",
                content="must not branch from an already superseded record",
                links=(
                    MemoryLink(
                        target_memory_id="shared-memory",
                        relation="supersedes",
                    ),
                ),
            ),
        ))

    reopened = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    restored_previous = run(reopened.search_relevant_memories(
        principal_id="owner-a",
        query="nebula telescope calibration notes",
        limit=5,
    ))
    restored_corrected = run(reopened.search_relevant_memories(
        principal_id="owner-a",
        query="local ComfyUI workflow settings",
        limit=5,
    ))
    assert restored_previous[0].status == "superseded"
    assert restored_corrected[0].links == replacement.links


def test_memory_correction_rolls_back_both_records_on_partial_encryption_failure(
    tmp_path,
    monkeypatch,
):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    run(store.save_memory(
        principal_id="owner",
        memory=MemorySnippet(
            memory_id="original",
            content="original nebula telescope calibration",
            status="confirmed",
        ),
    ))
    original_encrypt = store._encrypt
    calls = 0

    def fail_when_superseding_previous(plaintext, aad):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected correction encryption failure")
        return original_encrypt(plaintext, aad)

    monkeypatch.setattr(store, "_encrypt", fail_when_superseding_previous)
    with pytest.raises(RuntimeError, match="injected correction encryption failure"):
        run(store.correct_memory(
            principal_id="owner",
            previous_memory_id="original",
            replacement=MemorySnippet(
                memory_id="replacement",
                content="corrected local workflow deployment",
                links=(
                    MemoryLink(
                        target_memory_id="original",
                        relation="supersedes",
                    ),
                ),
            ),
        ))
    monkeypatch.setattr(store, "_encrypt", original_encrypt)

    previous = run(store.search_relevant_memories(
        principal_id="owner",
        query="original nebula telescope calibration",
        limit=5,
    ))
    replacement = run(store.search_relevant_memories(
        principal_id="owner",
        query="corrected local workflow deployment",
        limit=5,
    ))
    assert len(previous) == 1
    assert previous[0].status == "confirmed"
    assert replacement == ()


def test_concurrent_turn_appends_keep_each_pair_atomic(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)

    async def append_many():
        await asyncio.gather(*[
            store.append_turn(
                principal_id="owner",
                conversation_id="chat",
                user_message=f"user-{index}",
                assistant_message=f"assistant-{index}",
            )
            for index in range(12)
        ])

    run(append_many())
    messages = run(store.load_recent_messages(
        principal_id="owner", conversation_id="chat", limit=100
    ))
    assert len(messages) == 24
    for offset in range(0, len(messages), 2):
        assert messages[offset].role == "user"
        assert messages[offset + 1].role == "assistant"
        user_id = messages[offset].content.removeprefix("user-")
        assistant_id = messages[offset + 1].content.removeprefix("assistant-")
        assert user_id == assistant_id


def test_history_rejects_middle_message_deletion_even_when_remaining_ciphertext_is_valid(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.append_turn(
        principal_id="owner",
        conversation_id="chat",
        user_message="first user message",
        assistant_message="first assistant message",
    ))
    run(store.append_turn(
        principal_id="owner",
        conversation_id="chat",
        user_message="second user message",
        assistant_message="second assistant message",
    ))

    owner_key = store._owner_key("owner")
    conversation_key = store._resource_key("conversation", "chat", 128)
    database = sqlite3.connect(path)
    database.execute(
        "DELETE FROM lila_messages WHERE owner_key=? AND conversation_key=? AND sequence=2",
        (owner_key, conversation_key),
    )
    database.commit()
    database.close()

    with pytest.raises(LilaStoreIntegrityError, match="history"):
        run(store.load_recent_messages(
            principal_id="owner", conversation_id="chat", limit=20
        ))


def test_backup_rejects_authenticated_conversation_tail_truncation(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.append_turn(
        principal_id="owner",
        conversation_id="chat",
        user_message="durable user message",
        assistant_message="durable assistant message",
    ))
    owner_key = store._owner_key("owner")
    conversation_key = store._resource_key("conversation", "chat", 128)
    database = sqlite3.connect(path)
    database.execute("PRAGMA foreign_keys=ON")
    database.execute(
        "DELETE FROM lila_messages WHERE owner_key=? AND conversation_key=? AND sequence=2",
        (owner_key, conversation_key),
    )
    database.commit()
    database.close()

    backup = tmp_path / "backup.sqlite3"
    with pytest.raises(LilaStoreIntegrityError, match="seal|history"):
        run(store.create_backup(backup))
    assert not backup.exists()
    assert not Path(f"{backup}.manifest.json").exists()


def test_history_rejects_missing_conversation_seal(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.append_turn(
        principal_id="owner",
        conversation_id="chat",
        user_message="user",
        assistant_message="assistant",
    ))
    owner_key = store._owner_key("owner")
    conversation_key = store._resource_key("conversation", "chat", 128)
    database = sqlite3.connect(path)
    database.execute(
        "DELETE FROM lila_conversation_seals WHERE owner_key=? AND conversation_key=?",
        (owner_key, conversation_key),
    )
    database.commit()
    database.close()

    with pytest.raises(LilaStoreIntegrityError, match="seal"):
        run(store.load_conversation_page(
            principal_id="owner", conversation_id="chat", limit=20
        ))


def test_schema_v11_migration_backfills_authenticated_conversation_chains(tmp_path):
    path = tmp_path / "lila.sqlite3"
    original = SqliteLilaStore(path, KEY)
    run(original.append_turn(
        principal_id="owner",
        conversation_id="legacy-chat",
        user_message="legacy user history",
        assistant_message="legacy assistant history",
        provider_id="local",
        model_id="llama.cpp",
        identity_revision="a" * 64,
    ))

    database = sqlite3.connect(path)
    database.execute("ALTER TABLE lila_messages DROP COLUMN integrity_mac")
    database.execute("DROP TABLE lila_conversation_seals")
    database.execute("PRAGMA user_version=11")
    database.commit()
    database.close()

    migrated = SqliteLilaStore(path, KEY)
    messages = run(migrated.load_conversation_page(
        principal_id="owner", conversation_id="legacy-chat", limit=20
    ))
    assert [message.content for message in messages[0]] == [
        "legacy user history",
        "legacy assistant history",
    ]

    database = sqlite3.connect(path)
    try:
        assert database.execute("PRAGMA user_version").fetchone()[0] == 12
        assert database.execute(
            "SELECT COUNT(*) FROM lila_messages WHERE integrity_mac IS NOT NULL"
        ).fetchone()[0] == 2
        assert database.execute(
            "SELECT COUNT(*) FROM lila_conversation_seals"
        ).fetchone()[0] == 1
    finally:
        database.close()


def test_database_uses_wal_and_private_file_mode(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.initialize())
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    database = sqlite3.connect(path)
    assert database.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert database.execute("PRAGMA synchronous").fetchone()[0] == 2
    database.close()


def test_rejects_relative_path_and_wrong_key_length(tmp_path):
    with pytest.raises(ValueError):
        SqliteLilaStore("relative.sqlite3", KEY)
    with pytest.raises(ValueError):
        SqliteLilaStore(tmp_path / "lila.sqlite3", b"short")


def test_schema_v1_migration_backfills_existing_encrypted_memories(tmp_path, monkeypatch):
    path = tmp_path / "lila.sqlite3"
    original = SqliteLilaStore(path, KEY)
    run(original.append_turn(
        principal_id="owner-a",
        conversation_id="legacy-chat",
        user_message="history survives schema migration",
        assistant_message="confirmed",
    ))
    for index in range(3):
        run(original.save_memory(
            principal_id="owner-a",
            memory=MemorySnippet(
                memory_id=f"legacy-memory-{index}",
                content=f"legacy nebula fact {index} remains searchable after migration",
            ),
        ))

    database = sqlite3.connect(path)
    database.execute("DROP TABLE lila_memory_terms")
    database.execute("PRAGMA user_version=1")
    database.commit()
    database.close()

    monkeypatch.setattr(SqliteLilaStore, "_MEMORY_BACKFILL_BATCH", 2)
    migrated = SqliteLilaStore(path, KEY)
    results = run(migrated.search_relevant_memories(
        principal_id="owner-a", query="legacy nebula", limit=8
    ))
    assert {item.memory_id for item in results} == {
        "legacy-memory-0", "legacy-memory-1", "legacy-memory-2"
    }
    history = run(migrated.load_recent_messages(
        principal_id="owner-a", conversation_id="legacy-chat", limit=10
    ))
    assert [item.content for item in history] == [
        "history survives schema migration", "confirmed"
    ]
    database = sqlite3.connect(path)
    assert database.execute("PRAGMA user_version").fetchone()[0] == 12
    assert database.execute(
        "SELECT COUNT(DISTINCT memory_key) FROM lila_memory_terms"
    ).fetchone()[0] == 3
    database.close()


def test_memory_search_finds_old_relevant_item_and_caps_decryption(tmp_path, monkeypatch):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    run(store.save_memory(
        principal_id="owner",
        memory=MemorySnippet(memory_id="old-memory", content="ancient nebula fact"),
    ))
    for index in range(12):
        run(store.save_memory(
            principal_id="owner",
            memory=MemorySnippet(
                memory_id=f"recent-{index}",
                content=f"shared common topic distractor {index}",
            ),
        ))

    decrypt_calls = 0
    original_decrypt = store._decrypt

    def count_decrypts(nonce, ciphertext, aad):
        nonlocal decrypt_calls
        decrypt_calls += 1
        return original_decrypt(nonce, ciphertext, aad)

    monkeypatch.setattr(store, "_decrypt", count_decrypts)
    old_result = run(store.search_relevant_memories(
        principal_id="owner", query="ancient nebula", limit=8
    ))
    assert [item.memory_id for item in old_result] == ["old-memory"]
    assert decrypt_calls == 1

    decrypt_calls = 0
    monkeypatch.setattr(SqliteLilaStore, "_MAX_MEMORY_CANDIDATES", 3)
    common_results = run(store.search_relevant_memories(
        principal_id="owner", query="shared", limit=8
    ))
    assert len(common_results) <= 3
    assert decrypt_calls <= 3


def test_memory_ciphertext_tampering_fails_closed(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.save_memory(
        principal_id="owner",
        memory=MemorySnippet(memory_id="m1", content="sensitive nebula fact"),
    ))

    database = sqlite3.connect(path)
    row = database.execute(
        "SELECT ciphertext FROM lila_memories LIMIT 1"
    ).fetchone()
    damaged = bytearray(row[0])
    damaged[-1] ^= 0x01
    database.execute("UPDATE lila_memories SET ciphertext=?", (bytes(damaged),))
    database.commit()
    database.close()

    with pytest.raises(LilaStoreIntegrityError):
        run(store.search_relevant_memories(
            principal_id="owner", query="nebula", limit=8
        ))


def test_memory_term_index_is_owner_bound_and_delete_cascades(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    run(store.save_memory(
        principal_id="owner-a",
        memory=MemorySnippet(memory_id="same", content="shared private term"),
    ))
    run(store.save_memory(
        principal_id="owner-b",
        memory=MemorySnippet(memory_id="same", content="shared private term"),
    ))

    owner_a_key = store._owner_key("owner-a")
    owner_b_key = store._owner_key("owner-b")
    assert store._term_keys(owner_a_key, "shared") != store._term_keys(
        owner_b_key, "shared"
    )
    assert run(store.search_relevant_memories(
        principal_id="owner-b", query="shared", limit=5
    ))[0].memory_id == "same"

    assert run(store.delete_memory(
        principal_id="owner-a", memory_id="same"
    )) is True
    database = sqlite3.connect(store._path)
    remaining = database.execute(
        "SELECT COUNT(*) FROM lila_memory_terms WHERE owner_key=?",
        (owner_a_key,),
    ).fetchone()[0]
    database.close()
    assert remaining == 0
    assert run(store.search_relevant_memories(
        principal_id="owner-a", query="shared", limit=5
    )) == ()


def test_empty_memory_query_decrypts_only_requested_recent_window(tmp_path, monkeypatch):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    for index in range(7):
        run(store.save_memory(
            principal_id="owner",
            memory=MemorySnippet(
                memory_id=f"memory-{index}",
                content=f"memory fact number {index}",
            ),
        ))

    decrypt_calls = 0
    original_decrypt = store._decrypt

    def count_decrypts(nonce, ciphertext, aad):
        nonlocal decrypt_calls
        decrypt_calls += 1
        return original_decrypt(nonce, ciphertext, aad)

    monkeypatch.setattr(store, "_decrypt", count_decrypts)
    results = run(store.search_relevant_memories(
        principal_id="owner", query="!!!", limit=2
    ))
    assert len(results) == 2
    assert decrypt_calls == 2



def test_stale_pending_turn_status_is_unknown_without_unlocking_reservation(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    values = {
        "principal_id": "owner-a",
        "conversation_id": "chat",
        "idempotency_key": "00000000-0000-4000-8000-000000000126",
        "user_message": "possibly generated turn",
    }

    assert run(store.reserve_idempotent_turn(**values)) is None
    assert run(store.get_idempotent_turn_result(
        principal_id=values["principal_id"],
        conversation_id=values["conversation_id"],
        idempotency_key=values["idempotency_key"],
    )) == ("pending", None)

    database = sqlite3.connect(path)
    database.execute(
        "UPDATE lila_turn_requests SET updated_at_ms=?",
        (int(time.time() * 1000) - IDEMPOTENT_TURN_UNKNOWN_AFTER_MS - 1,),
    )
    database.commit()
    database.close()

    assert run(store.get_idempotent_turn_result(
        principal_id=values["principal_id"],
        conversation_id=values["conversation_id"],
        idempotency_key=values["idempotency_key"],
    )) == ("outcome_unknown", None)

    # Reporting ambiguity must never release the at-most-once reservation.
    with pytest.raises(IdempotentTurnInProgress):
        run(store.reserve_idempotent_turn(**values))


def test_idempotent_turn_replays_encrypted_response_and_rejects_key_reuse(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    key = "00000000-0000-4000-8000-000000000123"

    assert run(store.reserve_idempotent_turn(
        principal_id="owner-a",
        conversation_id="chat",
        idempotency_key=key,
        user_message="private idempotent user message",
    )) is None
    with pytest.raises(IdempotentTurnInProgress):
        run(store.reserve_idempotent_turn(
            principal_id="owner-a",
            conversation_id="chat",
            idempotency_key=key,
            user_message="private idempotent user message",
        ))

    response = CoreTurnResponse(
        conversation_id="chat",
        text="private idempotent assistant response",
        provider_id="cloud-primary",
        model_id="model-a",
        agent_id="lila.primary",
        identity_revision="a" * 64,
        identity_provenance="canonical",
    )
    run(store.complete_idempotent_turn(
        principal_id="owner-a",
        conversation_id="chat",
        idempotency_key=key,
        user_message="private idempotent user message",
        assistant_message=response.text,
        response=response,
    ))
    rewrite_cached_response_fields(
        store,
        path,
        principal_id="owner-a",
        conversation_id="chat",
        idempotency_key=key,
        user_message="private idempotent user message",
        remove_fields=("identity_provenance",),
    )

    replay = run(store.reserve_idempotent_turn(
        principal_id="owner-a",
        conversation_id="chat",
        idempotency_key=key,
        user_message="private idempotent user message",
    ))
    assert replay == response
    status, status_response = run(store.get_idempotent_turn_result(
        principal_id="owner-a", conversation_id="chat", idempotency_key=key
    ))
    assert status == "completed"
    assert status_response == response

    with pytest.raises(IdempotencyKeyConflict):
        run(store.reserve_idempotent_turn(
            principal_id="owner-a",
            conversation_id="chat",
            idempotency_key=key,
            user_message="different message",
        ))

    # The same raw key is independent for another authenticated owner.
    assert run(store.reserve_idempotent_turn(
        principal_id="owner-b",
        conversation_id="chat",
        idempotency_key=key,
        user_message="private idempotent user message",
    )) is None

    database_bytes = b"".join(
        candidate.read_bytes()
        for candidate in (
            path,
            path.with_name(path.name + "-wal"),
            path.with_name(path.name + "-shm"),
        )
        if candidate.exists()
    )
    for value in (
        key.encode(),
        b"private idempotent user message",
        b"private idempotent assistant response",
    ):
        assert value not in database_bytes

    history = run(store.load_recent_messages(
        principal_id="owner-a", conversation_id="chat", limit=10
    ))
    assert [(item.role, item.content) for item in history] == [
        ("user", "private idempotent user message"),
        ("assistant", "private idempotent assistant response"),
    ]
    page, cursor = run(store.load_conversation_page(
        principal_id="owner-a", conversation_id="chat", limit=20
    ))
    assert cursor is None
    assert page[0].provider_id is None and page[0].model_id is None
    assert page[1].provider_id == "cloud-primary"
    assert page[1].model_id == "model-a"
    assert page[1].identity_revision == "a" * 64


def test_idempotent_fallback_disclosure_is_persisted_in_owner_scoped_history(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    values = {
        "principal_id": "owner-a",
        "conversation_id": "fallback-chat",
        "idempotency_key": "00000000-0000-4000-8000-000000000125",
        "user_message": "hello through fallback",
    }
    assert run(store.reserve_idempotent_turn(**values)) is None
    response = CoreTurnResponse(
        conversation_id="fallback-chat",
        text="Ответ резервной модели",
        provider_id="backup-provider",
        model_id="backup-model",
        fallback_used=True,
        fallback_from_provider_id="primary-provider",
        fallback_from_model_id="primary-model",
        fallback_reason="primary_connection_unavailable",
        agent_id="lila.primary",
        identity_revision="b" * 64,
    )
    run(store.complete_idempotent_turn(
        **values,
        assistant_message=response.text,
        response=response,
    ))

    reopened = SqliteLilaStore(path, KEY)
    page, cursor = run(reopened.load_conversation_page(
        principal_id="owner-a", conversation_id="fallback-chat", limit=20
    ))
    assert cursor is None
    assistant = page[-1]
    assert assistant.fallback_used is True
    assert assistant.provider_id == "backup-provider"
    assert assistant.model_id == "backup-model"
    assert assistant.fallback_from_provider_id == "primary-provider"
    assert assistant.fallback_from_model_id == "primary-model"
    assert assistant.fallback_reason == "primary_connection_unavailable"
    assert assistant.identity_revision == "b" * 64
    assert run(reopened.reserve_idempotent_turn(**values)) == response.model_copy(
        update={"identity_provenance": "canonical"}
    )
    other_owner, _ = run(reopened.load_conversation_page(
        principal_id="owner-b", conversation_id="fallback-chat", limit=20
    ))
    assert other_owner == ()


def test_invalid_identity_revision_rolls_back_the_entire_turn(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        run(store.append_turn(
            principal_id="owner",
            conversation_id="chat",
            user_message="hello",
            assistant_message="answer",
            provider_id="local-ollama",
            model_id="qwen-local",
            identity_revision="not-a-digest",
        ))
    assert run(store.load_recent_messages(
        principal_id="owner", conversation_id="chat", limit=10
    )) == ()


def test_provider_read_rejects_boolean_timeout_in_authenticated_stored_payload(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.initialize())
    provider = {
        "provider_id": "tampered-provider",
        "provider_type": "local",
        "base_url": "http://127.0.0.1:1234/v1",
        "model_id": "model-a",
        "api_key": None,
        "timeout_seconds": True,
        "capabilities": ["chat"],
        "enabled": True,
    }
    owner_key = store._owner_key("owner-a")
    provider_key = store._resource_key("provider", provider["provider_id"], 64)
    encoded = json.dumps(provider, separators=(",", ":")).encode("utf-8")
    nonce, ciphertext = store._encrypt(
        encoded, store._aad("provider", owner_key, provider_key)
    )
    database = sqlite3.connect(path)
    try:
        database.execute(
            "INSERT INTO lila_providers(owner_key, provider_key, nonce, ciphertext, created_at_ms, updated_at_ms) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (owner_key, provider_key, nonce, ciphertext, 1, 1),
        )
        database.commit()
    finally:
        database.close()

    with pytest.raises(LilaStoreIntegrityError, match="failed validation"):
        run(store.list_providers(principal_id="owner-a"))


def test_provider_model_identity_is_persisted_with_assistant_history_after_restart(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.append_turn(
        principal_id="owner",
        conversation_id="chat",
        user_message="Привет",
        assistant_message="Ответ",
        provider_id="local-ollama",
        model_id="qwen-local",
        identity_revision="c" * 64,
    ))

    reopened = SqliteLilaStore(path, KEY)
    page, cursor = run(reopened.load_conversation_page(
        principal_id="owner", conversation_id="chat", limit=20
    ))

    assert cursor is None
    assert [(item.role, item.provider_id, item.model_id) for item in page] == [
        ("user", None, None),
        ("assistant", "local-ollama", "qwen-local"),
    ]
    assert page[0].identity_revision is None
    assert page[1].identity_revision == "c" * 64


def test_schema_v7_migration_adds_identity_revision_without_losing_provider_metadata(tmp_path):
    path = tmp_path / "lila.sqlite3"
    original = SqliteLilaStore(path, KEY)
    run(original.append_turn(
        principal_id="owner",
        conversation_id="legacy-chat",
        user_message="legacy user",
        assistant_message="legacy assistant",
        provider_id="legacy-provider",
        model_id="legacy-model",
        identity_revision="d" * 64,
    ))

    database = sqlite3.connect(path)
    database.execute("ALTER TABLE lila_turn_metadata DROP COLUMN identity_revision")
    database.execute("ALTER TABLE lila_messages DROP COLUMN turn_metadata_mac")
    database.execute("PRAGMA user_version=7")
    database.commit()
    database.close()

    migrated = SqliteLilaStore(path, KEY)
    run(migrated.initialize())
    page, cursor = run(migrated.load_conversation_page(
        principal_id="owner", conversation_id="legacy-chat", limit=20
    ))
    assert cursor is None
    assert page[1].provider_id == "legacy-provider"
    assert page[1].model_id == "legacy-model"
    assert page[1].identity_revision is None

    database = sqlite3.connect(path)
    assert database.execute("PRAGMA user_version").fetchone()[0] == 12
    columns = {row[1] for row in database.execute("PRAGMA table_info(lila_turn_metadata)")}
    assert "identity_revision" in columns
    database.close()


def test_releasing_pre_provider_reservation_allows_safe_retry(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    values = {
        "principal_id": "owner",
        "conversation_id": "chat",
        "idempotency_key": "00000000-0000-4000-8000-000000000124",
        "user_message": "hello",
    }
    assert run(store.reserve_idempotent_turn(**values)) is None
    run(store.release_idempotent_turn(**values))
    assert run(store.reserve_idempotent_turn(**values)) is None


def test_schema_v3_migration_adds_turn_metadata_without_data_loss(tmp_path):
    path = tmp_path / "lila.sqlite3"
    original = SqliteLilaStore(path, KEY)
    run(original.append_turn(
        principal_id="owner",
        conversation_id="legacy-chat",
        user_message="legacy history",
        assistant_message="legacy answer",
    ))

    database = sqlite3.connect(path)
    database.execute("DROP TABLE lila_turn_metadata")
    database.execute("PRAGMA user_version=3")
    database.commit()
    database.close()

    migrated = SqliteLilaStore(path, KEY)
    run(migrated.initialize())
    page, cursor = run(migrated.load_conversation_page(
        principal_id="owner", conversation_id="legacy-chat", limit=20
    ))
    assert cursor is None
    assert [item.content for item in page] == ["legacy history", "legacy answer"]
    assert page[1].provider_id is None and page[1].model_id is None

    database = sqlite3.connect(path)
    assert database.execute("PRAGMA user_version").fetchone()[0] == 12
    assert database.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='lila_turn_metadata'"
    ).fetchone()[0] == 1
    database.close()


def test_schema_v2_migration_adds_idempotency_ledger_without_data_loss(tmp_path):
    path = tmp_path / "lila.sqlite3"
    original = SqliteLilaStore(path, KEY)
    run(original.append_turn(
        principal_id="owner",
        conversation_id="legacy-chat",
        user_message="legacy history survives schema v3",
        assistant_message="confirmed",
    ))
    run(original.save_memory(
        principal_id="owner",
        memory=MemorySnippet(memory_id="legacy-memory", content="legacy memory survives schema v3"),
    ))

    database = sqlite3.connect(path)
    database.execute("DROP TABLE lila_turn_requests")
    database.execute("PRAGMA user_version=2")
    database.commit()
    database.close()

    migrated = SqliteLilaStore(path, KEY)
    run(migrated.initialize())
    assert [item.content for item in run(migrated.load_recent_messages(
        principal_id="owner", conversation_id="legacy-chat", limit=10
    ))] == ["legacy history survives schema v3", "confirmed"]
    assert run(migrated.search_relevant_memories(
        principal_id="owner", query="legacy memory", limit=5
    ))[0].content == "legacy memory survives schema v3"
    assert run(migrated.reserve_idempotent_turn(
        principal_id="owner",
        conversation_id="legacy-chat",
        idempotency_key="00000000-0000-4000-8000-000000000125",
        user_message="new turn",
    )) is None
    database = sqlite3.connect(path)
    assert database.execute("PRAGMA user_version").fetchone()[0] == 12
    database.close()


def test_legacy_idempotent_turn_replay_is_explicitly_unattributed(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    key = "00000000-0000-4000-8000-000000000129"
    user_message = "legacy cached user message"
    response = CoreTurnResponse(
        conversation_id="legacy-chat",
        text="legacy cached assistant response",
        provider_id="cloud-primary",
        model_id="model-a",
    )

    assert run(store.reserve_idempotent_turn(
        principal_id="owner-a",
        conversation_id="legacy-chat",
        idempotency_key=key,
        user_message=user_message,
    )) is None
    run(store.complete_idempotent_turn(
        principal_id="owner-a",
        conversation_id="legacy-chat",
        idempotency_key=key,
        user_message=user_message,
        assistant_message=response.text,
        response=response,
    ))
    rewrite_cached_response_fields(
        store,
        path,
        principal_id="owner-a",
        conversation_id="legacy-chat",
        idempotency_key=key,
        user_message=user_message,
        remove_fields=("agent_id", "identity_revision", "identity_provenance"),
    )

    replay = run(store.reserve_idempotent_turn(
        principal_id="owner-a",
        conversation_id="legacy-chat",
        idempotency_key=key,
        user_message=user_message,
    ))
    assert replay is not None
    assert replay.identity_provenance == "legacy_unattributed"
    assert replay.agent_id is None
    assert replay.identity_revision is None

    status, status_response = run(store.get_idempotent_turn_result(
        principal_id="owner-a", conversation_id="legacy-chat", idempotency_key=key
    ))
    assert status == "completed"
    assert status_response == replay
    history, cursor = run(store.load_conversation_page(
        principal_id="owner-a", conversation_id="legacy-chat", limit=20
    ))
    assert cursor is None
    assert history[-1].identity_revision is None


def test_memory_vectors_are_encrypted_owner_scoped_profile_bound_and_survive_recreation(tmp_path):
    path = tmp_path / "lila.sqlite3"
    memory = MemorySnippet(
        memory_id="vector-memory",
        content="private semantic vector source phrase",
    )
    store = SqliteLilaStore(path, KEY)
    run(store.save_memory(principal_id="owner-a", memory=memory))
    saved = run(store.save_memory_vectors(
        principal_id="owner-a",
        embeddings=((memory, (0.125, 0.875)),),
        provider_id="local:memory-embedding:0123456789abcdef",
        model_id="nomic-embed-text-v1",
    ))
    assert saved == ("vector-memory",)

    reopened = SqliteLilaStore(path, KEY)
    assert run(reopened.load_memory_vectors(
        principal_id="owner-a",
        memories=(memory,),
        provider_id="local:memory-embedding:0123456789abcdef",
        model_id="nomic-embed-text-v1",
        dimensions=2,
    )) == {"vector-memory": (0.125, 0.875)}
    assert run(reopened.load_memory_vectors(
        principal_id="owner-b",
        memories=(memory,),
        provider_id="local:memory-embedding:0123456789abcdef",
        model_id="nomic-embed-text-v1",
        dimensions=2,
    )) == {}
    assert run(reopened.load_memory_vectors(
        principal_id="owner-a",
        memories=(memory,),
        provider_id="cloud:memory-embedding:fedcba9876543210",
        model_id="nomic-embed-text-v1",
        dimensions=2,
    )) == {}
    assert run(reopened.load_memory_vectors(
        principal_id="owner-a",
        memories=(memory,),
        provider_id="local:memory-embedding:0123456789abcdef",
        model_id="nomic-embed-text-v2",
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
        b"private semantic vector source phrase",
        b"0.125,0.875",
        b"nomic-embed-text-v1",
        b"local:memory-embedding",
    ):
        assert private_value not in database_bytes


def test_memory_vector_index_invalidates_updates_and_rejects_stale_backfill(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    original = MemorySnippet(memory_id="mutable-memory", content="original source")
    run(store.save_memory(principal_id="owner", memory=original))
    run(store.save_memory_vectors(
        principal_id="owner",
        embeddings=((original, (1.0, 0.0)),),
        provider_id="local:memory-embedding:0123456789abcdef",
        model_id="embed-v1",
    ))

    replacement = MemorySnippet(
        memory_id="mutable-memory",
        content="corrected source",
    )
    run(store.save_memory(principal_id="owner", memory=replacement))
    assert run(store.load_memory_vectors(
        principal_id="owner",
        memories=(replacement,),
        provider_id="local:memory-embedding:0123456789abcdef",
        model_id="embed-v1",
        dimensions=2,
    )) == {}

    # A slow embedding request based on the old snapshot cannot repopulate stale data.
    assert run(store.save_memory_vectors(
        principal_id="owner",
        embeddings=((original, (1.0, 0.0)),),
        provider_id="local:memory-embedding:0123456789abcdef",
        model_id="embed-v1",
    )) == ()
    assert run(store.load_memory_vectors(
        principal_id="owner",
        memories=(replacement,),
        provider_id="local:memory-embedding:0123456789abcdef",
        model_id="embed-v1",
        dimensions=2,
    )) == {}


def test_memory_vector_ciphertext_tampering_fails_closed(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    memory = MemorySnippet(memory_id="tampered-vector", content="tamper source")
    run(store.save_memory(principal_id="owner", memory=memory))
    run(store.save_memory_vectors(
        principal_id="owner",
        embeddings=((memory, (0.6, 0.8)),),
        provider_id="local:memory-embedding:0123456789abcdef",
        model_id="embed-v1",
    ))

    owner_key = store._owner_key("owner")
    memory_key = store._resource_key("memory", memory.memory_id, 128)
    database = sqlite3.connect(path)
    try:
        row = database.execute(
            "SELECT profile_key, ciphertext FROM lila_memory_vectors "
            "WHERE owner_key=? AND memory_key=?",
            (owner_key, memory_key),
        ).fetchone()
        assert row is not None
        corrupted = bytearray(row[1])
        corrupted[0] ^= 0x01
        database.execute(
            "UPDATE lila_memory_vectors SET ciphertext=? "
            "WHERE owner_key=? AND memory_key=? AND profile_key=?",
            (bytes(corrupted), owner_key, memory_key, row[0]),
        )
        database.commit()
    finally:
        database.close()

    with pytest.raises(LilaStoreIntegrityError):
        run(store.load_memory_vectors(
            principal_id="owner",
            memories=(memory,),
            provider_id="local:memory-embedding:0123456789abcdef",
            model_id="embed-v1",
            dimensions=2,
        ))


def test_schema_v8_migration_adds_vector_table_without_losing_memory(tmp_path):
    path = tmp_path / "lila.sqlite3"
    original = SqliteLilaStore(path, KEY)
    memory = MemorySnippet(memory_id="legacy-vector-memory", content="legacy memory survives")
    run(original.save_memory(principal_id="owner", memory=memory))

    database = sqlite3.connect(path)
    database.execute("DROP TABLE lila_memory_vectors")
    database.execute("PRAGMA user_version=8")
    database.commit()
    database.close()

    migrated = SqliteLilaStore(path, KEY)
    run(migrated.initialize())
    record = run(migrated.get_memory(
        principal_id="owner",
        memory_id="legacy-vector-memory",
    ))
    assert record is not None
    assert record.memory.content == "legacy memory survives"

    database = sqlite3.connect(path)
    assert database.execute("PRAGMA user_version").fetchone()[0] == 12
    assert database.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='lila_memory_vectors'"
    ).fetchone() is not None
    database.close()


def test_verified_backup_restores_encrypted_history_and_memory_from_wal_snapshot(tmp_path):
    source_path = tmp_path / "source.sqlite3"
    backup_path = tmp_path / "backup.sqlite3"
    restored_path = tmp_path / "restored.sqlite3"
    store = SqliteLilaStore(source_path, KEY)
    run(store.append_turn(
        principal_id="owner-a",
        conversation_id="shared",
        user_message="private backup question",
        assistant_message="private backup answer",
    ))
    run(store.append_turn(
        principal_id="owner-b",
        conversation_id="shared",
        user_message="owner b private question",
        assistant_message="owner b private answer",
    ))
    run(store.save_memory(
        principal_id="owner-a",
        memory=MemorySnippet(memory_id="backup-memory", content="private backup memory"),
    ))

    # Keep a read transaction open while SQLite snapshots the live WAL database.
    reader = sqlite3.connect(source_path)
    try:
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM lila_messages").fetchone()
        manifest = run(store.create_backup(backup_path))
    finally:
        reader.close()

    assert manifest["schema_version"] == 12
    assert backup_path.exists()
    manifest_path = tmp_path / "backup.sqlite3.manifest.json"
    assert manifest_path.exists()
    assert stat.S_IMODE(backup_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(manifest_path.stat().st_mode) == 0o600
    assert not (tmp_path / "backup.sqlite3-wal").exists()
    assert not (tmp_path / "backup.sqlite3-shm").exists()

    backup_bytes = backup_path.read_bytes()
    for plaintext in (
        b"owner-a",
        b"owner-b",
        b"private backup question",
        b"private backup answer",
        b"private backup memory",
    ):
        assert plaintext not in backup_bytes

    restored = run(SqliteLilaStore.restore_backup(
        backup_path, restored_path, KEY
    ))
    assert restored["database_sha256"] == manifest["database_sha256"]
    recovered = SqliteLilaStore(restored_path, KEY)
    owner_a = run(recovered.load_recent_messages(
        principal_id="owner-a", conversation_id="shared", limit=10
    ))
    owner_b = run(recovered.load_recent_messages(
        principal_id="owner-b", conversation_id="shared", limit=10
    ))
    assert [message.content for message in owner_a] == [
        "private backup question", "private backup answer"
    ]
    assert [message.content for message in owner_b] == [
        "owner b private question", "owner b private answer"
    ]
    assert run(recovered.search_relevant_memories(
        principal_id="owner-a", query="backup memory", limit=8
    ))[0].content == "private backup memory"
    assert run(recovered.search_relevant_memories(
        principal_id="owner-b", query="backup memory", limit=8
    )) == ()


def test_backup_restore_rejects_wrong_key_and_manifest_tampering(tmp_path):
    source_path = tmp_path / "source.sqlite3"
    backup_path = tmp_path / "backup.sqlite3"
    run(SqliteLilaStore(source_path, KEY).append_turn(
        principal_id="owner", conversation_id="chat",
        user_message="hello", assistant_message="world",
    ))
    run(SqliteLilaStore(source_path, KEY).create_backup(backup_path))
    restored_path = tmp_path / "restored.sqlite3"
    wrong_key = bytes.fromhex(
        "6665646362613938373635343332313066656463626139383736353433323130"
    )

    with pytest.raises(LilaStoreIntegrityError):
        run(SqliteLilaStore.restore_backup(backup_path, restored_path, wrong_key))
    assert not restored_path.exists()

    manifest_path = tmp_path / "backup.sqlite3.manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="ascii"))
    manifest["created_at_ms"] += 1
    manifest_path.write_text(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")),
        encoding="ascii",
    )
    with pytest.raises(LilaStoreIntegrityError):
        run(SqliteLilaStore.restore_backup(backup_path, restored_path, KEY))
    assert not restored_path.exists()


def test_backup_restore_rejects_snapshot_older_than_external_checkpoint(tmp_path):
    source_path = tmp_path / "source.sqlite3"
    backup_path = tmp_path / "backup.sqlite3"
    run(SqliteLilaStore(source_path, KEY).append_turn(
        principal_id="owner", conversation_id="chat",
        user_message="checkpoint test", assistant_message="stored safely",
    ))
    run(SqliteLilaStore(source_path, KEY).create_backup(backup_path))
    manifest_path = Path(f"{backup_path}.manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="ascii"))
    restored_path = tmp_path / "restored.sqlite3"

    # The checkpoint is supplied by a trusted source external to the backup.
    # A perfectly valid but older signed snapshot must still be rejected.
    with pytest.raises(LilaStoreIntegrityError, match="trusted restore checkpoint"):
        run(SqliteLilaStore.restore_backup(
            backup_path, restored_path, KEY,
            minimum_backup_created_at_ms=int(manifest["created_at_ms"]) + 1,
        ))
    assert not restored_path.exists()

    # The exact trusted floor remains compatible with ordinary verified restore.
    restored = run(SqliteLilaStore.restore_backup(
        backup_path, restored_path, KEY,
        minimum_backup_created_at_ms=int(manifest["created_at_ms"]),
    ))
    assert restored["database_sha256"] == manifest["database_sha256"]


def test_backup_restore_rejects_database_tampering_and_never_overwrites(tmp_path):
    source_path = tmp_path / "source.sqlite3"
    backup_path = tmp_path / "backup.sqlite3"
    run(SqliteLilaStore(source_path, KEY).append_turn(
        principal_id="owner", conversation_id="chat",
        user_message="hello", assistant_message="world",
    ))
    store = SqliteLilaStore(source_path, KEY)
    run(store.create_backup(backup_path))

    with pytest.raises(FileExistsError):
        run(store.create_backup(backup_path))

    restored_path = tmp_path / "restored.sqlite3"
    restored_path.write_bytes(b"preserve-existing-file")
    with pytest.raises(FileExistsError):
        run(SqliteLilaStore.restore_backup(backup_path, restored_path, KEY))
    assert restored_path.read_bytes() == b"preserve-existing-file"

    with backup_path.open("r+b") as backup_file:
        backup_file.seek(-1, os.SEEK_END)
        last_byte = backup_file.read(1)
        backup_file.seek(-1, os.SEEK_END)
        backup_file.write(bytes([last_byte[0] ^ 0x01]))
    restored_path.unlink()
    with pytest.raises(LilaStoreIntegrityError):
        run(SqliteLilaStore.restore_backup(backup_path, restored_path, KEY))
    assert not restored_path.exists()


@pytest.mark.parametrize(
    "publication_target",
    ("backup-database", "backup-manifest", "restore-database"),
)
def test_backup_restore_publication_rejects_target_created_after_preflight(
    tmp_path, monkeypatch, publication_target
):
    source_path = tmp_path / "source.sqlite3"
    backup_path = tmp_path / "backup.sqlite3"
    restored_path = tmp_path / "restored.sqlite3"
    store = SqliteLilaStore(source_path, KEY)
    run(store.append_turn(
        principal_id="owner",
        conversation_id="publication-race",
        user_message="backup publication question",
        assistant_message="backup publication answer",
    ))

    if publication_target == "restore-database":
        run(store.create_backup(backup_path))
        target = restored_path
    elif publication_target == "backup-manifest":
        target = Path(f"{backup_path}.manifest.json")
    else:
        target = backup_path

    sentinel = b"created by a competing writer"
    original_link = sqlite_store_module.os.link
    injected = False

    def create_competing_target(source, destination, *args, **kwargs):
        nonlocal injected
        if Path(destination) == target and not injected:
            target.write_bytes(sentinel)
            injected = True
        return original_link(source, destination, *args, **kwargs)

    monkeypatch.setattr(
        sqlite_store_module.os, "link", create_competing_target
    )

    with pytest.raises(FileExistsError):
        if publication_target == "restore-database":
            run(SqliteLilaStore.restore_backup(
                backup_path, restored_path, KEY
            ))
        else:
            run(store.create_backup(backup_path))

    assert injected is True
    assert target.read_bytes() == sentinel
    if publication_target == "backup-database":
        assert not Path(f"{backup_path}.manifest.json").exists()
    if publication_target == "backup-manifest":
        # The database may have been published before the competing manifest
        # appeared. Without a valid signed manifest it is an orphan, not a
        # restorable backup; never delete it through a racy pathname rollback.
        assert backup_path.is_file()
        with pytest.raises(LilaStoreIntegrityError):
            run(SqliteLilaStore.restore_backup(
                backup_path, restored_path, KEY
            ))
    assert not tuple(tmp_path.glob(f".{backup_path.name}.*.tmp"))
    assert not tuple(tmp_path.glob(f".{restored_path.name}.*.restore.tmp"))


@pytest.mark.parametrize("publication_kind", ("backup", "restore"))
def test_backup_restore_failure_never_unlinks_a_replaced_published_path(
    tmp_path, monkeypatch, publication_kind
):
    source_path = tmp_path / "source.sqlite3"
    backup_path = tmp_path / "backup.sqlite3"
    restored_path = tmp_path / "restored.sqlite3"
    store = SqliteLilaStore(source_path, KEY)
    run(store.append_turn(
        principal_id="owner",
        conversation_id="cleanup-race",
        user_message="backup cleanup question",
        assistant_message="backup cleanup answer",
    ))

    if publication_kind == "restore":
        run(store.create_backup(backup_path))
        target = restored_path
    else:
        target = backup_path

    sentinel = b"replacement created after publication"
    original_lstat = Path.lstat
    captured_stat = None
    race_started = False
    post_race_lstat_calls = 0

    def lstat_with_replacement(path):
        nonlocal captured_stat, post_race_lstat_calls
        if Path(path) != target:
            return original_lstat(path)
        if race_started:
            post_race_lstat_calls += 1
            return captured_stat
        current = original_lstat(path)
        captured_stat = current
        return current

    monkeypatch.setattr(Path, "lstat", lstat_with_replacement)
    original_fsync_directory = SqliteLilaStore._fsync_directory
    fsync_calls = 0

    def replace_target_then_fail(directory):
        nonlocal race_started, fsync_calls
        fsync_calls += 1
        if fsync_calls == 1:
            race_started = True
            target.unlink()
            target.write_bytes(sentinel)
            raise OSError("injected directory fsync failure")
        return original_fsync_directory(directory)

    monkeypatch.setattr(
        SqliteLilaStore,
        "_fsync_directory",
        staticmethod(replace_target_then_fail),
    )

    with pytest.raises(LilaStorePublicationUncertainError):
        if publication_kind == "restore":
            run(SqliteLilaStore.restore_backup(
                backup_path, restored_path, KEY
            ))
        else:
            run(store.create_backup(backup_path))

    assert target.read_bytes() == sentinel
    assert post_race_lstat_calls == 0
    assert not tuple(tmp_path.glob(f".{backup_path.name}.*.tmp"))
    assert not tuple(tmp_path.glob(f".{restored_path.name}.*.restore.tmp"))


def test_backup_rejects_non_private_destination_directory(tmp_path):
    source_path = tmp_path / "source.sqlite3"
    run(SqliteLilaStore(source_path, KEY).initialize())
    shared_directory = tmp_path / "shared"
    shared_directory.mkdir()
    shared_directory.chmod(0o755)
    try:
        with pytest.raises(RuntimeError, match="private to the service account"):
            run(SqliteLilaStore(source_path, KEY).create_backup(
                shared_directory / "backup.sqlite3"
            ))
    finally:
        shared_directory.chmod(0o700)



_AEAD_RECORD_CASES = (
    pytest.param(
        "lila_messages",
        "ciphertext",
        ("owner_key", "conversation_key", "sequence"),
        "role='user'",
        id="messages",
    ),
    pytest.param(
        "lila_memories",
        "ciphertext",
        ("owner_key", "memory_key"),
        "",
        id="memories",
    ),
    pytest.param(
        "lila_memory_vectors",
        "ciphertext",
        ("owner_key", "memory_key", "profile_key"),
        "",
        id="memory-vectors",
    ),
    pytest.param(
        "lila_turn_requests",
        "response_ciphertext",
        ("owner_key", "request_key"),
        "state='completed'",
        id="idempotency-responses",
    ),
    pytest.param(
        "lila_providers",
        "ciphertext",
        ("owner_key", "provider_key"),
        "",
        id="providers",
    ),
    pytest.param(
        "lila_conversation_models",
        "ciphertext",
        ("owner_key", "conversation_key"),
        "",
        id="conversation-models",
    ),
)


def seed_all_encrypted_record_families(store):
    run(store.append_turn(
        principal_id="owner-a",
        conversation_id="backup-chat",
        user_message="backup integrity question",
        assistant_message="backup integrity answer",
    ))
    run(store.append_turn(
        principal_id="owner-b",
        conversation_id="backup-chat",
        user_message="owner b integrity question",
        assistant_message="owner b integrity answer",
    ))

    memory = MemorySnippet(
        memory_id="backup-integrity-memory",
        content="encrypted memory vector source",
    )
    run(store.save_memory(principal_id="owner-a", memory=memory))
    run(store.save_memory_vectors(
        principal_id="owner-a",
        embeddings=((memory, (0.25, 0.75)),),
        provider_id="local:memory-embedding:0123456789abcdef",
        model_id="embed-v1",
    ))

    idempotency = {
        "principal_id": "owner-a",
        "conversation_id": "backup-chat",
        "idempotency_key": "00000000-0000-4000-8000-000000000321",
        "user_message": "idempotent backup question",
    }
    assert run(store.reserve_idempotent_turn(**idempotency)) is None
    response = CoreTurnResponse(
        conversation_id="backup-chat",
        text="idempotent backup answer",
        provider_id="cloud-primary",
        model_id="model-a",
        agent_id="lila.primary",
        identity_revision="a" * 64,
        identity_provenance="canonical",
    )
    run(store.complete_idempotent_turn(
        **idempotency,
        assistant_message=response.text,
        response=response,
    ))

    provider = {
        "provider_id": "cloud-primary",
        "provider_type": "cloud",
        "base_url": "https://api.vendor.example/v1",
        "model_id": "model-a",
        "api_key": "test-only-provider-secret",
        "timeout_seconds": 30.0,
        "capabilities": ["chat"],
        "enabled": True,
    }
    run(store.save_provider(
        principal_id="owner-a",
        provider=provider,
        create_only=True,
    ))
    run(store.set_conversation_model(
        principal_id="owner-a",
        conversation_id="backup-chat",
        provider_id="cloud-primary",
        model_id="model-a",
    ))


def flip_aead_payload(path, table, payload_column, key_columns, extra_where):
    database = sqlite3.connect(path)
    try:
        selected = ", ".join((*key_columns, payload_column))
        query = "SELECT " + selected + " FROM " + table
        if extra_where:
            query += " WHERE " + extra_where
        query += " LIMIT 1"
        row = database.execute(query).fetchone()
        assert row is not None
        damaged = bytearray(row[-1])
        damaged[-1] ^= 0x01
        where = " AND ".join(column + "=?" for column in key_columns)
        cursor = database.execute(
            "UPDATE " + table + " SET " + payload_column + "=? WHERE " + where,
            (bytes(damaged), *row[:-1]),
        )
        assert cursor.rowcount == 1
        database.commit()
    finally:
        database.close()


def resign_backup_manifest_for_test(backup_path):
    manifest_path = Path(str(backup_path) + ".manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="ascii"))
    database_bytes = backup_path.read_bytes()
    manifest["database_size"] = len(database_bytes)
    manifest["database_sha256"] = hashlib.sha256(database_bytes).hexdigest()
    fields = {
        key: manifest[key]
        for key in (
            "format",
            "version",
            "schema_version",
            "created_at_ms",
            "database_size",
            "database_sha256",
        )
    }
    canonical = json.dumps(
        fields, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii")
    manifest_key = hmac.new(
        KEY, b"lila-backup-manifest-v1", hashlib.sha256
    ).digest()
    manifest["signature"] = hmac.new(
        manifest_key,
        b"lila-backup-manifest-v1\0" + canonical,
        hashlib.sha256,
    ).hexdigest()
    manifest_path.write_text(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")),
        encoding="ascii",
    )


@pytest.mark.parametrize(
    ("table", "payload_column", "key_columns", "extra_where"),
    _AEAD_RECORD_CASES,
)
def test_backup_rejects_ciphertext_tampering_in_every_encrypted_record_family(
    tmp_path, table, payload_column, key_columns, extra_where
):
    source_path = tmp_path / "source.sqlite3"
    backup_path = tmp_path / "backup.sqlite3"
    store = SqliteLilaStore(source_path, KEY)
    seed_all_encrypted_record_families(store)
    flip_aead_payload(
        source_path, table, payload_column, key_columns, extra_where
    )

    with pytest.raises(LilaStoreIntegrityError):
        run(store.create_backup(backup_path))

    assert not backup_path.exists()
    assert not Path(str(backup_path) + ".manifest.json").exists()


@pytest.mark.parametrize(
    ("table", "payload_column", "key_columns", "extra_where"),
    _AEAD_RECORD_CASES,
)
def test_restore_rejects_authenticated_manifest_with_corrupted_aead_record(
    tmp_path, table, payload_column, key_columns, extra_where
):
    source_path = tmp_path / "source.sqlite3"
    backup_path = tmp_path / "backup.sqlite3"
    restored_path = tmp_path / "restored.sqlite3"
    store = SqliteLilaStore(source_path, KEY)
    seed_all_encrypted_record_families(store)
    run(store.create_backup(backup_path))

    # Re-signing the modified test fixture proves restore checks the AEAD tags,
    # not only the outer SHA-256 digest and manifest HMAC.
    flip_aead_payload(
        backup_path, table, payload_column, key_columns, extra_where
    )
    resign_backup_manifest_for_test(backup_path)

    with pytest.raises(LilaStoreIntegrityError):
        run(SqliteLilaStore.restore_backup(
            backup_path, restored_path, KEY
        ))

    assert not restored_path.exists()


def test_backup_fails_closed_when_new_aead_columns_are_not_registered(tmp_path):
    source_path = tmp_path / "source.sqlite3"
    backup_path = tmp_path / "backup.sqlite3"
    store = SqliteLilaStore(source_path, KEY)
    run(store.initialize())

    database = sqlite3.connect(source_path)
    try:
        database.execute(
            "CREATE TABLE lila_future_secret (nonce BLOB NOT NULL, ciphertext BLOB NOT NULL)"
        )
        database.commit()
    finally:
        database.close()

    with pytest.raises(LilaStoreIntegrityError):
        run(store.create_backup(backup_path))

    assert not backup_path.exists()
    assert not Path(str(backup_path) + ".manifest.json").exists()


def test_history_rejects_tampered_turn_metadata_even_when_message_ciphertext_is_intact(
    tmp_path,
):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.append_turn(
        principal_id="owner-a",
        conversation_id="metadata-chat",
        user_message="metadata question",
        assistant_message="metadata answer",
        provider_id="provider-a",
        model_id="model-a",
        identity_revision="a" * 64,
    ))

    database = sqlite3.connect(path)
    try:
        database.execute(
            "UPDATE lila_turn_metadata SET model_id='model-tampered' "
            "WHERE provider_id='provider-a'"
        )
        database.commit()
    finally:
        database.close()

    with pytest.raises(LilaStoreIntegrityError):
        run(store.load_conversation_page(
            principal_id="owner-a", conversation_id="metadata-chat", limit=20
        ))


def test_recent_history_rejects_tampered_turn_metadata_even_when_ciphertext_is_intact(
    tmp_path,
):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.append_turn(
        principal_id="owner-a",
        conversation_id="recent-metadata-chat",
        user_message="metadata question",
        assistant_message="metadata answer",
        provider_id="provider-a",
        model_id="model-a",
        identity_revision="e" * 64,
    ))

    database = sqlite3.connect(path)
    try:
        database.execute(
            "UPDATE lila_turn_metadata SET model_id='model-tampered' "
            "WHERE provider_id='provider-a'"
        )
        database.commit()
    finally:
        database.close()

    with pytest.raises(LilaStoreIntegrityError):
        run(store.load_recent_messages(
            principal_id="owner-a",
            conversation_id="recent-metadata-chat",
            limit=20,
        ))


def test_history_rejects_deleted_turn_metadata_when_message_mac_remains(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.append_turn(
        principal_id="owner-a",
        conversation_id="metadata-chat",
        user_message="metadata question",
        assistant_message="metadata answer",
        provider_id="provider-a",
        model_id="model-a",
        identity_revision="b" * 64,
    ))

    database = sqlite3.connect(path)
    try:
        database.execute("DELETE FROM lila_turn_metadata")
        database.commit()
    finally:
        database.close()

    with pytest.raises(LilaStoreIntegrityError):
        run(store.load_conversation_page(
            principal_id="owner-a", conversation_id="metadata-chat", limit=20
        ))


def test_schema_v10_migration_binds_existing_turn_metadata_to_assistant_messages(
    tmp_path,
):
    path = tmp_path / "lila.sqlite3"
    original = SqliteLilaStore(path, KEY)
    run(original.append_turn(
        principal_id="owner-a",
        conversation_id="legacy-metadata-chat",
        user_message="legacy metadata question",
        assistant_message="legacy metadata answer",
        provider_id="legacy-provider",
        model_id="legacy-model",
        identity_revision="c" * 64,
    ))

    database = sqlite3.connect(path)
    try:
        database.execute("ALTER TABLE lila_messages DROP COLUMN turn_metadata_mac")
        database.execute("PRAGMA user_version=10")
        database.commit()
    finally:
        database.close()

    migrated = SqliteLilaStore(path, KEY)
    run(migrated.initialize())
    page, cursor = run(migrated.load_conversation_page(
        principal_id="owner-a", conversation_id="legacy-metadata-chat", limit=20
    ))
    assert cursor is None
    assert page[-1].provider_id == "legacy-provider"
    assert page[-1].model_id == "legacy-model"
    assert page[-1].identity_revision == "c" * 64

    database = sqlite3.connect(path)
    try:
        mac = database.execute(
            "SELECT turn_metadata_mac FROM lila_messages "
            "WHERE role='assistant' AND conversation_key=?",
            (migrated._resource_key("conversation", "legacy-metadata-chat", 128),),
        ).fetchone()[0]
        assert isinstance(mac, bytes) and len(mac) == 32
        assert database.execute("PRAGMA user_version").fetchone()[0] == 12
    finally:
        database.close()


def test_restore_rejects_tampered_turn_metadata_even_with_resigned_manifest(tmp_path):
    source_path = tmp_path / "source.sqlite3"
    backup_path = tmp_path / "backup.sqlite3"
    restored_path = tmp_path / "restored.sqlite3"
    store = SqliteLilaStore(source_path, KEY)
    run(store.append_turn(
        principal_id="owner-a",
        conversation_id="metadata-backup-chat",
        user_message="backup metadata question",
        assistant_message="backup metadata answer",
        provider_id="provider-a",
        model_id="model-a",
        identity_revision="d" * 64,
    ))
    run(store.create_backup(backup_path))

    database = sqlite3.connect(backup_path)
    try:
        database.execute(
            "UPDATE lila_turn_metadata SET provider_id='provider-tampered'"
        )
        database.commit()
    finally:
        database.close()
    resign_backup_manifest_for_test(backup_path)

    with pytest.raises(LilaStoreIntegrityError):
        run(SqliteLilaStore.restore_backup(backup_path, restored_path, KEY))
    assert not restored_path.exists()



def test_restore_authenticated_v11_backup_migrates_isolated_copy_to_v12(tmp_path):
    source_path = tmp_path / "source.sqlite3"
    backup_path = tmp_path / "backup-v11.sqlite3"
    restored_path = tmp_path / "restored-v12.sqlite3"
    store = SqliteLilaStore(source_path, KEY)
    run(store.append_turn(
        principal_id="owner-v11",
        conversation_id="legacy-backup-chat",
        user_message="legacy backup question",
        assistant_message="legacy backup answer",
        provider_id="legacy-provider",
        model_id="legacy-model",
        identity_revision="f" * 64,
    ))
    run(store.create_backup(backup_path))

    database = sqlite3.connect(backup_path)
    try:
        database.execute("ALTER TABLE lila_messages DROP COLUMN integrity_mac")
        database.execute("DROP TABLE lila_conversation_seals")
        database.execute("PRAGMA user_version=11")
        database.commit()
    finally:
        database.close()
    manifest_path = Path(str(backup_path) + ".manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="ascii"))
    manifest["schema_version"] = 11
    manifest_path.write_text(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")), encoding="ascii"
    )
    resign_backup_manifest_for_test(backup_path)
    original_backup = backup_path.read_bytes()
    original_manifest = manifest_path.read_bytes()

    result = run(SqliteLilaStore.restore_backup(backup_path, restored_path, KEY))

    assert result["schema_version"] == 11  # signed source artifact provenance
    assert backup_path.read_bytes() == original_backup
    assert manifest_path.read_bytes() == original_manifest
    restored = sqlite3.connect(restored_path)
    try:
        assert restored.execute("PRAGMA user_version").fetchone()[0] == 12
        assert restored.execute("PRAGMA journal_mode").fetchone()[0].lower() == "delete"
        assert restored.execute(
            "SELECT COUNT(*) FROM lila_conversation_seals"
        ).fetchone()[0] == 1
        # Schema v12 restore must preserve v11 authenticated provider/model
        # provenance while rebuilding the transcript chain.
        assert restored.execute(
            "SELECT COUNT(*) FROM lila_turn_metadata"
        ).fetchone()[0] == 1
        metadata_mac = restored.execute(
            "SELECT turn_metadata_mac FROM lila_messages "
            "WHERE role='assistant' AND turn_metadata_mac IS NOT NULL"
        ).fetchone()
        assert metadata_mac is not None
        assert len(bytes(metadata_mac[0])) == 32
    finally:
        restored.close()
    page, cursor = run(SqliteLilaStore(restored_path, KEY).load_conversation_page(
        principal_id="owner-v11", conversation_id="legacy-backup-chat", limit=20
    ))
    assert cursor is None
    assert [message.content for message in page] == [
        "legacy backup question", "legacy backup answer"
    ]
    assert not list(tmp_path.glob(".*.v12-migrate.tmp"))
    assert not Path(f"{restored_path}-wal").exists()
    assert not Path(f"{restored_path}-shm").exists()


@pytest.mark.parametrize(
    "checkpoint",
    (True, False, -1, 1.5, "123", None),
)
def test_backup_restore_rejects_invalid_external_checkpoint_values(tmp_path, checkpoint):
    source_path = tmp_path / "source.sqlite3"
    backup_path = tmp_path / "backup.sqlite3"
    destination_path = tmp_path / "restored.sqlite3"
    store = SqliteLilaStore(source_path, KEY)
    run(store.append_turn(
        principal_id="checkpoint-owner",
        conversation_id="checkpoint-chat",
        user_message="checkpoint validation",
        assistant_message="checkpoint is typed",
    ))
    run(store.create_backup(backup_path))

    if checkpoint is None:
        # None is the documented compatibility mode: no trusted floor supplied.
        restored = run(SqliteLilaStore.restore_backup(
            backup_path, destination_path, KEY,
            minimum_backup_created_at_ms=checkpoint,
        ))
        assert restored["restored_path"] == str(destination_path)
        assert destination_path.is_file()
        return

    with pytest.raises(ValueError, match="non-negative integer"):
        run(SqliteLilaStore.restore_backup(
            backup_path, destination_path, KEY,
            minimum_backup_created_at_ms=checkpoint,
        ))
    assert not destination_path.exists()


@pytest.mark.parametrize(
    "invalid_provider",
    [
        {"provider_id": "bad-provider", "provider_type": "local"},
        {
            "provider_id": "bad-provider",
            "provider_type": "local",
            "base_url": "http://127.0.0.1:1234/v1",
            "model_id": "model-a",
            "api_key": None,
            "timeout_seconds": True,
            "capabilities": ["chat"],
            "enabled": True,
        },
        {
            "provider_id": "bad-provider",
            "provider_type": "local",
            "base_url": "http://127.0.0.1:1234/v1",
            "model_id": "model-a",
            "api_key": "x" * 4097,
            "timeout_seconds": 30,
            "capabilities": ["chat"],
            "enabled": True,
        },
    ],
)
def test_save_provider_rejects_malformed_payload_before_store_initialization(
    tmp_path, invalid_provider
):
    path = tmp_path / "provider-validation.sqlite3"
    store = SqliteLilaStore(path, KEY)

    with pytest.raises(ValueError, match="Provider configuration fields are invalid"):
        run(store.save_provider(principal_id="owner-a", provider=invalid_provider))

    # Validation must happen before DB initialization or a ciphertext record is written.
    assert not path.exists()



def test_conversation_model_selection_rejects_provider_without_chat_capability(
    tmp_path, monkeypatch
):
    store = SqliteLilaStore(tmp_path / "provider-capability.sqlite3", KEY)
    provider = {
        "provider_id": "provider-no-chat",
        "provider_type": "local",
        "base_url": "http://127.0.0.1:1234/v1",
        "model_id": "model-a",
        "api_key": None,
        "timeout_seconds": 30,
        "capabilities": ["chat"],
        "enabled": True,
    }
    run(store.save_provider(principal_id="owner-a", provider=provider))
    monkeypatch.setattr(
        store,
        "_decode_provider",
        lambda *args, **kwargs: {**provider, "capabilities": []},
    )

    with pytest.raises(ValueError, match="Selected provider does not support chat"):
        run(store.set_conversation_model(
            principal_id="owner-a",
            conversation_id="capability-chat",
            provider_id="provider-no-chat",
            model_id="model-a",
        ))

    assert run(store.get_conversation_model(
        principal_id="owner-a", conversation_id="capability-chat"
    )) is None



def test_memory_correction_rejects_superseded_replacement_status(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    run(store.save_memory(
        principal_id="owner",
        memory=MemorySnippet(
            memory_id="original",
            content="The original confirmed fact",
            status="confirmed",
        ),
    ))

    with pytest.raises(ValueError, match="correction cannot itself be marked superseded"):
        run(store.correct_memory(
            principal_id="owner",
            previous_memory_id="original",
            replacement=MemorySnippet(
                memory_id="invalid-replacement",
                content="A replacement cannot already be superseded",
                status="superseded",
                links=(
                    MemoryLink(
                        target_memory_id="original",
                        relation="supersedes",
                    ),
                ),
            ),
        ))

    original = run(store.get_memory(principal_id="owner", memory_id="original"))
    replacement = run(store.get_memory(principal_id="owner", memory_id="invalid-replacement"))
    assert original is not None
    assert original.memory.status == "confirmed"
    assert replacement is None


def test_concurrent_memory_corrections_allow_only_one_supersession(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    run(store.save_memory(
        principal_id="owner",
        memory=MemorySnippet(
            memory_id="original",
            content="Original preference before correction",
            status="confirmed",
        ),
    ))

    async def race_corrections():
        return await asyncio.gather(
            *(
                store.correct_memory(
                    principal_id="owner",
                    previous_memory_id="original",
                    replacement=MemorySnippet(
                        memory_id=f"replacement-{index}",
                        content=f"Corrected preference variant {index}",
                        status="confirmed",
                        links=(
                            MemoryLink(
                                target_memory_id="original",
                                relation="supersedes",
                            ),
                        ),
                    ),
                )
                for index in range(2)
            ),
            return_exceptions=True,
        )

    results = run(race_corrections())
    assert sum(result is True for result in results) == 1
    conflicts = [result for result in results if isinstance(result, MemoryCorrectionConflict)]
    assert len(conflicts) == 1

    original = run(store.get_memory(principal_id="owner", memory_id="original"))
    replacements = [
        run(store.get_memory(principal_id="owner", memory_id=f"replacement-{index}"))
        for index in range(2)
    ]
    assert original is not None
    assert original.memory.status == "superseded"
    assert sum(record is not None for record in replacements) == 1
    winner = next(record for record in replacements if record is not None)
    assert winner.memory.links == (
        MemoryLink(target_memory_id="original", relation="supersedes"),
    )


def test_backup_rejects_tampered_memory_retrieval_term_index(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.save_memory(
        principal_id="owner",
        memory=MemorySnippet(
            memory_id="indexed-memory",
            content="private nebula telescope preference",
            status="confirmed",
        ),
    ))

    owner_key = store._owner_key("owner")
    memory_key = store._resource_key("memory", "indexed-memory", 128)
    database = sqlite3.connect(path)
    try:
        row = database.execute(
            "SELECT term_key FROM lila_memory_terms "
            "WHERE owner_key=? AND memory_key=? LIMIT 1",
            (owner_key, memory_key),
        ).fetchone()
        assert row is not None
        replacement_term = "f" * 64
        if row[0] == replacement_term:
            replacement_term = "e" * 64
        database.execute(
            "UPDATE lila_memory_terms SET term_key=? "
            "WHERE owner_key=? AND memory_key=? AND term_key=?",
            (replacement_term, owner_key, memory_key, row[0]),
        )
        database.commit()
    finally:
        database.close()

    with pytest.raises(LilaStoreIntegrityError, match="memory term index"):
        run(store.create_backup(tmp_path / "tampered-backup.sqlite3"))
