"""Typed, encrypted Lila memory metadata and legacy compatibility tests."""

import asyncio
import json
import sqlite3

import pytest
from pydantic import ValidationError

from galaxy_backend.lila_core.memory import (
    MemoryLink,
    MemoryLinkTargetNotFound,
    MemoryProvenance,
    MemorySnippet,
)
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore

KEY = bytes.fromhex("3031323334353637383961626364656630313233343536373839616263646566")


def run(coro):
    return asyncio.run(coro)


def test_typed_memory_metadata_round_trips_encrypted_and_owner_scoped(tmp_path):
    path = tmp_path / "lila.sqlite3"
    memory = MemorySnippet(
        memory_id="episode-42",
        content="The project continuity decision was confirmed",
        memory_type="episodic",
        status="confirmed",
        confidence=0.94,
        importance=0.9,
        provenance=MemoryProvenance(
            source="user_statement",
            reference="private-source-reference-42",
            recorded_at_epoch_millis=1_795_000_000_000,
        ),
        valid_from_epoch_millis=1_795_000_000_000,
        valid_until_epoch_millis=1_795_086_400_000,
        links=(
            MemoryLink(target_memory_id="decision-7", relation="resulted_in"),
            MemoryLink(target_memory_id="project-galaxy", relation="related_to"),
        ),
    )
    store = SqliteLilaStore(path, KEY)
    for target_id, target_content in (
        ("decision-7", "reference node seven"),
        ("project-galaxy", "reference node eight"),
    ):
        run(store.save_memory(
            principal_id="owner-a",
            memory=MemorySnippet(memory_id=target_id, content=target_content),
        ))
    run(store.save_memory(principal_id="owner-a", memory=memory))

    reopened = SqliteLilaStore(path, KEY)
    results = run(reopened.search_relevant_memories(
        principal_id="owner-a", query="project continuity decision", limit=5
    ))
    assert results == (memory,)
    assert run(reopened.search_relevant_memories(
        principal_id="owner-b", query="project continuity decision", limit=5
    )) == ()

    database_bytes = b"".join(
        candidate.read_bytes()
        for candidate in (
            path,
            path.with_name(path.name + "-wal"),
            path.with_name(path.name + "-shm"),
        )
        if candidate.exists()
    )
    assert b"private-source-reference-42" not in database_bytes
    assert b"user_statement" not in database_bytes
    assert b"project continuity decision" not in database_bytes


def test_memory_links_must_resolve_inside_the_same_owner_scope(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    run(store.save_memory(
        principal_id="owner-a",
        memory=MemorySnippet(memory_id="private-target", content="private anchor node"),
    ))

    with pytest.raises(MemoryLinkTargetNotFound):
        run(store.save_memory(
            principal_id="owner-b",
            memory=MemorySnippet(
                memory_id="cross-owner-link",
                content="should not link across owners",
                links=(
                    MemoryLink(
                        target_memory_id="private-target",
                        relation="related_to",
                    ),
                ),
            ),
        ))

    linked = MemorySnippet(
        memory_id="owner-a-link",
        content="owner scoped linked fact",
        links=(
            MemoryLink(
                target_memory_id="private-target",
                relation="supports",
            ),
        ),
    )
    run(store.save_memory(principal_id="owner-a", memory=linked))
    restored = run(store.search_relevant_memories(
        principal_id="owner-a",
        query="owner scoped linked fact",
        limit=5,
    ))
    assert restored == (linked,)


def test_legacy_memory_payload_gets_explicit_unknown_metadata_defaults(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.initialize())

    owner_key = store._owner_key("owner")
    memory_key = store._resource_key("memory", "legacy-memory", 128)
    legacy_payload = json.dumps(
        {"memory_id": "legacy-memory", "content": "legacy continuity memory"},
        separators=(",", ":"),
    ).encode("utf-8")
    nonce, ciphertext = store._encrypt(
        legacy_payload, store._aad("memory", owner_key, memory_key)
    )
    store._save_memory_sync(
        owner_key,
        memory_key,
        nonce,
        ciphertext,
        store._term_keys(owner_key, "legacy continuity memory"),
    )

    reopened = SqliteLilaStore(path, KEY)
    results = run(reopened.search_relevant_memories(
        principal_id="owner", query="legacy continuity", limit=5
    ))
    assert len(results) == 1
    legacy = results[0]
    assert legacy.memory_type == "semantic"
    assert legacy.status == "unreviewed"
    assert legacy.confidence is None
    assert legacy.provenance.source == "legacy_unknown"
    assert legacy.provenance.reference is None
    assert legacy.links == ()


def test_memory_metadata_rejects_invalid_time_ranges_and_self_links():
    with pytest.raises(ValidationError, match="validity end"):
        MemorySnippet(
            memory_id="memory-a",
            content="content",
            valid_from_epoch_millis=200,
            valid_until_epoch_millis=100,
        )

    with pytest.raises(ValidationError, match="link to itself"):
        MemorySnippet(
            memory_id="memory-a",
            content="content",
            links=(MemoryLink(target_memory_id="memory-a", relation="related_to"),),
        )


def test_memory_search_ranks_matching_records_by_typed_metadata(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    memories = (
        MemorySnippet(
            memory_id="confirmed-high",
            content="shared retrieval phrase",
            status="confirmed",
            confidence=0.98,
            importance=0.95,
        ),
        MemorySnippet(
            memory_id="hypothesis-mid",
            content="shared retrieval phrase",
            status="hypothesis",
            confidence=0.6,
            importance=0.4,
        ),
        MemorySnippet(
            memory_id="superseded-high",
            content="shared retrieval phrase",
            status="superseded",
            confidence=0.99,
            importance=1.0,
        ),
    )
    for memory in memories:
        run(store.save_memory(principal_id="owner", memory=memory))

    results = run(store.search_relevant_memories(
        principal_id="owner", query="shared retrieval phrase", limit=5
    ))

    assert [memory.memory_id for memory in results] == [
        "confirmed-high",
        "hypothesis-mid",
        "superseded-high",
    ]


def test_memory_search_keeps_lexical_relevance_ahead_of_metadata(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    run(store.save_memory(
        principal_id="owner",
        memory=MemorySnippet(
            memory_id="exact-superseded",
            content="alpha beta gamma delta",
            status="superseded",
            confidence=0.0,
            importance=0.0,
        ),
    ))
    run(store.save_memory(
        principal_id="owner",
        memory=MemorySnippet(
            memory_id="partial-confirmed",
            content="alpha",
            status="confirmed",
            confidence=1.0,
            importance=1.0,
        ),
    ))

    results = run(store.search_relevant_memories(
        principal_id="owner", query="alpha beta gamma delta", limit=5
    ))

    assert [memory.memory_id for memory in results] == [
        "exact-superseded",
        "partial-confirmed",
    ]


def test_memory_search_respects_validity_without_erasing_expired_history(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    common = {
        "content": "shared temporal memory",
        "status": "confirmed",
        "confidence": 0.9,
        "importance": 0.8,
    }
    run(store.save_memory(
        principal_id="owner",
        memory=MemorySnippet(
            memory_id="currently-valid",
            **common,
            valid_from_epoch_millis=1,
        ),
    ))
    run(store.save_memory(
        principal_id="owner",
        memory=MemorySnippet(
            memory_id="expired-history",
            **common,
            valid_until_epoch_millis=1,
        ),
    ))
    run(store.save_memory(
        principal_id="owner",
        memory=MemorySnippet(
            memory_id="future-record",
            **common,
            valid_from_epoch_millis=9_999_999_999_999,
        ),
    ))

    results = run(store.search_relevant_memories(
        principal_id="owner", query="shared temporal memory", limit=5
    ))

    assert [memory.memory_id for memory in results] == [
        "currently-valid",
        "expired-history",
    ]



def test_get_memory_returns_typed_record_and_owner_scoped_storage_timestamps(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    memory = MemorySnippet(
        memory_id="reviewable-memory",
        content="A durable memory can be inspected without losing its metadata",
        memory_type="identity",
        status="confirmed",
        confidence=0.93,
        importance=0.9,
    )
    run(store.save_memory(principal_id="owner-a", memory=memory))

    record = run(store.get_memory(
        principal_id="owner-a",
        memory_id="reviewable-memory",
    ))
    assert record is not None
    assert record.memory == memory
    assert record.created_at_epoch_millis > 0
    assert record.updated_at_epoch_millis >= record.created_at_epoch_millis
    assert run(store.get_memory(
        principal_id="owner-b",
        memory_id="reviewable-memory",
    )) is None

    reopened = SqliteLilaStore(path, KEY)
    restored = run(reopened.get_memory(
        principal_id="owner-a",
        memory_id="reviewable-memory",
    ))
    assert restored == record
