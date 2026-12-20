import asyncio
from contextlib import closing
import hashlib
import hmac
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

import pytest

import galaxy_backend.lila_core.sqlite_store as sqlite_store_module
from galaxy_backend.lila_core.contracts import CoreTurnResponse, LilaCharacterProfile
from galaxy_backend.lila_core.memory import (
    IdempotencyKeyConflict,
    IdempotentTurnInProgress,
    MemorySnippet,
)
from galaxy_backend.lila_core.sqlite_store import LilaStoreIntegrityError, SqliteLilaStore

KEY = bytes.fromhex("3031323334353637383961626364656630313233343536373839616263646566")


def run(coro):
    return asyncio.run(coro)


def test_committed_turn_queues_only_original_user_message_for_memory(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.append_turn(
        principal_id="owner",
        conversation_id="private-queue-conversation",
        user_message="Remember that I prefer observatories.",
        assistant_message="I also prefer telescopes.",
    ))
    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute(
            "SELECT j.sequence, m.role, j.ciphertext FROM lila_memory_jobs AS j "
            "JOIN lila_messages AS m USING (owner_key, conversation_key, sequence)"
        ).fetchall()
    assert [(sequence, role) for sequence, role, _ in rows] == [(1, "user")]
    assert b"private-queue-conversation" not in rows[0][2]


def test_queued_user_memory_is_extracted_after_restart_and_deduplicated(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    for chat in ("chat-one", "chat-two"):
        run(store.append_turn(
            principal_id="owner",
            conversation_id=chat,
            user_message="Remember that I prefer observatories.",
            assistant_message="Remember that I prefer telescopes.",
        ))
    reopened = SqliteLilaStore(path, KEY)
    assert not run(reopened.search_relevant_memories(
        principal_id="other", query="observatories", limit=8
    ))
    memories = run(reopened.search_relevant_memories(
        principal_id="owner", query="observatories", limit=8
    ))
    assert len(memories) == 1
    assert memories[0].content == "I prefer observatories."
    sources = memories[0].metadata.evidence
    assert {(source.conversation_id, source.sequence) for source in sources} == {
        ("chat-one", 1), ("chat-two", 1),
    }
    revisions = run(reopened.load_memory_revisions(
        principal_id="owner", memory_id=memories[0].memory_id
    ))
    assert len(revisions) == 1
    assert len(revisions[0].metadata.evidence) == 1
    assert not run(reopened.search_relevant_memories(
        principal_id="owner", query="telescopes", limit=8
    ))
    assert run(reopened.delete_memory(principal_id="owner", memory_id=memories[0].memory_id))
    run(reopened.append_turn(
        principal_id="owner",
        conversation_id="chat-three",
        user_message="Remember that I prefer observatories.",
        assistant_message="Understood.",
    ))
    assert not run(reopened.search_relevant_memories(
        principal_id="owner", query="observatories", limit=8
    ))


def test_ordinary_stable_preferences_are_captured_without_inventing_facts(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    for index, content in enumerate((
        "Я предпочитаю короткие ответы.",
        "I prefer Python for automation.",
        "I might prefer Ruby.",
        "I prefer Rust?",
        "I prefer Go. What do you think?",
        "Я предпочитаю Kotlin\nЭто пример фразы.",
    )):
        run(store.append_turn(
            principal_id="owner", conversation_id=f"chat-{index}",
            user_message=content, assistant_message="I prefer Java.",
        ))

    for query, source in (("короткие", "chat-0"), ("Python", "chat-1")):
        memories = run(store.search_relevant_memories(principal_id="owner", query=query, limit=8))
        assert len(memories) == 1
        assert memories[0].metadata.kind == "preference"
        assert memories[0].metadata.evidence[0].conversation_id == source
    for query in ("Ruby", "Rust", "Go", "Kotlin", "Java"):
        assert not run(store.search_relevant_memories(principal_id="owner", query=query, limit=8))


def test_repeated_observations_consolidate_at_the_configured_cross_chat_threshold(tmp_path):
    database_path = tmp_path / "consolidation.sqlite3"
    store = SqliteLilaStore(database_path, KEY, consolidation_min_sources=3)
    owner = "owner"
    content = "The observatory checklist uses an amber stamp."

    def observe(chat):
        run(store.append_turn(
            principal_id=owner, conversation_id=chat,
            user_message=f"Remember that {content}", assistant_message="Understood.",
        ))
        current, = run(store.search_relevant_memories(principal_id=owner, query="amber stamp", limit=8))
        return current

    first = observe("episode-a")
    assert first.metadata.layer == "episodic"
    assert observe("episode-a") == first
    before = observe("episode-b")
    assert before.metadata.layer == "episodic"
    store = SqliteLilaStore(database_path, KEY, consolidation_min_sources=3)
    consolidated = observe("episode-c")
    assert consolidated.memory_id == first.memory_id
    assert consolidated.metadata.layer == "semantic"
    assert consolidated.metadata.kind == "observation"
    assert len(consolidated.metadata.evidence) == 3
    repeated = observe("episode-d")
    assert repeated.metadata.layer == "semantic"
    assert len(repeated.metadata.evidence) == 4
    revisions = run(store.load_memory_revisions(principal_id=owner, memory_id=first.memory_id))
    assert [item.metadata.layer for item in revisions] == ["semantic", "episodic", "episodic"]
    sources = run(store.load_memory_evidence(principal_id=owner, memory_id=first.memory_id))
    assert {source.conversation_id for source in sources} == {"episode-a", "episode-b", "episode-c", "episode-d"}


def test_user_confirmation_supersedes_an_identical_hypothesis_without_erasing_source(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    for chat, text in (
        ("lab-hypothesis", "Hypothesis: The observatory shutter uses a copper spindle."),
        ("lab-confirmation", "Confirmed fact: The observatory shutter uses a copper spindle."),
    ):
        run(store.append_turn(
            principal_id="owner", conversation_id=chat, user_message=text, assistant_message="Understood.",
        ))
        current, = run(store.search_relevant_memories(principal_id="owner", query="copper spindle", limit=5))
        if chat == "lab-hypothesis":
            assert current.metadata.kind == "hypothesis"
            original = current
    assert current.metadata.kind == "fact"
    assert current.metadata.evidence[0].conversation_id == "lab-confirmation"
    superseded, = run(store.search_relevant_memories(
        principal_id="owner", query="copper spindle", limit=5, state="superseded"
    ))
    assert superseded.memory_id == original.memory_id
    assert superseded.metadata.evidence[0].conversation_id == "lab-hypothesis"
    assert superseded.related_memory_ids == (current.memory_id,)
    assert run(store.load_memory_revisions(principal_id="owner", memory_id=original.memory_id)) == (original,)


def test_user_procedural_lessons_retain_the_original_evidence(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    for chat, lesson in (
        ("lesson-en", "Lesson learned: Verify the manifest before importing the leaf catalogue."),
        ("lesson-ru", "Вывод на будущее: Проверяй контрольную сумму перед переносом снимков."),
    ):
        run(store.append_turn(
            principal_id="owner", conversation_id=chat, user_message=lesson,
            assistant_message="Lesson learned: Run the invented verification.",
        ))
    for query, source in (("manifest", "lesson-en"), ("сумму", "lesson-ru")):
        memory, = run(store.search_relevant_memories(principal_id="owner", query=query, limit=5))
        assert memory.metadata.layer == "procedural"
        assert memory.metadata.kind == "observation"
        assert [(ref.conversation_id, ref.sequence) for ref in memory.metadata.evidence] == [(source, 1)]
    assert not run(store.search_relevant_memories(principal_id="owner", query="invented", limit=5))


def test_retention_archives_only_old_low_importance_memories_across_restarts(tmp_path):
    database_path = tmp_path / "retention.sqlite3"
    store = SqliteLilaStore(database_path, KEY)
    owner = "owner"
    run(store.append_turn(
        principal_id=owner, conversation_id="old-chat",
        user_message="Original maintenance record.", assistant_message="Understood.",
    ))
    for memory_id, importance in (("low", 0.1), ("high", 0.9), ("later-low", 0.2), ("recent", 0.1)):
        run(store.save_memory(
            principal_id=owner,
            memory=MemorySnippet(
                memory_id=memory_id, content=f"Maintenance record {memory_id}",
                metadata={
                    "kind": "observation", "subject": "maintenance", "observed_at_ms": 1,
                    "importance": importance, "confidence": 1,
                    "evidence": [{"conversation_id": "old-chat", "sequence": 1}],
                },
            ),
        ))
    with closing(sqlite3.connect(database_path)) as connection, connection:
        for memory_id, timestamp in (("low", 1), ("high", 2), ("later-low", 3)):
            connection.execute(
                "UPDATE lila_memories SET updated_at_ms=? WHERE memory_key=?",
                (timestamp, store._resource_key("memory", memory_id, 128)),
            )
    store._archive_stale_memories(cutoff_ms=100, max_importance=0.25, batch_size=1)
    assert run(store.get_memory(principal_id=owner, memory_id="low")).state == "archived"
    reopened = SqliteLilaStore(database_path, KEY)
    run(reopened.initialize())
    reopened._archive_stale_memories(cutoff_ms=101, max_importance=0.25, batch_size=1)
    assert run(reopened.get_memory(principal_id=owner, memory_id="later-low")).state is None
    reopened._archive_stale_memories(cutoff_ms=102, max_importance=0.25, batch_size=1)
    assert run(reopened.get_memory(principal_id=owner, memory_id="later-low")).state == "archived"
    for memory_id in ("high", "recent"):
        assert run(reopened.get_memory(principal_id=owner, memory_id=memory_id)).state is None
    revisions = run(reopened.load_memory_revisions(principal_id=owner, memory_id="later-low"))
    assert len(revisions) == 1 and revisions[0].state is None
    evidence, = run(reopened.load_memory_evidence(principal_id=owner, memory_id="later-low"))
    assert evidence.message.content == "Original maintenance record."


def test_maintenance_moves_to_next_owner_when_a_batch_fails(tmp_path, monkeypatch):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    owners = ["owner-a", "owner-b"]
    for owner in owners:
        run(store.append_turn(
            principal_id=owner, conversation_id="chat",
            user_message="I prefer observatories.", assistant_message="Understood.",
        ))
    first, second = sorted(store._owner_key(owner) for owner in owners)
    process = store._process_memory_jobs

    def fail_first_owner(owner):
        if owner == first:
            raise RuntimeError("interrupted memory processing")
        process(owner)

    monkeypatch.setattr(store, "_process_memory_jobs", fail_first_owner)
    assert store._maintain_memory_queue("") == first
    assert store._maintain_memory_queue(first) == second
    with closing(sqlite3.connect(store._path)) as connection:
        assert connection.execute("SELECT owner_key FROM lila_memory_jobs").fetchall() == [(first,)]
        assert connection.execute("SELECT owner_key FROM lila_memories").fetchall() == [(second,)]


def test_memory_processing_failure_rolls_back_batch_and_retries_after_restart(tmp_path, monkeypatch):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    for chat, topic in (("chat-1", "binoculars"), ("chat-2", "telescopes")):
        run(store.append_turn(
            principal_id="owner", conversation_id=chat,
            user_message=f"I prefer {topic}.", assistant_message="Understood.",
        ))
    integrate = store._integrate_memory_job
    processed = []

    def interrupt_second_job(*args):
        if processed:
            raise RuntimeError("interrupted memory processing")
        integrate(*args)
        processed.append(True)

    monkeypatch.setattr(store, "_integrate_memory_job", interrupt_second_job)
    assert not run(store.search_relevant_memories(
        principal_id="owner", query="binoculars telescopes", limit=8
    ))
    assert processed == [True]
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM lila_memory_jobs").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM lila_memories").fetchone()[0] == 0
    reopened = SqliteLilaStore(path, KEY)
    recalled = run(reopened.search_relevant_memories(
        principal_id="owner", query="binoculars telescopes", limit=8
    ))
    assert {memory.content for memory in recalled} == {"I prefer binoculars.", "I prefer telescopes."}


@pytest.mark.parametrize("positive,negative,query", [
    ("I prefer observatories.", "I no longer prefer observatories.", "observatories"),
    ("Я не предпочитаю телескопы.", "Я предпочитаю телескопы.", "телескопы"),
])
def test_direct_preference_conflicts_are_disputed_with_provenance(tmp_path, positive, negative, query):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    for owner in ("owner", "other"):
        run(store.append_turn(
            principal_id=owner, conversation_id="first", user_message=positive,
            assistant_message="Understood.",
        ))
    first, = run(store.search_relevant_memories(principal_id="owner", query=query, limit=8))
    run(store.append_turn(
        principal_id="owner", conversation_id="second", user_message=negative,
        assistant_message="Understood.",
    ))
    assert not run(store.search_relevant_memories(principal_id="owner", query=query, limit=8))
    assert len(run(store.search_relevant_memories(principal_id="other", query=query, limit=8))) == 1
    assert run(store.load_memory_revisions(principal_id="owner", memory_id=first.memory_id)) == (first,)
    disputed = run(store.set_memory_state(principal_id="owner", memory_id=first.memory_id, state="disputed"))
    assert disputed.metadata.evidence[0].conversation_id == "first"
    linked_id, = disputed.related_memory_ids
    linked = run(store.set_memory_state(principal_id="owner", memory_id=linked_id, state="disputed"))
    assert linked.content == negative
    assert linked.metadata.evidence[0].conversation_id == "second"
    assert linked.related_memory_ids == (first.memory_id,)


def test_forgotten_memory_sources_remain_in_history_but_leave_inference(tmp_path):
    database_path = tmp_path / "forgotten.sqlite3"
    store = SqliteLilaStore(database_path, KEY)
    for owner in ("owner", "other"):
        run(store.append_turn(
            principal_id=owner, conversation_id="shared",
            user_message="Remember that the lantern is cobalt glass.",
            assistant_message="I will remember cobalt glass.",
        ))
        run(store.append_turn(
            principal_id=owner, conversation_id="shared",
            user_message="We are preparing an inspection.", assistant_message="Understood.",
        ))
    memory, = run(store.search_relevant_memories(principal_id="owner", query="cobalt", limit=8))
    assert run(store.delete_memory(principal_id="owner", memory_id=memory.memory_id))
    reopened = SqliteLilaStore(database_path, KEY)
    context = run(reopened.load_recent_messages(principal_id="owner", conversation_id="shared", limit=20))
    assert [message.content for message in context] == ["We are preparing an inspection.", "Understood."]
    visible_history, _ = run(reopened.load_conversation_page(principal_id="owner", conversation_id="shared"))
    assert len(visible_history) == 4
    assert "cobalt glass" in visible_history[0].content
    assert len(run(reopened.load_recent_messages(principal_id="other", conversation_id="shared", limit=20))) == 4
    for query in ("cobalt glass", "lantern"):
        assert not run(reopened.search_relevant_memories(principal_id="owner", query=query, limit=8))
        other_memory, = run(reopened.search_relevant_memories(principal_id="other", query=query, limit=8))
        assert "cobalt glass" in other_memory.content


def test_lexical_ties_prefer_exact_phrase_then_importance_and_confidence(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    for memory_id, content, importance, confidence in (
        ("confirmed", "Amber valve spare", 0.9, 1.0),
        ("uncertain", "Amber valve cabinet", 0.9, 0.4),
        ("low-importance", "Amber valve inventory", 0.3, 1.0),
        ("fragmented", "Amber spare valve", 1.0, 1.0),
    ):
        run(store.save_memory(
            principal_id="owner",
            memory=MemorySnippet(
                memory_id=memory_id, content=content,
                metadata={
                    "kind": "observation", "subject": "valve", "observed_at_ms": 1,
                    "importance": importance, "confidence": confidence,
                },
            ),
        ))
    matches = run(store.search_relevant_memories(principal_id="owner", query="Amber valve?", limit=8))
    assert [item.memory_id for item in matches] == [
        "confirmed", "uncertain", "low-importance", "fragmented",
    ]


def test_memory_corrections_preserve_owner_scoped_revisions(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    original = MemorySnippet(memory_id="base", content="Nebula station in the north")
    corrected = MemorySnippet(memory_id="base", content="Nebula station in the south")
    run(store.save_memory(principal_id="owner", memory=original))
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("DROP TABLE lila_memory_source_exclusions")
        connection.execute("DROP TABLE lila_memory_exclusions")
        connection.execute("DROP TABLE lila_memory_jobs")
        connection.execute("DROP TABLE lila_memory_revisions")
        connection.execute("PRAGMA user_version=7")
    store = SqliteLilaStore(path, KEY)
    for memory in (corrected, corrected):
        run(store.save_memory(principal_id="owner", memory=memory))

    reopened = SqliteLilaStore(path, KEY)
    assert run(reopened.load_memory_revisions(principal_id="owner", memory_id="base")) == (original,)
    assert run(reopened.load_memory_revisions(principal_id="other", memory_id="base")) == ()
    assert run(reopened.search_relevant_memories(
        principal_id="owner", query="north", limit=1
    )) == ()
    assert run(reopened.delete_memory(principal_id="owner", memory_id="base"))
    assert run(reopened.load_memory_revisions(principal_id="owner", memory_id="base")) == ()


def test_memory_metadata_round_trips_in_encrypted_store(tmp_path):
    path = tmp_path / "lila.sqlite3"
    memory = MemorySnippet(
        memory_id="pref-1",
        content="Prefers observatories",
        metadata={
            "kind": "preference",
            "subject": "private astronomy preference",
            "observed_at_ms": 1000,
            "confidence": 0.9,
            "evidence": [{"conversation_id": "private-conversation", "sequence": 1}],
        },
    )
    store = SqliteLilaStore(path, KEY)
    run(store.append_turn(
        principal_id="other-owner",
        conversation_id="private-conversation",
        user_message="I prefer telescopes",
        assistant_message="Understood",
    ))
    with pytest.raises(ValueError, match="Memory evidence"):
        run(store.save_memory(principal_id="owner", memory=memory))
    assert not run(store.search_relevant_memories(
        principal_id="owner", query="observatories", limit=1
    ))
    run(store.append_turn(
        principal_id="owner",
        conversation_id="private-conversation",
        user_message="I prefer observatories",
        assistant_message="Understood",
    ))
    run(store.save_memory(principal_id="owner", memory=memory))
    reopened = SqliteLilaStore(path, KEY)
    assert run(reopened.search_relevant_memories(
        principal_id="owner", query="observatories", limit=1
    )) == (memory,)
    for db_file in tmp_path.glob("lila.sqlite3*"):
        assert b"private astronomy preference" not in db_file.read_bytes()
        assert b"private-conversation" not in db_file.read_bytes()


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


def test_restore_applies_newer_memory_exclusions_without_changing_sources(tmp_path):
    database_path = tmp_path / "live.sqlite3"
    backup_path = tmp_path / "backups" / "before-deletion.sqlite3"
    restore_path = backup_path.parent / "restored.sqlite3"
    store = SqliteLilaStore(database_path, KEY)
    run(store.append_turn(
        principal_id="owner", conversation_id="old-chat",
        user_message="I prefer observatories.", assistant_message="Understood.",
    ))
    memory, = run(store.search_relevant_memories(principal_id="owner", query="observatories", limit=8))
    run(store.save_memory(
        principal_id="other", memory=MemorySnippet(memory_id=memory.memory_id, content=memory.content),
    ))
    run(store.append_turn(
        principal_id="owner", conversation_id="queued-in-backup",
        user_message="I prefer observatories.", assistant_message="Understood.",
    ))
    run(store.backup_to(backup_path))
    snapshot_bytes = backup_path.read_bytes()
    assert run(store.delete_memory(principal_id="owner", memory_id=memory.memory_id))
    run(store.append_turn(
        principal_id="owner", conversation_id="new-chat",
        user_message="I prefer observatories.", assistant_message="Understood.",
    ))

    snapshot = SqliteLilaStore(backup_path, KEY)
    snapshot.stage_restore(restore_path, exclusions_from=database_path)
    assert backup_path.read_bytes() == snapshot_bytes
    recovered = SqliteLilaStore(restore_path, KEY)
    assert not run(recovered.load_recent_messages(
        principal_id="owner", conversation_id="queued-in-backup", limit=1
    ))
    assert not run(recovered.search_relevant_memories(principal_id="owner", query="observatories", limit=8))
    assert len(run(recovered.search_relevant_memories(principal_id="other", query="observatories", limit=8))) == 1
    for chat in ("old-chat", "queued-in-backup"):
        assert not run(recovered.load_recent_messages(principal_id="owner", conversation_id=chat, limit=2))
        history, _ = run(recovered.load_conversation_page(principal_id="owner", conversation_id=chat))
        assert history[0].content == "I prefer observatories."


def test_database_uses_wal_and_private_file_mode(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaStore(path, KEY)
    run(store.initialize())
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    database = sqlite3.connect(path)
    assert database.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert database.execute("PRAGMA synchronous").fetchone()[0] == 2
    database.close()


def test_online_backup_can_be_reopened_with_history_and_memory_intact(tmp_path):
    database_path = tmp_path / "lila.sqlite3"
    backup_path = tmp_path / "backups" / "lila-2026-12-04.sqlite3"
    store = SqliteLilaStore(database_path, KEY)
    run(store.append_turn(
        principal_id="backup-owner",
        conversation_id="backup-conversation",
        user_message="message before backup",
        assistant_message="response before backup",
    ))
    run(store.save_memory(
        principal_id="backup-owner",
        memory=MemorySnippet(memory_id="backup-memory", content="superseded memory"),
    ))
    run(store.save_memory(
        principal_id="backup-owner",
        memory=MemorySnippet(memory_id="backup-memory", content="memory before backup"),
    ))

    run(store.backup_to(backup_path))

    restore_path = backup_path.parent / "restored.sqlite3"
    assert SqliteLilaStore(backup_path, KEY).stage_restore(restore_path) == SqliteLilaStore._SCHEMA_VERSION
    restored = SqliteLilaStore(restore_path, KEY)
    assert [item.content for item in run(restored.load_recent_messages(
        principal_id="backup-owner", conversation_id="backup-conversation", limit=10
    ))] == ["message before backup", "response before backup"]
    assert run(restored.search_relevant_memories(
        principal_id="backup-owner", query="memory before", limit=5
    ))[0].content == "memory before backup"
    assert run(restored.load_memory_revisions(
        principal_id="backup-owner", memory_id="backup-memory"
    )) == (MemorySnippet(memory_id="backup-memory", content="superseded memory"),)


def backup_test_provider():
    return {
        "provider_id": "backup-local", "provider_type": "local",
        "base_url": "http://127.0.0.1:1234/v1", "model_id": "local-model",
        "api_key": "backup-test-credential", "timeout_seconds": 30,
        "capabilities": ["chat"], "enabled": True,
    }


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("lila_messages", "ciphertext"),
        ("lila_memories", "ciphertext"),
        ("lila_turn_requests", "response_ciphertext"),
        ("lila_providers", "ciphertext"),
        ("lila_conversation_models", "ciphertext"),
        ("lila_meta", "key_check"),
    ],
)
def test_online_backup_refuses_corrupt_authenticated_data(tmp_path, table, column):
    database_path = tmp_path / "lila.sqlite3"
    backup_path = tmp_path / "backups" / "snapshot.sqlite3"
    store = SqliteLilaStore(database_path, KEY)
    owner = {"principal_id": "backup-owner"}
    turn = {
        **owner, "conversation_id": "backup-chat",
        "idempotency_key": "00000000-0000-4000-8000-000000000154",
        "user_message": "message before backup",
    }
    assert run(store.reserve_idempotent_turn(**turn)) is None
    response = CoreTurnResponse(conversation_id="backup-chat", text="response before backup")
    run(store.complete_idempotent_turn(**turn, assistant_message=response.text, response=response))
    run(store.save_memory(**owner, memory=MemorySnippet(memory_id="fact", content="memory before backup")))
    run(store.save_provider(
        **owner, provider=backup_test_provider(), create_only=True,
    ))
    run(store.set_conversation_model(
        **owner, conversation_id="backup-chat", provider_id="backup-local", model_id="local-model",
    ))

    # A same-length change preserves the SQLite page and column constraints.
    with closing(sqlite3.connect(database_path)) as database:
        original = database.execute(f"SELECT {column} FROM {table} LIMIT 1").fetchone()[0]
        damaged = original[:-1] + bytes([original[-1] ^ 1])
        database.execute(f"UPDATE {table} SET {column}=? WHERE {column}=?", (damaged, original))
        database.commit()
        assert database.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    with pytest.raises(LilaStoreIntegrityError, match="Lila backup"):
        run(store.backup_to(backup_path))

    assert not backup_path.exists()
    assert list(backup_path.parent.iterdir()) == []


def test_online_backup_never_overwrites_an_existing_destination(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", KEY)
    run(store.initialize())
    backup_path = tmp_path / "existing-backup.sqlite3"
    backup_path.write_bytes(b"preserve existing file")

    with pytest.raises(FileExistsError):
        run(store.backup_to(backup_path))

    assert backup_path.read_bytes() == b"preserve existing file"


def test_verify_backup_is_read_only_for_a_legacy_snapshot(tmp_path):
    source = SqliteLilaStore(tmp_path / "source.sqlite3", KEY)
    backup_path = tmp_path / "backups" / "legacy & snapshot.sqlite3"
    run(source.append_turn(
        principal_id="owner", conversation_id="chat",
        user_message="legacy question", assistant_message="legacy response",
    ))
    run(source.backup_to(backup_path))
    with closing(sqlite3.connect(backup_path)) as database:
        for table in ("lila_conversation_models", "lila_providers", "lila_turn_metadata", "lila_turn_requests"):
            database.execute(f"DROP TABLE {table}")
        database.execute("PRAGMA user_version=2")
        database.commit()

    before = backup_path.read_bytes()
    assert SqliteLilaStore(backup_path, KEY).verify_backup() == 2
    assert backup_path.read_bytes() == before
    assert list(backup_path.parent.iterdir()) == [backup_path]

    legacy_copy = backup_path.parent / "legacy-copy.sqlite3"
    assert SqliteLilaStore(backup_path, KEY).backup_existing_to(legacy_copy) == 2
    assert SqliteLilaStore(legacy_copy, KEY).verify_backup() == 2
    assert backup_path.read_bytes() == before

    restore_path = backup_path.parent / "restored.sqlite3"
    assert SqliteLilaStore(backup_path, KEY).stage_restore(restore_path) == 2
    assert backup_path.read_bytes() == before
    recovered = SqliteLilaStore(restore_path, KEY)
    history = run(recovered.load_recent_messages(
        principal_id="owner", conversation_id="chat", limit=10,
    ))
    assert [message.content for message in history] == ["legacy question", "legacy response"]
    assert run(recovered.agent_recovery_generation()) is not None
    assert SqliteLilaStore(restore_path, KEY).verify_backup() == SqliteLilaStore._SCHEMA_VERSION
    assert backup_path.read_bytes() == before


def test_verify_backup_refuses_sidecars_and_never_creates_missing_paths(tmp_path):
    missing = tmp_path / "missing" / "snapshot.sqlite3"
    with pytest.raises(FileNotFoundError):
        SqliteLilaStore(missing, KEY).verify_backup()
    assert not missing.parent.exists()

    source = SqliteLilaStore(tmp_path / "source.sqlite3", KEY)
    backup_path = tmp_path / "backups" / "snapshot.sqlite3"
    run(source.backup_to(backup_path))
    wal = backup_path.with_name(backup_path.name + "-wal")
    wal.write_bytes(b"fixture sidecar")
    with pytest.raises(LilaStoreIntegrityError, match="sidecar"):
        SqliteLilaStore(backup_path, KEY).verify_backup()
    destination = backup_path.parent / "restored.sqlite3"
    with pytest.raises(LilaStoreIntegrityError, match="sidecar"):
        SqliteLilaStore(backup_path, KEY).stage_restore(destination)
    assert not destination.exists()
    assert wal.read_bytes() == b"fixture sidecar"


def test_verify_backup_rejects_missing_table_for_claimed_schema(tmp_path):
    source = SqliteLilaStore(tmp_path / "source.sqlite3", KEY)
    backup_path = tmp_path / "backups" / "snapshot.sqlite3"
    run(source.append_turn(
        principal_id="owner", conversation_id="chat",
        user_message="question", assistant_message="response", model_id="saved-model",
    ))
    run(source.backup_to(backup_path))
    with closing(sqlite3.connect(backup_path)) as database:
        database.execute("DROP TABLE lila_turn_metadata")
        database.commit()
        assert database.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    with pytest.raises(LilaStoreIntegrityError, match="Lila backup failed authenticated data validation"):
        SqliteLilaStore(backup_path, KEY).verify_backup()


def test_create_backup_command_copies_committed_wal_without_overwriting(tmp_path):
    source_path = tmp_path / "source.sqlite3"
    backup_path = tmp_path / "backups" / "snapshot.sqlite3"
    secret_path = tmp_path / "fixture-storage-key"
    secret_path.write_text(KEY.hex() + "\n", encoding="ascii")
    env = os.environ.copy()
    env.pop("LILA_STORAGE_ENCRYPTION_KEY", None)
    env["LILA_STORAGE_ENCRYPTION_KEY_FILE"] = str(secret_path)
    module = [sys.executable, "-B", "-m", "galaxy_backend.lila_core.create_backup"]
    backend = Path(__file__).resolve().parents[1]

    def create(source):
        return subprocess.run(
            module + [str(source), str(backup_path)], cwd=backend, env=env,
            capture_output=True, text=True, timeout=15,
        )

    missing = create(source_path)
    assert missing.returncode == 1
    assert "Could not access" in missing.stderr
    assert not source_path.exists()
    assert not backup_path.parent.exists()

    store = SqliteLilaStore(source_path, KEY)
    run(store.initialize())
    with closing(sqlite3.connect(source_path)) as writer:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("BEGIN")
        assert writer.execute("SELECT COUNT(*) FROM lila_messages").fetchone() == (0,)
        original = source_path.read_bytes()
        run(store.append_turn(
            principal_id="owner", conversation_id="chat",
            user_message="live WAL question", assistant_message="live WAL reply",
        ))
        assert source_path.with_name(source_path.name + "-wal").stat().st_size > 32
        assert source_path.read_bytes() == original

        rejected_key = bytes(32).hex()
        secret_path.write_text(rejected_key + "\n", encoding="ascii")
        rejected = create(source_path)
        assert rejected.returncode == 1
        assert "failed authenticated data validation" in rejected.stderr
        assert rejected_key not in rejected.stdout + rejected.stderr
        assert not list(backup_path.parent.iterdir())
        assert source_path.read_bytes() == original

        secret_path.write_text(KEY.hex() + "\n", encoding="ascii")
        success = create(source_path)
        assert success.returncode == 0, success.stderr
        assert "Lila backup created" in success.stdout
        assert KEY.hex() not in success.stdout + success.stderr
        assert source_path.read_bytes() == original

        published = backup_path.read_bytes()
        existing = create(source_path)
        assert existing.returncode == 1
        assert "destination already exists" in existing.stderr
        assert backup_path.read_bytes() == published
    assert list(backup_path.parent.iterdir()) == [backup_path]
    verified = SqliteLilaStore(backup_path, KEY)
    assert verified.verify_backup() == SqliteLilaStore._SCHEMA_VERSION
    restored_path = backup_path.parent / "restored.sqlite3"
    verified.stage_restore(restored_path)
    history = run(SqliteLilaStore(restored_path, KEY).load_recent_messages(
        principal_id="owner", conversation_id="chat", limit=10,
    ))
    assert [message.content for message in history] == ["live WAL question", "live WAL reply"]


def test_verify_backup_command_reads_mounted_key_and_rejects_mismatch(tmp_path):
    source = SqliteLilaStore(tmp_path / "source.sqlite3", KEY)
    backup_path = tmp_path / "backups" / "snapshot.sqlite3"
    run(source.backup_to(backup_path))
    secret_path = tmp_path / "fixture-storage-key"
    env = os.environ.copy()
    env.pop("LILA_STORAGE_ENCRYPTION_KEY", None)
    env["LILA_STORAGE_ENCRYPTION_KEY_FILE"] = str(secret_path)
    module = [sys.executable, "-B", "-m", "galaxy_backend.lila_core.verify_backup", str(backup_path)]
    backend = Path(__file__).resolve().parents[1]

    secret_path.write_text(KEY.hex() + "\n", encoding="ascii")
    success = subprocess.run(module, cwd=backend, env=env, capture_output=True, text=True, timeout=15)
    assert success.returncode == 0, success.stderr
    assert "Lila backup verified" in success.stdout
    assert KEY.hex() not in success.stdout + success.stderr

    restore_path = backup_path.parent / "restored.sqlite3"
    restore_args = ["--restore-to", str(restore_path)]
    before = backup_path.read_bytes()
    staged = subprocess.run(
        module + restore_args, cwd=backend, env=env, capture_output=True, text=True, timeout=15,
    )
    assert staged.returncode == 0, staged.stderr
    assert "Lila restore copy prepared" in staged.stdout
    assert KEY.hex() not in staged.stdout + staged.stderr
    assert backup_path.read_bytes() == before
    restored = SqliteLilaStore(restore_path, KEY)
    assert restored.verify_backup() == SqliteLilaStore._SCHEMA_VERSION
    assert run(restored.agent_recovery_generation()) is not None

    existing = subprocess.run(
        module + restore_args, cwd=backend, env=env, capture_output=True, text=True, timeout=15,
    )
    assert existing.returncode == 1
    assert "destination already exists" in existing.stderr

    wrong_key = bytes(32).hex()
    secret_path.write_text(wrong_key + "\n", encoding="ascii")
    rejected = subprocess.run(module, cwd=backend, env=env, capture_output=True, text=True, timeout=15)
    assert rejected.returncode == 1
    assert "Lila backup failed authenticated data validation" in rejected.stderr
    assert wrong_key not in rejected.stdout + rejected.stderr
    assert set(backup_path.parent.iterdir()) == {backup_path, restore_path}


@pytest.mark.parametrize("conflict", ["database", "-wal", "-shm", "-journal"])
def test_stage_restore_preserves_existing_destination_and_sidecars(tmp_path, conflict):
    source = SqliteLilaStore(tmp_path / "source.sqlite3", KEY)
    restore_dir = tmp_path / "recovery"
    backup_path = restore_dir / "backup.sqlite3"
    run(source.backup_to(backup_path))
    destination = restore_dir / "restored.sqlite3"
    existing = destination if conflict == "database" else restore_dir / (destination.name + conflict)
    existing.write_bytes(b"existing file")

    with pytest.raises(FileExistsError, match="destination"):
        SqliteLilaStore(backup_path, KEY).stage_restore(destination)

    assert existing.read_bytes() == b"existing file"
    assert set(restore_dir.iterdir()) == {backup_path, existing}


def test_stage_restore_removes_copy_after_authentication_failure(tmp_path):
    source = SqliteLilaStore(tmp_path / "source.sqlite3", KEY)
    backup_path = tmp_path / "backups" / "snapshot.sqlite3"
    run(source.backup_to(backup_path))
    original = backup_path.read_bytes()
    destination = backup_path.parent / "restored.sqlite3"

    with pytest.raises(LilaStoreIntegrityError, match="authenticated data validation"):
        SqliteLilaStore(backup_path, bytes(32)).stage_restore(destination)

    assert backup_path.read_bytes() == original
    assert list(backup_path.parent.iterdir()) == [backup_path]


def test_windows_database_directory_privacy_uses_acl_validation(tmp_path, monkeypatch):
    checked = []
    monkeypatch.setattr(sqlite_store_module, "_is_windows_platform", lambda: True)
    monkeypatch.setattr(
        sqlite_store_module,
        "_windows_acl_is_private",
        lambda path: checked.append(path) or True,
    )

    sqlite_store_module._check_private_directory(tmp_path)

    assert checked == [tmp_path]


def test_windows_database_directory_rejects_broad_acl(tmp_path, monkeypatch):
    monkeypatch.setattr(sqlite_store_module, "_is_windows_platform", lambda: True)
    monkeypatch.setattr(sqlite_store_module, "_windows_acl_is_private", lambda path: False)

    with pytest.raises(RuntimeError, match="private to the service account"):
        sqlite_store_module._check_private_directory(tmp_path)


def test_windows_acl_accepts_only_owner_and_trusted_os_principals():
    owner_sid = "S-1-5-21-100-200-300-1001"

    assert sqlite_store_module._sid_is_private(owner_sid, owner_sid)
    assert sqlite_store_module._sid_is_private("S-1-5-18", owner_sid)
    assert sqlite_store_module._sid_is_private("S-1-3-0", owner_sid)
    assert sqlite_store_module._sid_is_private(owner_sid, "S-1-5-32-544", owner_sid)
    assert not sqlite_store_module._sid_is_private("S-1-15-2-123-456", owner_sid)
    assert not sqlite_store_module._sid_is_private("S-1-15-3-1", owner_sid)
    assert not sqlite_store_module._sid_is_private("S-1-5-11", owner_sid)
    assert not sqlite_store_module._sid_is_private("S-1-5-21-100-200-300-513", owner_sid)


@pytest.mark.skipif(os.name != "nt", reason="requires the Windows ACL API")
def test_windows_live_acl_backup_restore(tmp_path, monkeypatch):
    private_path = tmp_path / "private-lila"
    private_path.mkdir()
    acl_script = r"""
$ErrorActionPreference = 'Stop'
$acl = Get-Acl -LiteralPath $env:LILA_ACL_TEST_PATH
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
$acl.SetOwner($user)
$acl.SetAccessRuleProtection($true, $false)
foreach ($rule in @($acl.Access)) { [void]$acl.RemoveAccessRuleSpecific($rule) }
$inheritance = [System.Security.AccessControl.InheritanceFlags]::ContainerInherit -bor [System.Security.AccessControl.InheritanceFlags]::ObjectInherit
$trusted = @($user, [System.Security.Principal.SecurityIdentifier]::new('S-1-5-18'), [System.Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))
if ($env:LILA_ACL_TEST_BROAD -eq '1') { $trusted += [System.Security.Principal.SecurityIdentifier]::new('S-1-5-11') }
foreach ($sid in $trusted) {
    $rule = [System.Security.AccessControl.FileSystemAccessRule]::new($sid, [System.Security.AccessControl.FileSystemRights]::FullControl, $inheritance, [System.Security.AccessControl.PropagationFlags]::None, [System.Security.AccessControl.AccessControlType]::Allow)
    [void]$acl.AddAccessRule($rule)
}
Set-Acl -LiteralPath $env:LILA_ACL_TEST_PATH -AclObject $acl
(Get-Acl -LiteralPath $env:LILA_ACL_TEST_PATH | Select-Object Owner, Sddl | ConvertTo-Json -Compress)
"""

    def set_acl(path, *, broad=False):
        environment = os.environ.copy()
        environment["LILA_ACL_TEST_PATH"] = str(path)
        environment["LILA_ACL_TEST_BROAD"] = "1" if broad else "0"
        result = subprocess.run(
            ["pwsh.exe", "-NoProfile", "-NonInteractive", "-Command", acl_script],
            capture_output=True,
            text=True,
            env=environment,
        )
        if result.returncode:
            pytest.fail(f"PowerShell ACL setup failed: {result.stderr.strip()}")
        return result.stdout.strip()

    private_acl = set_acl(private_path)
    assert sqlite_store_module._windows_acl_is_private(private_path), private_acl
    with monkeypatch.context() as patch:
        # A different Core account must not trust a directory owned by this user.
        patch.setattr(
            sqlite_store_module, "_windows_process_user_sid", lambda convert: "S-1-5-19"
        )
        assert not sqlite_store_module._windows_acl_is_private(private_path)

    store = SqliteLilaStore(private_path / "lila.sqlite3", KEY)
    run(store.append_turn(
        principal_id="windows-backup-owner",
        conversation_id="windows-backup-chat",
        user_message="history survives a Windows backup",
        assistant_message="restored from the protected snapshot",
    ))
    idempotency_key = "00000000-0000-4000-8000-000000000151"
    assert run(store.reserve_idempotent_turn(
        principal_id="windows-backup-owner",
        conversation_id="windows-replay-chat",
        idempotency_key=idempotency_key,
        user_message="replay survives restore",
    )) is None
    replay_response = CoreTurnResponse(
        conversation_id="windows-replay-chat",
        text="same durable response after restore",
        provider_id="local-ollama",
        model_id="qwen-local",
    )
    run(store.complete_idempotent_turn(
        principal_id="windows-backup-owner",
        conversation_id="windows-replay-chat",
        idempotency_key=idempotency_key,
        user_message="replay survives restore",
        assistant_message=replay_response.text,
        response=replay_response,
    ))
    provider = backup_test_provider()
    run(store.save_provider(
        principal_id="windows-backup-owner", provider=provider, create_only=True,
    ))
    run(store.set_conversation_model(
        principal_id="windows-backup-owner", conversation_id="windows-backup-chat",
        provider_id=provider["provider_id"], model_id=provider["model_id"],
    ))
    backup_path = private_path / "backups" / "lila.sqlite3"
    with closing(sqlite3.connect(private_path / "lila.sqlite3")) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM lila_memories").fetchone()
        run(store.save_memory(
            principal_id="windows-backup-owner",
            memory=MemorySnippet(memory_id="windows-backup-memory", content="memory survives restore"),
        ))
        assert (private_path / "lila.sqlite3-wal").stat().st_size > 32
        run(store.backup_to(backup_path))
    assert sqlite_store_module._windows_acl_is_private(private_path / "lila.sqlite3")
    assert sqlite_store_module._windows_acl_is_private(backup_path.parent)
    assert sqlite_store_module._windows_acl_is_private(backup_path)
    backup_uri = backup_path.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(backup_uri, uri=True)) as backup:
        assert backup.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert SqliteLilaStore(backup_path, KEY).verify_backup() == SqliteLilaStore._SCHEMA_VERSION

    restore_dir = private_path / "restore"
    restore_dir.mkdir()
    restored_path = restore_dir / "lila.sqlite3"
    assert (
        SqliteLilaStore(backup_path, KEY).stage_restore(restored_path) == SqliteLilaStore._SCHEMA_VERSION
    )
    assert sqlite_store_module._windows_acl_is_private(restored_path)
    with pytest.raises(LilaStoreIntegrityError):
        run(SqliteLilaStore(restored_path, bytes(32)).initialize())
    restored = SqliteLilaStore(restored_path, KEY)
    assert [item.content for item in run(restored.load_recent_messages(
        principal_id="windows-backup-owner", conversation_id="windows-backup-chat", limit=10
    ))] == ["history survives a Windows backup", "restored from the protected snapshot"]
    assert run(restored.search_relevant_memories(
        principal_id="windows-backup-owner", query="survives restore", limit=5
    ))[0].content == "memory survives restore"
    assert run(restored.reserve_idempotent_turn(
        principal_id="windows-backup-owner",
        conversation_id="windows-replay-chat",
        idempotency_key=idempotency_key,
        user_message="replay survives restore",
    )) == replay_response
    recovered_provider = run(restored.get_provider(
        principal_id="windows-backup-owner", provider_id=provider["provider_id"],
    ))
    assert recovered_provider["api_key"] == provider["api_key"]
    assert run(restored.get_conversation_model(
        principal_id="windows-backup-owner", conversation_id="windows-backup-chat",
    )) == {"provider_id": provider["provider_id"], "model_id": provider["model_id"]}

    broad_path = tmp_path / "broad-lila"
    broad_path.mkdir()
    set_acl(broad_path, broad=True)
    assert not sqlite_store_module._windows_acl_is_private(broad_path)
    with pytest.raises(RuntimeError, match="private to the service account"):
        sqlite_store_module._check_private_directory(broad_path)
    with pytest.raises(RuntimeError, match="private to the service account"):
        run(store.backup_to(broad_path / "blocked.sqlite3"))
    with pytest.raises(RuntimeError, match="private to the service account"):
        SqliteLilaStore(backup_path, KEY).stage_restore(broad_path / "blocked.sqlite3")
    assert not list(broad_path.iterdir())
    broad_copy = broad_path / "readable-but-not-private.sqlite3"
    shutil.copyfile(backup_path, broad_copy)
    with pytest.raises(RuntimeError, match="private to the service account"):
        SqliteLilaStore(broad_copy, KEY).verify_backup()
    with pytest.raises(FileExistsError):
        run(store.backup_to(backup_path))
    assert sorted(path.name for path in backup_path.parent.iterdir()) == [backup_path.name]

    # Changing the source directory ACL after initialization must also block backup.
    subprocess.run(
        ["icacls.exe", str(private_path), "/grant", "*S-1-5-11:(RX)"],
        check=True, capture_output=True, timeout=15,
    )
    with pytest.raises(RuntimeError, match="private to the service account"):
        run(store.backup_to(tmp_path / "blocked-backups" / "blocked.sqlite3"))
    assert not (tmp_path / "blocked-backups").exists()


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
    assert database.execute("PRAGMA user_version").fetchone()[0] == SqliteLilaStore._SCHEMA_VERSION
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
    )
    run(store.complete_idempotent_turn(
        principal_id="owner-a",
        conversation_id="chat",
        idempotency_key=key,
        user_message="private idempotent user message",
        assistant_message=response.text,
        response=response,
    ))

    replay = run(store.reserve_idempotent_turn(
        principal_id="owner-a",
        conversation_id="chat",
        idempotency_key=key,
        user_message="private idempotent user message",
    ))
    assert replay == response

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


def test_reopens_legacy_idempotency_rows_created_before_model_selection(tmp_path, monkeypatch):
    database = tmp_path / "legacy-turns.sqlite3"
    old_store = SqliteLilaStore(database, KEY)
    material = old_store._idempotency_material

    def legacy_material(
        principal_id, conversation_id, idempotency_key, user_message, model_id=None, report_review_id=None,
        lesson_scope=None, expected_route=None,
    ):
        assert model_id is None and report_review_id is None and lesson_scope is None
        assert expected_route is None
        owner, conversation, request, _ = material(
            principal_id, conversation_id, idempotency_key, user_message
        )
        # Reproduce the on-disk digest from the schema v3/v4 writer before
        # model selection. Keep the actual encryption and SQL commit paths.
        signed = "\0".join(("lila-idempotency-request-v1", owner, conversation, user_message))
        digest = hmac.new(old_store._index_key, signed.encode("utf-8"), hashlib.sha256).hexdigest()
        return owner, conversation, request, digest

    turn = {
        "principal_id": "legacy-owner",
        "conversation_id": "legacy-turns",
        "idempotency_key": "00000000-0000-4000-8000-000000000126",
        "user_message": "Запрос до обновления",
    }
    pending = {**turn, "idempotency_key": "00000000-0000-4000-8000-000000000127"}
    response = CoreTurnResponse(
        conversation_id=turn["conversation_id"],
        text="Сохранённый ответ",
        provider_id="test-local",
        model_id="old-default",
    )
    with monkeypatch.context() as patch:
        patch.setattr(old_store, "_idempotency_material", legacy_material)
        assert run(old_store.reserve_idempotent_turn(**turn)) is None
        assert run(old_store.reserve_idempotent_turn(**pending)) is None
        run(old_store.complete_idempotent_turn(
            **turn, assistant_message=response.text, response=response,
        ))

    reopened = SqliteLilaStore(database, KEY)
    assert run(reopened.reserve_idempotent_turn(**turn)) == response
    with pytest.raises(IdempotentTurnInProgress):
        run(reopened.reserve_idempotent_turn(**pending))
    with pytest.raises(IdempotencyKeyConflict):
        run(reopened.reserve_idempotent_turn(**turn, model_id="old-default"))
    with pytest.raises(IdempotencyKeyConflict):
        run(reopened.reserve_idempotent_turn(**{**turn, "user_message": "Другой запрос"}))

    explicit = {
        **turn,
        "idempotency_key": "00000000-0000-4000-8000-000000000128",
        "user_message": "explicit selection",
    }
    assert run(reopened.reserve_idempotent_turn(**explicit, model_id="model-a")) is None
    with pytest.raises(IdempotencyKeyConflict):
        run(reopened.reserve_idempotent_turn(**{**explicit, "user_message": "explicit selection\0model-a"}))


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
    assert database.execute("PRAGMA user_version").fetchone()[0] == SqliteLilaStore._SCHEMA_VERSION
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
    assert database.execute("PRAGMA user_version").fetchone()[0] == SqliteLilaStore._SCHEMA_VERSION
    database.close()


def test_online_backup_refuses_a_dangling_symlink_destination(tmp_path):
    if os.name == "nt":
        pytest.skip("POSIX dangling-symlink semantics are platform-specific")

    store = SqliteLilaStore(tmp_path / "source.sqlite3", KEY)
    run(store.initialize())

    backup_path = tmp_path / "backup.sqlite3"
    missing_target = tmp_path / "not-created.sqlite3"
    backup_path.symlink_to(missing_target)

    with pytest.raises(FileExistsError):
        run(store.backup_to(backup_path))

    assert backup_path.is_symlink()
    assert os.readlink(backup_path) == str(missing_target)
    assert not missing_target.exists()
    assert not list(tmp_path.glob(".backup.sqlite3.*.backup.tmp"))


def test_character_profile_is_encrypted_owner_scoped_and_survives_recovery(tmp_path):
    path = tmp_path / "live.sqlite3"
    snapshot = tmp_path / "backup.sqlite3"
    recovered = tmp_path / "restored.sqlite3"
    profile = LilaCharacterProfile(display_name="Private character name", tone="warm")
    store = SqliteLilaStore(path, KEY)

    async def scenario():
        await store.append_turn(
            principal_id="owner", conversation_id="before-profile",
            user_message="Before migration", assistant_message="Preserved",
        )
        with closing(sqlite3.connect(path)) as database:
            database.execute("DROP TABLE lila_character_profiles")
            database.execute("PRAGMA user_version=6")
        upgraded = SqliteLilaStore(path, KEY)
        await upgraded.save_character_profile(principal_id="owner", profile=profile)
        assert await upgraded.get_character_profile(principal_id="other") == LilaCharacterProfile()
        await upgraded.backup_to(snapshot)
        SqliteLilaStore(snapshot, KEY).stage_restore(recovered)
        restored = SqliteLilaStore(recovered, KEY)
        assert await restored.get_character_profile(principal_id="owner") == profile
        messages = await restored.load_recent_messages(
            principal_id="owner", conversation_id="before-profile", limit=2,
        )
        assert [message.content for message in messages] == ["Before migration", "Preserved"]

    asyncio.run(scenario())
    assert b"Private character name" not in snapshot.read_bytes()
