"""Regression contract for profile-bearing v7 snapshots before a memory migration."""
import asyncio
import hashlib
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from galaxy_backend.lila_core.sqlite_store import LilaStoreIntegrityError, SqliteLilaStore
from galaxy_backend.main import create_app
from test_lila_core_api import FakeAuthenticator, FakeHttpClient, make_settings

KEY = b"v" * 32
FIXTURE = Path(__file__).with_name("fixtures") / "lila_pr154_schema_v7.sql"


def write_fixture(path):
    path.parent.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(FIXTURE.read_text(encoding="utf-8"))
        assert conn.execute("PRAGMA user_version").fetchone() == (7,)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def assert_owner_data(path):
    store = SqliteLilaStore(path, KEY)
    app = create_app(
        settings=make_settings(), authenticator=FakeAuthenticator(),
        http_client=FakeHttpClient(), lila_store=store,
    )
    with TestClient(app) as client:
        assert client.get("/v1/lila/character-profile").status_code == 401
        for owner, name, tone in (
            ("user-a", "Synthetic profile A", "warm"),
            ("user-b", "Synthetic profile B", "concise"),
        ):
            response = client.get(
                "/v1/lila/character-profile",
                headers={"Authorization": f"Bearer {owner}-token"},
            )
            assert response.status_code == 200
            assert response.json() == {"display_name": name, "tone": tone}

    async def verify_store():
        for owner, label in (("user-a", "alpha"), ("user-b", "beta")):
            hits = await store.search_relevant_memories(principal_id=owner, query="orchid", limit=10)
            assert [(hit.memory_id, hit.content) for hit in hits] == [("shared-id", f"orchid owner-{label}")]
            turns = await store.load_recent_messages(principal_id=owner, conversation_id="shared", limit=10)
            assert [turn.content for turn in turns] == [f"question {owner}", f"answer {owner}"]
    asyncio.run(verify_store())


def test_v7_snapshot_staged_reopened_and_backed_up_with_both_owners(tmp_path):
    source, staged, backup, restored = (tmp_path / name for name in ("source", "staged", "backup", "restored"))
    write_fixture(source)
    before = hashlib.sha256(source.read_bytes()).digest()

    assert SqliteLilaStore(source, KEY).stage_restore(staged) == 7
    assert_owner_data(staged)
    assert_owner_data(staged)  # Fresh store and app after reopening.
    asyncio.run(SqliteLilaStore(staged, KEY).backup_to(backup))
    current = SqliteLilaStore(backup, KEY).verify_backup()
    assert current == SqliteLilaStore._SCHEMA_VERSION
    assert SqliteLilaStore(backup, KEY).stage_restore(restored) == current
    assert_owner_data(restored)
    assert hashlib.sha256(source.read_bytes()).digest() == before


def test_v7_foreign_layout_is_not_silently_adopted(tmp_path):
    source = tmp_path / "foreign-v7"
    write_fixture(source)
    # #147's v7 does not include the owner profile table used by #154.
    with closing(sqlite3.connect(source)) as conn:
        conn.execute("DROP TABLE lila_character_profiles")
    with pytest.raises(LilaStoreIntegrityError, match="character profile table"):
        asyncio.run(SqliteLilaStore(source, KEY).initialize())
    with closing(sqlite3.connect(source)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (7,)
        assert conn.execute(
            "SELECT name FROM sqlite_master WHERE name='lila_character_profiles'"
        ).fetchone() is None


def test_v7_snapshot_with_corrupt_profile_cannot_be_restored(tmp_path):
    source, target = tmp_path / "corrupt-v7", tmp_path / "must-not-exist"
    write_fixture(source)
    with closing(sqlite3.connect(source)) as conn:
        with conn:
            conn.execute("UPDATE lila_character_profiles SET ciphertext=zeroblob(length(ciphertext))")
    with pytest.raises(LilaStoreIntegrityError, match="authenticated data validation"):
        SqliteLilaStore(source, KEY).stage_restore(target)
    assert not target.exists()
