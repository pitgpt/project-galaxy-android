"""Opt-in service E2E against a real local OpenAI-compatible runtime.

Set LILA_LIVE_LOCAL_BASE_URL and LILA_LIVE_LOCAL_MODEL_ID to run this test
against an already-started local Ollama, LM Studio, or llama.cpp server.
No provider is launched, downloaded, or silently substituted by this test.
"""

import asyncio
import os
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from galaxy_backend.config import Settings
from galaxy_backend.main import create_app


STORE_KEY = bytes.fromhex(
    "3031323334353637383961626364656630313233343536373839616263646566"
)


class LiveLocalAuthenticator:
    def authenticate(self, token):
        if token != "live-local-test-owner":
            raise HTTPException(status_code=401, detail="Invalid or expired access token")
        return "live-local-test-owner"


def test_authenticated_core_uses_real_configured_local_model_and_persists_turn(tmp_path):
    base_url = os.getenv("LILA_LIVE_LOCAL_BASE_URL", "").strip()
    model_id = os.getenv("LILA_LIVE_LOCAL_MODEL_ID", "").strip()
    if not base_url or not model_id:
        pytest.skip(
            "Configure LILA_LIVE_LOCAL_BASE_URL and LILA_LIVE_LOCAL_MODEL_ID "
            "to run against a real local model server"
        )

    parsed = urlsplit(base_url)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        pytest.fail(
            "Live local-provider E2E accepts only an explicit loopback HTTP endpoint"
        )

    settings = Settings(
        openai_api_key=None,
        auth_jwks_url="https://issuer.example/.well-known/jwks.json",
        auth_issuer="https://issuer.example/",
        auth_audience="galaxy-live-local",
        safety_identifier_hmac_key="test-hmac-secret-long-enough",
        allowed_voices=frozenset({"alloy"}),
        allowed_character_ids=frozenset({"galaxy.default"}),
        environment="test",
        lila_provider_id="live-local",
        lila_provider_base_url=base_url,
        lila_provider_model_id=model_id,
        lila_provider_api_key=os.getenv("LILA_LIVE_LOCAL_API_KEY") or None,
        lila_database_path=str(tmp_path / "lila-live-local.sqlite3"),
        lila_storage_encryption_key=STORE_KEY,
        lila_provider_timeout_seconds=120,
    )
    app = create_app(settings=settings, authenticator=LiveLocalAuthenticator())
    payload = {
        "conversation_id": "live-local-" + uuid4().hex,
        "message": "Reply briefly in Russian: локальный сервер модели работает.",
        "model_id": model_id,
    }
    headers = {
        "Authorization": "Bearer live-local-test-owner",
        "Idempotency-Key": str(uuid4()),
    }

    with TestClient(app) as client:
        catalog = client.get(
            "/v1/lila/models",
            headers={"Authorization": "Bearer live-local-test-owner"},
        )
        assert catalog.status_code == 200
        assert model_id in {entry["id"] for entry in catalog.json()["models"]}

        response = client.post("/v1/lila/turns/stream", headers=headers, json=payload)
        assert response.status_code == 200
        assert "event: completed" in response.text
        assert "event: error" not in response.text
        assert "provider_id" in response.text
        assert "model_id" in response.text
        provider_key = os.getenv("LILA_LIVE_LOCAL_API_KEY")
        if provider_key:
            assert provider_key not in response.text

        store = app.state.lila_store
        messages = asyncio.run(
            store.load_recent_messages(
                principal_id="live-local-test-owner",
                conversation_id=payload["conversation_id"],
                limit=10,
            )
        )
        assert [item.role for item in messages] == ["user", "assistant"]
        assert messages[0].content == payload["message"]
        assert messages[1].content.strip()
        assert messages[1].provider_id == "live-local"
        assert messages[1].model_id == model_id
        assert asyncio.run(
            store.load_recent_messages(
                principal_id="another-owner",
                conversation_id=payload["conversation_id"],
                limit=10,
            )
        ) == ()
