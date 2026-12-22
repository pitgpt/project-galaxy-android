"""Previously verified P1 HTTP contract, test-only injection into current Core."""
from fastapi import HTTPException
from fastapi.testclient import TestClient
from galaxy_backend.config import Settings
from galaxy_backend.main import create_app
from dataclasses import replace
from uuid import uuid4
import pytest
from test_lila_image_engine_port import make_service, provider_payload, request_payload, run, png_bytes, workflow_config

class FakeAuthenticator:
    def authenticate(self, token: str) -> str:
        identities = {"owner-a-token": "owner-a", "owner-b-token": "owner-b"}
        if token not in identities:
            raise HTTPException(status_code=401, detail="Invalid token")
        return identities[token]


class NoopLimiter:
    async def check(self, principal_id):
        return None


class RejectingLimiter:
    async def check(self, principal_id):
        raise HTTPException(
            status_code=429,
            detail="Test rate limit exceeded",
            headers={"Retry-After": "60"},
        )


class FakeHttpClient:
    async def aclose(self):
        return None


def make_settings():
    return Settings(
        environment="test",
        openai_api_key=None,
        auth_jwks_url="https://issuer.example/.well-known/jwks.json",
        auth_issuer="https://issuer.example/",
        auth_audience="galaxy-android",
        safety_identifier_hmac_key="test-hmac-secret-long-enough",
        allowed_voices=frozenset({"alloy"}),
        allowed_character_ids=frozenset({"galaxy.default"}),
    )


def test_authenticated_image_api_is_owner_scoped_and_never_returns_provider_secret(tmp_path):
    service, _store, state = make_service(tmp_path, mode="queued")
    app = create_app(
        settings=make_settings(),
        http_client=FakeHttpClient(),
        authenticator=FakeAuthenticator(),
        lila_turn_rate_limiter=NoopLimiter(),
        lila_image_service=service,
    )
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer owner-a-token"}
        configured = client.put(
            "/v1/lila/image-providers/comfyui",
            headers=headers,
            json={
                "base_url": "http://127.0.0.1:8188",
                "bearer_token": "never-return-this-token",
                "workflow": workflow_config().model_dump(mode="json"),
            },
        )
        assert configured.status_code == 200
        assert "never-return-this-token" not in configured.text
        assert "127.0.0.1" not in configured.text

        summary = client.get("/v1/lila/image-providers/comfyui", headers=headers)
        assert summary.status_code == 200
        assert summary.json()["configured"] is True
        assert summary.json().get("bearer_token") is None
        assert "never-return-this-token" not in summary.text
        assert "base_url" not in summary.text

        configuration = client.get(
            "/v1/lila/image-providers/comfyui/config", headers=headers
        )
        assert configuration.status_code == 200
        assert configuration.headers["cache-control"] == "no-store"
        config_json = configuration.json()
        assert config_json["configured"] is True
        assert config_json["base_url"] == "http://127.0.0.1:8188"
        assert config_json["workflow"]["workflow_id"] == "basic-v1"
        assert config_json["has_bearer_token"] is True
        assert "never-return-this-token" not in configuration.text

        other_configuration = client.get(
            "/v1/lila/image-providers/comfyui/config",
            headers={"Authorization": "Bearer owner-b-token"},
        )
        assert other_configuration.status_code == 200
        assert other_configuration.json()["configured"] is False
        assert other_configuration.json()["base_url"] is None
        assert other_configuration.json()["workflow"] is None
        assert "never-return-this-token" not in other_configuration.text

        created = client.post(
            "/v1/lila/images",
            headers={**headers, "Idempotency-Key": str(uuid4())},
            json=request_payload().model_dump(mode="json"),
        )
        assert created.status_code == 200
        job_id = created.json()["job_id"]
        assert created.json()["state"] == "queued"

        created_second = client.post(
            "/v1/lila/images",
            headers={**headers, "Idempotency-Key": str(uuid4())},
            json=request_payload(prompt="A second observatory").model_dump(mode="json"),
        )
        assert created_second.status_code == 200

        history = client.get(
            "/v1/lila/images",
            headers=headers,
            params={"conversation_id": "conversation-a", "limit": 1},
        )
        assert history.status_code == 200
        assert len(history.json()["jobs"]) == 1
        cursor = history.json()["next_cursor"]
        assert isinstance(cursor, str) and cursor

        older_history = client.get(
            "/v1/lila/images",
            headers=headers,
            params={"conversation_id": "conversation-a", "limit": 1, "cursor": cursor},
        )
        assert older_history.status_code == 200
        assert len(older_history.json()["jobs"]) == 1
        assert older_history.json()["next_cursor"] is None

        other_headers = {"Authorization": "Bearer owner-b-token"}
        assert client.get(f"/v1/lila/images/{job_id}", headers=other_headers).status_code == 404
        assert client.get(f"/v1/lila/images/{job_id}/asset", headers=other_headers).status_code == 404

        state["mode"] = "completed"
        completed = client.get(f"/v1/lila/images/{job_id}", headers=headers)
        assert completed.status_code == 200
        assert completed.json()["state"] == "completed"
        asset = client.get(f"/v1/lila/images/{job_id}/asset", headers=headers)
        assert asset.status_code == 200
        assert asset.headers["content-type"] == "image/png"
        assert asset.content == png_bytes()


def test_image_read_routes_use_a_dedicated_owner_rate_limiter(tmp_path):
    service, _store, _state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner-a", payload=provider_payload()))
    job = run(service.submit(
        principal_id="owner-a",
        idempotency_key=str(uuid4()),
        request=request_payload(),
    ))
    app = create_app(
        settings=make_settings(),
        http_client=FakeHttpClient(),
        authenticator=FakeAuthenticator(),
        lila_turn_rate_limiter=NoopLimiter(),
        lila_image_read_rate_limiter=RejectingLimiter(),
        lila_image_service=service,
    )
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer owner-a-token"}
        paths = [
            "/v1/lila/image-providers/comfyui",
            "/v1/lila/image-providers/comfyui/config",
            "/v1/lila/images?conversation_id=conversation-a",
            f"/v1/lila/images/{job.job_id}",
            f"/v1/lila/images/{job.job_id}/asset",
        ]
        for path in paths:
            response = client.get(path, headers=headers)
            assert response.status_code == 429, path
            assert response.headers["retry-after"] == "60"


def test_image_status_poll_uses_read_quota_while_cancel_uses_turn_quota(tmp_path):
    service, _store, _state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner-a", payload=provider_payload()))
    job = run(service.submit(
        principal_id="owner-a",
        idempotency_key=str(uuid4()),
        request=request_payload(),
    ))
    app = create_app(
        settings=make_settings(),
        http_client=FakeHttpClient(),
        authenticator=FakeAuthenticator(),
        lila_turn_rate_limiter=RejectingLimiter(),
        lila_image_read_rate_limiter=NoopLimiter(),
        lila_image_service=service,
    )
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer owner-a-token"}
        polled = client.get(f"/v1/lila/images/{job.job_id}", headers=headers)
        assert polled.status_code == 200
        cancelled = client.post(f"/v1/lila/images/{job.job_id}/cancel", headers=headers)
        assert cancelled.status_code == 429
        assert cancelled.headers["retry-after"] == "60"


def test_image_routes_are_unavailable_without_explicit_test_service():
    app=create_app(settings=make_settings(), http_client=FakeHttpClient(), authenticator=FakeAuthenticator())
    with TestClient(app) as client:
        assert client.get("/v1/lila/image-providers/comfyui",headers={"Authorization":"Bearer owner-a-token"}).status_code == 404


def test_image_test_service_cannot_be_enabled_in_non_test_environment(tmp_path):
    service, _, _=make_service(tmp_path)
    with pytest.raises(ValueError,match="test"):
        create_app(settings=replace(make_settings(),environment="development"),lila_image_service=service)


def test_normal_core_opt_in_activates_persistent_image_provider(tmp_path):
    import sqlite3
    settings = replace(make_settings(), environment="development",
                       lila_database_path=str(tmp_path / "core.sqlite3"),
                       lila_storage_encryption_key=b"x"*32,
                       lila_memory_maintenance_interval_seconds=0,
                       lila_image_generation_enabled=True)
    headers = {"Authorization": "Bearer owner-a-token"}
    path = "/v1/lila/image-providers/comfyui"
    for restart in (False, True):
        app = create_app(settings=settings, authenticator=FakeAuthenticator())
        with TestClient(app) as client:
            assert client.get(path).status_code == 401
            if not restart:
                r = client.put(path, headers=headers, json=provider_payload().model_dump(mode="json", exclude={"bearer_token"}) | {"bearer_token": "fixture-only"})
                assert r.status_code == 200, r.text
            assert client.get(path, headers=headers).json()["configured"] is True
            assert client.get(path, headers={"Authorization":"Bearer owner-b-token"}).json()["configured"] is False
    with sqlite3.connect(settings.lila_database_path) as connection:
        assert connection.execute("SELECT enabled FROM lila_image_activation").fetchone() == (1,)


def test_image_opt_in_from_env_requires_encrypted_storage(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTH_JWKS_URL","https://issuer.example/jwks")
    monkeypatch.setenv("AUTH_ISSUER","https://issuer.example/")
    monkeypatch.setenv("AUTH_AUDIENCE","galaxy")
    monkeypatch.setenv("GALAXY_ENVIRONMENT","development")
    monkeypatch.delenv("LILA_DATABASE_PATH", raising=False)
    monkeypatch.delenv("LILA_STORAGE_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("LILA_STORAGE_ENCRYPTION_KEY_FILE", raising=False)
    monkeypatch.setenv("LILA_IMAGE_GENERATION_ENABLED","yes")
    with pytest.raises(RuntimeError, match="LILA_IMAGE_GENERATION_ENABLED"):
        Settings.from_env()
    monkeypatch.setenv("LILA_IMAGE_GENERATION_ENABLED","true")
    with pytest.raises(RuntimeError, match="encrypted"):
        Settings.from_env()
    monkeypatch.setenv("LILA_DATABASE_PATH",str(tmp_path / "core.sqlite3"))
    monkeypatch.setenv("LILA_STORAGE_ENCRYPTION_KEY","ab"*32)
    assert Settings.from_env().lila_image_generation_enabled is True
    monkeypatch.delenv("LILA_IMAGE_GENERATION_ENABLED")
    assert Settings.from_env().lila_image_generation_enabled is False


def test_image_receipt_read_never_submits_prepared_job(tmp_path):
    service, store, state = make_service(tmp_path)
    run(service.configure_provider(principal_id="owner-a", payload=provider_payload()))
    request_id = str(uuid4())
    payload = request_payload()
    config = run(store.get_provider_config(principal_id="owner-a"))
    job, _ = run(store.create_job(principal_id="owner-a",
        conversation_id=payload.conversation_id, idempotency_key=request_id,
        request=payload.model_dump(mode="json", exclude={"conversation_id"}), provider_config=config))
    app = create_app(settings=make_settings(), http_client=FakeHttpClient(),
                     authenticator=FakeAuthenticator(), lila_image_service=service)
    with TestClient(app) as client:
        path = "/v1/lila/image-requests"
        headers = {"Authorization":"Bearer owner-a-token","Idempotency-Key":request_id}
        found = client.get(path, headers=headers, params={"conversation_id":payload.conversation_id})
        assert found.status_code == 200 and found.json()["job_id"] == job["job_id"]
        assert found.json()["state"] == "prepared"
        assert client.get(path, headers=headers, params={"conversation_id":"wrong-chat"}).status_code == 404
        assert client.get(path, headers={**headers,"Authorization":"Bearer owner-b-token"},
                          params={"conversation_id":payload.conversation_id}).status_code == 404
    assert state["post_prompt"] == 0
    assert run(store.get_job(principal_id="owner-a",job_id=job["job_id"]))["state"] == "prepared"


def test_authenticated_client_identity_reports_shared_conversation_without_provider():
    from hashlib import sha256
    from uuid import UUID
    app=create_app(settings=make_settings(),http_client=FakeHttpClient(),authenticator=FakeAuthenticator())
    with TestClient(app) as client:
        path="/v1/lila/client-session"
        assert client.get(path).status_code==401
        result=client.get(path,headers={"Authorization":"Bearer owner-a-token"})
        assert result.status_code==200
        data=result.json()
        assert data["owner_id"]=="owner-a" and data["character_id"]=="galaxy.default"
        partition=sha256(b"owner-a").hexdigest()[:32]
        raw=bytearray(sha256(f"lila-conversation-v1\0{partition}\0galaxy.default".encode()).digest()[:16])
        raw[6]=(raw[6]&15)|80;raw[8]=(raw[8]&63)|128
        assert data["conversation_id"]==str(UUID(bytes=bytes(raw)))
        other=client.get(path,headers={"Authorization":"Bearer owner-b-token"}).json()
        assert other["owner_id"]=="owner-b" and other["conversation_id"]!=data["conversation_id"]
        assert result.headers["cache-control"]=="no-store"


def test_image_conversation_directory_lists_image_only_chats_without_prompts_or_owner_leaks(tmp_path):
    service,store,state=make_service(tmp_path)
    run(service.configure_provider(principal_id="owner-a",payload=provider_payload()))
    config=run(store.get_provider_config(principal_id="owner-a"))
    ids=[str(uuid4()),str(uuid4())]
    payload=request_payload().model_dump(mode="json",exclude={"conversation_id"})
    for conversation in [ids[0],ids[1],ids[0]]:
        run(store.create_job(principal_id="owner-a",conversation_id=conversation,
            idempotency_key=str(uuid4()),request=payload,provider_config=config))
    app=create_app(settings=make_settings(),http_client=FakeHttpClient(),
        authenticator=FakeAuthenticator(),lila_image_service=service)
    with TestClient(app) as client:
        path="/v1/lila/image-conversations"
        owner={"Authorization":"Bearer owner-a-token"}
        other={"Authorization":"Bearer owner-b-token"}
        assert client.get(path).status_code==401
        first=client.get(path,headers=owner,params={"limit":1})
        assert first.status_code==200 and first.headers["cache-control"]=="no-store"
        page=first.json();assert page["next_offset"]==1
        next_page=client.get(path,headers=owner,params={"limit":1,"offset":1}).json()
        assert next_page["next_offset"] is None
        rows=page["conversations"]+next_page["conversations"]
        assert {row["conversation_id"] for row in rows}==set(ids)
        assert all(set(row)=={"conversation_id","last_activity_epoch_millis"} for row in rows)
        assert client.get(path,headers=other).json()=={"conversations":[],"next_offset":None}
