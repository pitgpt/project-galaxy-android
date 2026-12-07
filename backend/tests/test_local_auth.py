import asyncio

from fastapi.testclient import TestClient

from galaxy_backend.config import Settings
from galaxy_backend.local_auth import LocalTokenStore, main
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
