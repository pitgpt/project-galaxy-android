"""Typed, encrypted Lila memory metadata and legacy compatibility tests."""

import asyncio
import json
import sqlite3

import pytest
from pydantic import ValidationError

from galaxy_backend.lila_core.memory import MemoryLink, MemoryProvenance, MemorySnippet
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
