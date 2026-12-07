import asyncio
import shutil

import pytest
from fastapi.testclient import TestClient

from galaxy_backend.config import Settings
from galaxy_backend.local_auth import LocalTokenStore, main
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.main import create_app


def test_local_tokens_isolate_owners_and_revoke_without_remote_issuer(tmp_path, monkeypatch):
    for setting in ("AUTH_JWKS_URL", "AUTH_ISSUER", "AUTH_AUDIENCE"):
        monkeypatch.delenv(setting, raising=False)
    auth_path = tmp_path / "auth.sqlite3"
    monkeypatch.setenv("LILA_LOCAL_AUTH_DATABASE_PATH", str(auth_path))
    monkeypatch.setenv("LILA_DATABASE_PATH", str(tmp_path / "history.sqlite3"))
    monkeypatch.setenv("LILA_STORAGE_ENCRYPTION_KEY", "12" * 32)
    monkeypatch.delenv("LILA_STORAGE_ENCRYPTION_KEY_FILE", raising=False)
    monkeypatch.setenv("GALAXY_ENVIRONMENT", "test")
    store = LocalTokenStore(auth_path)
    first_id, first_token = store.issue("owner-a", ttl_seconds=3600)
    _, other_token = store.issue("owner-b", ttl_seconds=3600)
    route = "/v1/lila/conversations/local-auth/messages"
    headers = {"Authorization": f"Bearer {first_token}"}
    other_headers = {"Authorization": f"Bearer {other_token}"}

    app = create_app(settings=Settings.from_env())
    with TestClient(app) as client:
        asyncio.run(app.state.lila_store.append_turn(
            principal_id="owner-a", conversation_id="local-auth",
            user_message="Local owner's question", assistant_message="Local owner's answer",
        ))
        assert client.get(route).status_code == 401
        assert [row["content"] for row in client.get(route, headers=headers).json()["messages"]] == [
            "Local owner's question", "Local owner's answer",
        ]
        assert client.get(route, headers=other_headers).json()["messages"] == []
        profile_route = "/v1/lila/character-profile"
        assert client.get(profile_route).status_code == 401
        profile = {"display_name": "Lila private", "tone": "concise"}
        assert client.put(profile_route, headers=headers, json=profile).json() == profile
        assert client.get(profile_route, headers=headers).json() == profile
        assert client.get(profile_route, headers=other_headers).json()["tone"] == "default"
        assert client.put(profile_route, headers=headers, json={**profile, "tone": "unknown"}).status_code == 422
        assert store.revoke(first_id)
        assert client.get(route, headers=headers).status_code == 401
        assert client.get(route, headers=other_headers).status_code == 200
    assert first_token.encode("ascii") not in auth_path.read_bytes()


def test_local_cli_writes_token_to_private_file_and_prints_only_id(tmp_path, capsys):
    database = tmp_path / "auth.sqlite3"
    token_file = tmp_path / "owner.token"
    main(["--database", str(database), "issue", "--owner", "owner", "--token-file", str(token_file)])
    token_id = capsys.readouterr().out.strip()
    token = token_file.read_text().strip()
    assert LocalTokenStore(database).authenticate(token) == "owner"
    assert token not in token_id
    main(["--database", str(database), "revoke", token_id])


def test_recovery_rejects_stale_auth_database_and_restores_history_with_fresh_token(tmp_path, monkeypatch):
    history = tmp_path / "history.sqlite3"
    snapshot = tmp_path / "snapshot.sqlite3"
    recovered = tmp_path / "recovered.sqlite3"
    key = bytes.fromhex("12" * 32)
    store = SqliteLilaStore(history, key)
    asyncio.run(store.append_turn(
        principal_id="owner", conversation_id="drill", user_message="Question", assistant_message="Answer",
    ))
    asyncio.run(store.backup_to(snapshot))
    SqliteLilaStore(snapshot, key).stage_restore(recovered)

    original_auth = LocalTokenStore(tmp_path / "auth.sqlite3")
    old_id, old_token = original_auth.issue("owner", ttl_seconds=3600)
    stale_auth = tmp_path / "stale-auth.sqlite3"
    shutil.copyfile(original_auth.path, stale_auth)
    assert original_auth.revoke(old_id)
    immutable_before = stale_auth.read_bytes()

    token_file = tmp_path / "recovery.token"
    issue = ["issue", "--new-database", "--owner", "owner", "--token-file", str(token_file)]
    with pytest.raises(SystemExit) as failure:
        main(["--database", str(stale_auth), *issue])
    assert failure.value.code == 1
    assert not token_file.exists()
    assert stale_auth.read_bytes() == immutable_before

    journal_path = tmp_path / "leftover-auth.sqlite3-journal"
    journal_path.write_bytes(b"old journal")
    with pytest.raises(SystemExit) as failure:
        main(["--database", str(tmp_path / "leftover-auth.sqlite3"), *issue])
    assert failure.value.code == 1
    assert not token_file.exists()
    assert journal_path.read_bytes() == b"old journal"

    fresh_auth = tmp_path / "recovered-auth.sqlite3"
    main(["--database", str(fresh_auth), *issue])
    token = token_file.read_text().strip()
    monkeypatch.setenv("LILA_LOCAL_AUTH_DATABASE_PATH", str(fresh_auth))
    monkeypatch.setenv("LILA_DATABASE_PATH", str(recovered))
    monkeypatch.setenv("LILA_STORAGE_ENCRYPTION_KEY", key.hex())
    monkeypatch.delenv("LILA_STORAGE_ENCRYPTION_KEY_FILE", raising=False)
    monkeypatch.setenv("GALAXY_ENVIRONMENT", "test")
    route = "/v1/lila/conversations/drill/messages"
    with TestClient(create_app(settings=Settings.from_env())) as client:
        assert client.get(route, headers={"Authorization": f"Bearer {old_token}"}).status_code == 401
        response = client.get(route, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
        assert [row["content"] for row in response.json()["messages"]] == ["Question", "Answer"]
