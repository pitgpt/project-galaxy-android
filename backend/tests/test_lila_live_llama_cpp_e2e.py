from __future__ import annotations

import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from galaxy_backend.config import Settings
from galaxy_backend.lila_core.provider_egress import create_provider_http_client
from galaxy_backend.main import create_app


@pytest.mark.parametrize(
    ("provider_label", "url_env", "model_env", "expected_port"),
    [
        ("llama-cpp", "LILA_LIVE_LLAMA_CPP_URL", "LILA_LIVE_LLAMA_CPP_MODEL", 8080),
        ("lmstudio", "LILA_LIVE_LMSTUDIO_URL", "LILA_LIVE_LMSTUDIO_MODEL", 1234),
    ],
)
def test_live_local_openai_compatible_provider_authenticated_chat_survives_restart_and_is_owner_scoped(
    tmp_path, provider_label, url_env, model_env, expected_port
):
    if not all(os.getenv(name) for name in (url_env, model_env, "REDIS_URL")):
        pytest.skip(f"requires the dedicated live {provider_label} and Redis Core services")
    base_url = os.environ[url_env].rstrip("/")
    model_id = os.environ[model_env]
    redis_url = os.environ["REDIS_URL"]
    parsed = urlsplit(base_url)
    assert (
        parsed.scheme,
        parsed.hostname,
        parsed.port,
        parsed.path,
        parsed.query,
        parsed.fragment,
    ) == ("http", "127.0.0.1", expected_port, "/v1", "", "")
    assert model_id.strip()

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_id = uuid.uuid4().hex
    public_jwk = json.loads(
        jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key())
    )
    public_jwk.update({"kid": key_id, "use": "sig", "alg": "RS256"})

    class JwksHandler(BaseHTTPRequestHandler):
        jwks: dict[str, object] = {"keys": [public_jwk]}

        def do_GET(self):
            if self.path != "/.well-known/jwks.json":
                self.send_error(404)
                return
            payload = json.dumps(self.jwks, separators=(",", ":")).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            return

    jwks_server = ThreadingHTTPServer(("127.0.0.1", 0), JwksHandler)
    jwks_thread = threading.Thread(target=jwks_server.serve_forever, daemon=True)
    jwks_thread.start()

    issuer = f"https://lila-{provider_label}-live.example/"
    audience = "galaxy-android"
    now = int(time.time())

    def token_for(subject: str) -> str:
        return jwt.encode(
            {
                "sub": subject,
                "iss": issuer,
                "aud": audience,
                "iat": now,
                "exp": now + 600,
            },
            private_key,
            algorithm="RS256",
            headers={"kid": key_id},
        )

    storage_key = os.urandom(32)
    settings = Settings(
        openai_api_key=None,
        auth_jwks_url=(
            "http://127.0.0.1:"
            + str(jwks_server.server_port)
            + "/.well-known/jwks.json"
        ),
        auth_issuer=issuer,
        auth_audience=audience,
        safety_identifier_hmac_key=None,
        allowed_voices=frozenset({"alloy"}),
        allowed_character_ids=frozenset({"galaxy.default"}),
        environment="production",
        redis_url=redis_url,
        lila_database_path=str(tmp_path / "lila-llama-cpp-live.sqlite3"),
        lila_storage_encryption_key=storage_key,
        lila_system_prompt=(
            "You are Lila, a concise and friendly Russian-language AI companion. "
            "Answer naturally and briefly."
        ),
    )
    assert storage_key.hex() not in repr(settings)

    provider_requests: list[tuple[str, int | None, str]] = []
    provider_responses: list[tuple[str, int | None, str, int]] = []

    def recording_provider_http_client_factory(provider_type, timeout_seconds):
        client = create_provider_http_client(provider_type, timeout_seconds)

        async def record_request(request):
            # Record route metadata only; never capture prompt bodies or headers.
            provider_requests.append(
                (request.method, request.url.port, request.url.path)
            )

        async def record_response(response):
            provider_responses.append(
                (
                    response.request.method,
                    response.request.url.port,
                    response.request.url.path,
                    response.status_code,
                )
            )

        client.event_hooks["request"].append(record_request)
        client.event_hooks["response"].append(record_response)
        return client

    def new_app():
        return create_app(
            settings=settings,
            lila_provider_http_client_factory=recording_provider_http_client_factory,
        )

    owner_headers = {
        "Authorization": "Bearer " + token_for(f"live-{provider_label}-owner")
    }
    other_owner_headers = {
        "Authorization": "Bearer " + token_for(f"live-{provider_label}-other-owner")
    }
    provider_id = provider_label + "-live-" + uuid.uuid4().hex[:12]
    conversation_id = provider_label + "-live-" + uuid.uuid4().hex
    provider_payload = {
        "provider_id": provider_id,
        "provider_type": "local",
        "base_url": base_url,
        "model_id": model_id,
        "api_key": None,
        "timeout_seconds": 120,
        "capabilities": ["chat"],
        "enabled": True,
    }

    try:
        with TestClient(new_app()) as client:
            created = client.post(
                "/v1/lila/providers",
                headers=owner_headers,
                json=provider_payload,
            )
            assert created.status_code == 200, created.text
            assert created.json()["has_api_key"] is False
            assert "base_url" not in created.json()

            probe = client.post(
                "/v1/lila/providers/" + provider_id + "/probe",
                headers=owner_headers,
            )
            assert probe.status_code == 200, probe.text
            assert probe.json()["connection_reachable"] is True
            assert probe.json()["configured_model_available"] is True

            selected = client.put(
                "/v1/lila/conversations/" + conversation_id + "/model",
                headers=owner_headers,
                json={"provider_id": provider_id, "model_id": model_id},
            )
            assert selected.status_code == 200, selected.text
            assert selected.json()["selected"] is True

            first_turn = client.post(
                "/v1/lila/turns",
                headers={
                    **owner_headers,
                    "Idempotency-Key": str(uuid.uuid4()),
                },
                json={
                    "conversation_id": conversation_id,
                    "message": "Привет, Лила. Ответь коротко по-русски.",
                },
            )
            assert first_turn.status_code == 200, first_turn.text
            assert first_turn.json()["text"].strip()
            assert first_turn.json()["provider_id"] == provider_id
            assert first_turn.json()["model_id"] == model_id

            first_history = client.get(
                "/v1/lila/conversations/" + conversation_id + "/messages",
                headers=owner_headers,
            )
            assert first_history.status_code == 200, first_history.text
            first_messages = first_history.json()["messages"]
            assert [item["role"] for item in first_messages] == [
                "user",
                "assistant",
            ]

            other_history = client.get(
                "/v1/lila/conversations/" + conversation_id + "/messages",
                headers=other_owner_headers,
            )
            assert other_history.status_code == 200, other_history.text
            assert other_history.json()["messages"] == []

        # A fresh production app proves that the same encrypted SQLite store
        # restores the owner-scoped model selection and conversation history.
        with TestClient(new_app()) as client:
            restored_selection = client.get(
                "/v1/lila/conversations/" + conversation_id + "/model",
                headers=owner_headers,
            )
            assert restored_selection.status_code == 200, restored_selection.text
            assert restored_selection.json()["selected"] is True
            assert restored_selection.json()["provider_id"] == provider_id
            assert restored_selection.json()["model_id"] == model_id

            restored_history = client.get(
                "/v1/lila/conversations/" + conversation_id + "/messages",
                headers=owner_headers,
            )
            assert restored_history.status_code == 200, restored_history.text
            assert restored_history.json()["messages"] == first_messages

            second_turn = client.post(
                "/v1/lila/turns",
                headers={
                    **owner_headers,
                    "Idempotency-Key": str(uuid.uuid4()),
                },
                json={
                    "conversation_id": conversation_id,
                    "message": "Продолжим разговор. Ответь одной короткой фразой.",
                },
            )
            assert second_turn.status_code == 200, second_turn.text
            assert second_turn.json()["text"].strip()
            assert second_turn.json()["provider_id"] == provider_id
            assert second_turn.json()["model_id"] == model_id

        assert ("GET", expected_port, "/v1/models") in provider_requests
        assert provider_requests.count(("POST", expected_port, "/v1/chat/completions")) == 2
        assert (
            "POST",
            expected_port,
            "/v1/chat/completions",
            200,
        ) in provider_responses
        assert sum(
            1
            for method, port, path, status_code in provider_responses
            if (method, port, path) == ("POST", expected_port, "/v1/chat/completions")
            and status_code == 200
        ) == 2
    finally:
        jwks_server.shutdown()
        jwks_server.server_close()
        jwks_thread.join(timeout=5)
