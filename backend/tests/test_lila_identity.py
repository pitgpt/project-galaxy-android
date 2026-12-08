import asyncio
import json
import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest

from galaxy_backend.lila_core.contracts import LilaCharacterProfile
from galaxy_backend.lila_core.context import AssembledContext
from galaxy_backend.lila_core.identity import IdentityAttributes, IdentityRevision, IdentityVersionConflict
from galaxy_backend.lila_core.memory import ConversationMessage
from galaxy_backend.lila_core.sqlite_store import LilaStoreIntegrityError, SqliteLilaStore


KEY = b"i" * 32


@pytest.mark.asyncio
async def test_identity_survives_restart_and_owner_isolation(tmp_path):
    database = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(database, KEY)
    original = await store.get_identity("owner")
    reopened = SqliteLilaStore(database, KEY)
    assert await reopened.get_identity("owner") == original
    assert (await reopened.get_identity("other")).identity_id != original.identity_id


@pytest.mark.asyncio
async def test_store_preserves_legacy_profile_and_history_on_identity_migration(tmp_path):
    database = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(database, KEY)
    profile = LilaCharacterProfile(display_name="Private original", tone="warm")
    await store.save_character_profile(principal_id="owner", profile=profile)
    await store.append_turn(
        principal_id="owner", conversation_id="old", user_message="Original user text",
        assistant_message="Original reply",
    )
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("DROP TABLE IF EXISTS lila_identity_revisions")
        connection.execute("PRAGMA user_version=15")
    migrated = SqliteLilaStore(database, KEY)
    assert (await migrated.get_identity("owner")).revision == 1
    assert await migrated.get_character_profile("owner") == profile
    messages = await migrated.load_recent_messages(principal_id="owner", conversation_id="old", limit=2)
    assert [message.content for message in messages] == ["Original user text", "Original reply"]


@pytest.mark.asyncio
async def test_identity_updates_compare_revisions_and_keep_auditable_history(tmp_path):
    database = tmp_path / "core.sqlite3"
    first_store = SqliteLilaStore(database, KEY)
    second_store = SqliteLilaStore(database, KEY)
    initial = await first_store.get_identity("owner")
    results = await asyncio.gather(*(
        store.update_identity(
            principal_id="owner",
            expected_revision=initial.revision,
            attributes=IdentityAttributes(characteristics=(name,)),
        )
        for store, name in ((first_store, "First trait"), (second_store, "Second trait"))
    ), return_exceptions=True)
    assert sum(isinstance(result, IdentityVersionConflict) for result in results) == 1
    updated = await first_store.get_identity("owner")
    assert updated.revision == 2
    assert updated.identity_id == initial.identity_id
    assert await second_store.get_identity("owner", revision=1) == initial


@pytest.mark.asyncio
async def test_backup_verifies_identity_records_and_reopens(tmp_path):
    database = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(database, KEY)
    original = await store.get_identity("owner")
    backup = tmp_path / "backup.sqlite3"
    await store.backup_to(backup)
    assert await SqliteLilaStore(backup, KEY).get_identity("owner") == original

    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("UPDATE lila_identity_revisions SET ciphertext=zeroblob(length(ciphertext))")
    with pytest.raises(LilaStoreIntegrityError):
        await store.get_identity("owner")
    with pytest.raises(LilaStoreIntegrityError):
        await store.backup_to(tmp_path / "corrupt.sqlite3")


def test_identity_context_prioritizes_relevant_fields_within_budget():
    relevant = "Обсерватория Меридиан"
    traits = ("Unrelated detail " + "x" * 170, relevant)
    budget = 700
    context = AssembledContext(
        conversation_id="separate-chat",
        messages=(ConversationMessage(role="user", content="Что такое Меридиан?"),),
        identity=IdentityRevision(
            identity_id=uuid4(), revision=2, recorded_at_ms=0, source="owner",
            attributes=IdentityAttributes(characteristics=traits),
        ),
        identity_context_tokens=budget,
    )
    messages = context.render_provider_messages(
        "Base prompt", permits_private_context=True, provider_id="test", model_id="test-model",
    )
    assert messages[1]["role"] == "user"
    reference = json.loads(messages[1]["content"].split("\n", 1)[1])
    assert reference["owner_approved_identity"]["characteristics"] == [relevant]
    added_bytes = len((messages[0]["content"] + messages[1]["content"]).encode("utf-8"))
    baseline = context.model_copy(update={"identity_context_tokens": 0}).render_provider_messages(
        "Base prompt", permits_private_context=True, provider_id="test", model_id="test-model",
    )
    assert len(baseline) == 2
    assert added_bytes - len(baseline[0]["content"].encode("utf-8")) <= budget
