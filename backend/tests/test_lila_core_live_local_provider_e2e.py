"""Service-level E2E for the authenticated Core composition and a real local HTTP provider."""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient

from galaxy_backend.config import Settings
from galaxy_backend.main import create_app


STORE_KEY = bytes.fromhex("3031323334353637383961626364656630313233343536373839616263646566")


class LocalOpenAICompatibleProvider(BaseHTTPRequestHandler):
    requests = []

    def do_GET(self):
        self.__class__.requests.append({
            "method": "GET",
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
        })
        payload = json.dumps({
            "data": [
                {"id": "local-fixture-model", "object": "model", "owned_by": "local"},
                {"id": "secondary-local-model", "object": "model", "owned_by": "local"},
            ]
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.__class__.requests.append({
            "method": "POST",
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "payload": json.loads(body),
        })
        chunks = (
            b'data: {"choices":[{"delta":{"content":"Local "}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"Lila reply"}}]}\n\n'
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
            b"data: [DONE]\n\n"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(chunks)))
        self.end_headers()
        self.wfile.write(chunks)

    def log_message(self, format, *args):
        return


class ProviderWithPrivateError(LocalOpenAICompatibleProvider):
    def do_GET(self):
        self.__class__.requests.append({
            "method": "GET",
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
        })
        payload = b'{"error":"credential provider-e2e-secret; private upstream diagnostic"}'
        self.send_response(400)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class E2EAuthenticator:
    def authenticate(self, token):
        if token != "e2e-owner-token":
            raise HTTPException(status_code=401, detail="Invalid or expired access token")
        return "e2e-owner"


def _settings(tmp_path, server):
    return Settings(
        openai_api_key=None,
        auth_jwks_url="https://issuer.example/.well-known/jwks.json",
        auth_issuer="https://issuer.example/",
        auth_audience="galaxy-e2e",
        safety_identifier_hmac_key="test-hmac-secret-long-enough",
        allowed_voices=frozenset({"alloy"}),
        allowed_character_ids=frozenset({"galaxy.default"}),
        environment="test",
        lila_provider_id="local-e2e",
        lila_provider_base_url=f"http://127.0.0.1:{server.server_port}/v1",
        lila_provider_model_id="local-fixture-model",
        lila_provider_api_key="provider-e2e-secret",
        lila_database_path=str(tmp_path / "lila.sqlite3"),
        lila_storage_encryption_key=STORE_KEY,
        lila_provider_timeout_seconds=5,
    )


def test_operator_local_provider_bypasses_ambient_http_proxy(tmp_path, monkeypatch):
    class DirectProvider(LocalOpenAICompatibleProvider):
        requests = []

    class Proxy(LocalOpenAICompatibleProvider):
        requests = []

    with (
        ThreadingHTTPServer(("127.0.0.1", 0), DirectProvider) as provider,
        ThreadingHTTPServer(("127.0.0.1", 0), Proxy) as proxy,
    ):
        monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{proxy.server_port}")
        monkeypatch.setenv("NO_PROXY", "")
        workers = [
            threading.Thread(target=server.serve_forever, daemon=True)
            for server in (provider, proxy)
        ]
        for worker in workers:
            worker.start()
        try:
            app = create_app(settings=_settings(tmp_path, provider), authenticator=E2EAuthenticator())
            auth = {"Authorization": "Bearer e2e-owner-token"}
            with TestClient(app) as client:
                catalog = client.get("/v1/lila/models", headers=auth)
                probe = client.post("/v1/lila/provider/probe", headers=auth)
                first = client.post(
                    "/v1/lila/turns", headers=auth,
                    json={"conversation_id": "direct", "message": "Default model"},
                )
                selected = client.post(
                    "/v1/lila/turns/stream", headers={**auth, "Idempotency-Key": str(uuid4())},
                    json={
                        "conversation_id": "direct", "message": "Selected model",
                        "model_id": "secondary-local-model",
                    },
                )
            assert catalog.status_code == probe.status_code == first.status_code == selected.status_code == 200
            assert "event: completed" in selected.text
            assert Proxy.requests == [], "Loopback provider traffic reached the ambient HTTP proxy"
            assert [request["path"] for request in DirectProvider.requests] == [
                "/v1/models", "/v1/models", "/v1/chat/completions",
                "/v1/models", "/v1/chat/completions",
            ]
        finally:
            for server in (provider, proxy):
                server.shutdown()
            for worker in workers:
                worker.join(timeout=2)


def test_authenticated_production_composition_uses_real_local_provider_and_durable_store(tmp_path):
    LocalOpenAICompatibleProvider.requests.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalOpenAICompatibleProvider)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        app = create_app(settings=_settings(tmp_path, server), authenticator=E2EAuthenticator())
        payload = {"conversation_id": "e2e-conversation", "message": "Привет, локальная Лила", "model_id": "secondary-local-model"}
        headers = {
            "Authorization": "Bearer e2e-owner-token",
            "Idempotency-Key": str(uuid4()),
        }

        with TestClient(app) as client:
            unauthenticated_catalog = client.get("/v1/lila/models")
            assert unauthenticated_catalog.status_code == 401
            assert LocalOpenAICompatibleProvider.requests == []

            catalog = client.get("/v1/lila/models", headers={"Authorization": "Bearer e2e-owner-token"})
            assert catalog.status_code == 200
            assert catalog.json() == {
                "provider_id": "local-e2e",
                "models": [{"id": "local-fixture-model"}, {"id": "secondary-local-model"}],
            }
            assert "provider-e2e-secret" not in catalog.text
            catalog_request = LocalOpenAICompatibleProvider.requests[0]
            assert catalog_request["method"] == "GET"
            assert catalog_request["path"] == "/v1/models"
            assert catalog_request["authorization"] == "Bearer provider-e2e-secret"

            response = client.post("/v1/lila/turns/stream", headers=headers, json=payload)
            assert response.status_code == 200
            assert "text/event-stream" in response.headers["content-type"]
            events = [
                (frame.splitlines()[0][7:], json.loads(next(
                    line[6:] for line in frame.splitlines() if line.startswith("data: ")
                )))
                for frame in response.text.strip().split("\n\n")
            ]
            assert [data["text"] for event, data in events if event == "delta"] == [
                "Local ", "Lila reply"
            ]
            completed = next(data["response"] for event, data in events if event == "completed")
            assert completed["text"] == "Local Lila reply"
            assert completed["provider_id"] == "local-e2e"
            assert completed["model_id"] == "secondary-local-model"
            store = app.state.lila_store

        assert len(LocalOpenAICompatibleProvider.requests) == 3
        turn_catalog_request = LocalOpenAICompatibleProvider.requests[1]
        assert turn_catalog_request["method"] == "GET"
        assert turn_catalog_request["path"] == "/v1/models"
        upstream = LocalOpenAICompatibleProvider.requests[2]
        assert upstream["path"] == "/v1/chat/completions"
        assert upstream["authorization"] == "Bearer provider-e2e-secret"
        assert upstream["payload"]["model"] == "secondary-local-model"
        assert upstream["payload"]["stream"] is True
        assert upstream["payload"]["messages"][-1] == {
            "role": "user", "content": "Привет, локальная Лила"
        }
        assert "provider-e2e-secret" not in response.text

        messages = asyncio.run(store.load_recent_messages(
            principal_id="e2e-owner", conversation_id="e2e-conversation", limit=10
        ))
        assert [item.content for item in messages] == [
            "Привет, локальная Лила", "Local Lila reply"
        ]
        assert asyncio.run(store.load_recent_messages(
            principal_id="another-owner", conversation_id="e2e-conversation", limit=10
        )) == ()
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def test_turn_rejects_model_not_in_configured_catalog_before_inference(tmp_path):
    LocalOpenAICompatibleProvider.requests.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalOpenAICompatibleProvider)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        app = create_app(settings=_settings(tmp_path, server), authenticator=E2EAuthenticator())
        with TestClient(app) as client:
            response = client.post("/v1/lila/turns/stream", headers={"Authorization": "Bearer e2e-owner-token", "Idempotency-Key": str(uuid4())}, json={"conversation_id": "invalid-model", "message": "hello", "model_id": "not-in-catalog"})
        assert response.status_code == 422
        assert response.json()["detail"] == "Selected Lila model is not available in the configured provider catalog"
        assert [item["method"] for item in LocalOpenAICompatibleProvider.requests] == ["GET"]
        assert all(item["path"] == "/v1/models" for item in LocalOpenAICompatibleProvider.requests)
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def test_authenticated_catalog_sanitizes_provider_error_and_never_returns_credential(tmp_path):
    ProviderWithPrivateError.requests.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), ProviderWithPrivateError)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        app = create_app(settings=_settings(tmp_path, server), authenticator=E2EAuthenticator())
        with TestClient(app) as client:
            response = client.get(
                "/v1/lila/models",
                headers={"Authorization": "Bearer e2e-owner-token"},
            )
        assert response.status_code == 502
        assert response.json() == {
            "detail": "Lila model provider rejected the request; verify API compatibility and model configuration."
        }
        assert "provider-e2e-secret" not in response.text
        assert "private upstream diagnostic" not in response.text
        assert len(ProviderWithPrivateError.requests) == 1
        upstream = ProviderWithPrivateError.requests[0]
        assert upstream["path"] == "/v1/models"
        assert upstream["authorization"] == "Bearer provider-e2e-secret"
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)



def test_json_turn_rejects_unavailable_model_before_inference(tmp_path):
    LocalOpenAICompatibleProvider.requests.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalOpenAICompatibleProvider)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        app = create_app(settings=_settings(tmp_path, server), authenticator=E2EAuthenticator())
        with TestClient(app) as client:
            response = client.post(
                "/v1/lila/turns",
                headers={"Authorization": "Bearer e2e-owner-token"},
                json={"conversation_id": "invalid-json-model", "message": "hello", "model_id": "not-in-catalog"},
            )
        assert response.status_code == 422
        assert response.json()["detail"] == "Selected Lila model is not available in the configured provider catalog"
        assert [item["method"] for item in LocalOpenAICompatibleProvider.requests] == ["GET"]
        assert LocalOpenAICompatibleProvider.requests[0]["path"] == "/v1/models"
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)



def test_json_turn_uses_selected_catalog_model_through_production_composition(tmp_path):
    LocalOpenAICompatibleProvider.requests.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalOpenAICompatibleProvider)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        app = create_app(settings=_settings(tmp_path, server), authenticator=E2EAuthenticator())
        payload = {
            "conversation_id": "json-model-selection",
            "message": "Use the selected local model",
            "model_id": "secondary-local-model",
        }
        headers = {
            "Authorization": "Bearer e2e-owner-token",
            "Idempotency-Key": str(uuid4()),
        }
        with TestClient(app) as client:
            response = client.post("/v1/lila/turns", headers=headers, json=payload)
            assert response.status_code == 200
            result = response.json()
            assert result["conversation_id"] == payload["conversation_id"]
            assert result["text"] == "Local Lila reply"
            assert result["provider_id"] == "local-e2e"
            assert result["model_id"] == "secondary-local-model"

        assert [item["method"] for item in LocalOpenAICompatibleProvider.requests] == [
            "GET", "POST"
        ]
        catalog, inference = LocalOpenAICompatibleProvider.requests
        assert catalog["path"] == "/v1/models"
        assert inference["path"] == "/v1/chat/completions"
        assert inference["authorization"] == "Bearer provider-e2e-secret"
        assert inference["payload"]["model"] == "secondary-local-model"
        assert inference["payload"]["stream"] is True
        assert inference["payload"]["messages"][-1] == {
            "role": "user", "content": payload["message"]
        }
        assert "provider-e2e-secret" not in response.text

        store = app.state.lila_store
        messages = asyncio.run(store.load_recent_messages(
            principal_id="e2e-owner", conversation_id=payload["conversation_id"], limit=10
        ))
        assert [item.content for item in messages] == [
            payload["message"], "Local Lila reply"
        ]
        assert asyncio.run(store.load_recent_messages(
            principal_id="another-owner", conversation_id=payload["conversation_id"], limit=10
        )) == ()
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)



class UnavailableLocalProvider(LocalOpenAICompatibleProvider):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.__class__.requests.append({
            "method": "POST",
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "payload": json.loads(body),
        })
        payload = b'{"error":"private local runtime diagnostic; provider-e2e-secret"}'
        self.send_response(503)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def test_configured_local_provider_failure_is_sanitized_without_fallback(tmp_path):
    UnavailableLocalProvider.requests.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), UnavailableLocalProvider)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        app = create_app(settings=_settings(tmp_path, server), authenticator=E2EAuthenticator())
        payload = {
            "conversation_id": "local-provider-failure-no-fallback",
            "message": "Use only the configured local model",
            "model_id": "secondary-local-model",
        }
        headers = {
            "Authorization": "Bearer e2e-owner-token",
            "Idempotency-Key": str(uuid4()),
        }
        with TestClient(app) as client:
            response = client.post("/v1/lila/turns", headers=headers, json=payload)

        assert response.status_code == 503
        assert response.json() == {
            "detail": "Lila model provider outcome is unknown; it may have received the request."
        }
        assert response.headers["X-Lila-Outcome-Unknown"] == "true"
        assert "provider-e2e-secret" not in response.text
        assert "private local runtime diagnostic" not in response.text

        # The configured endpoint receives catalog validation and one inference request.
        # No retry or alternate/cloud provider request is made by Core.
        assert [item["method"] for item in UnavailableLocalProvider.requests] == [
            "GET", "POST"
        ]
        catalog, inference = UnavailableLocalProvider.requests
        assert catalog["path"] == "/v1/models"
        assert inference["path"] == "/v1/chat/completions"
        assert inference["payload"]["model"] == "secondary-local-model"
        assert inference["authorization"] == "Bearer provider-e2e-secret"
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)



def test_streaming_selected_model_idempotency_replay_survives_provider_outage(tmp_path):
    LocalOpenAICompatibleProvider.requests.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalOpenAICompatibleProvider)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        app = create_app(settings=_settings(tmp_path, server), authenticator=E2EAuthenticator())
        payload = {
            "conversation_id": "idempotent-selected-model",
            "message": "Повтори этот ответ безопасно",
            "model_id": "secondary-local-model",
        }
        headers = {
            "Authorization": "Bearer e2e-owner-token",
            "Idempotency-Key": str(uuid4()),
        }
        with TestClient(app) as client:
            first = client.post("/v1/lila/turns/stream", headers=headers, json=payload)

        server.shutdown()
        server.server_close()
        restarted = create_app(settings=_settings(tmp_path, server), authenticator=E2EAuthenticator())
        with TestClient(restarted) as client:
            replay = client.post("/v1/lila/turns/stream", headers=headers, json=payload)

        assert first.status_code == 200
        assert replay.status_code == 200
        replay_events = [
            (frame.splitlines()[0][7:], json.loads(next(
                line[6:] for line in frame.splitlines() if line.startswith("data: ")
            )))
            for frame in replay.text.strip().split("\n\n")
        ]
        completed = next(data["response"] for event, data in replay_events if event == "completed")
        assert completed["text"] == "Local Lila reply"
        assert completed["model_id"] == "secondary-local-model"
        assert [item["method"] for item in LocalOpenAICompatibleProvider.requests] == [
            "GET", "POST"
        ]
        assert sum(item["method"] == "POST" for item in LocalOpenAICompatibleProvider.requests) == 1
        assert LocalOpenAICompatibleProvider.requests[1]["payload"]["model"] == "secondary-local-model"
        assert LocalOpenAICompatibleProvider.requests[0]["path"] == "/v1/models"
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)



def test_json_selected_model_idempotency_replay_survives_provider_outage(tmp_path):
    LocalOpenAICompatibleProvider.requests.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalOpenAICompatibleProvider)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        app = create_app(settings=_settings(tmp_path, server), authenticator=E2EAuthenticator())
        payload = {
            "conversation_id": "json-selected-model-idempotency",
            "message": "Сохрани один ответ и безопасно повтори запрос",
            "model_id": "secondary-local-model",
        }
        headers = {
            "Authorization": "Bearer e2e-owner-token",
            "Idempotency-Key": str(uuid4()),
        }
        with TestClient(app) as client:
            first = client.post("/v1/lila/turns", headers=headers, json=payload)

        server.shutdown()
        server.server_close()
        restarted = create_app(settings=_settings(tmp_path, server), authenticator=E2EAuthenticator())
        with TestClient(restarted) as client:
            replay = client.post("/v1/lila/turns", headers=headers, json=payload)

        assert first.status_code == 200
        assert replay.status_code == 200
        assert replay.json() == first.json()
        assert [item["method"] for item in LocalOpenAICompatibleProvider.requests] == [
            "GET", "POST"
        ]
        catalog_first, inference = LocalOpenAICompatibleProvider.requests
        assert catalog_first["path"] == "/v1/models"
        assert inference["path"] == "/v1/chat/completions"
        assert inference["payload"]["model"] == "secondary-local-model"
        assert sum(item["method"] == "POST" for item in LocalOpenAICompatibleProvider.requests) == 1

        store = app.state.lila_store
        messages = asyncio.run(store.load_recent_messages(
            principal_id="e2e-owner",
            conversation_id=payload["conversation_id"],
            limit=10,
        ))
        assert [item.content for item in messages] == [
            payload["message"], "Local Lila reply"
        ]
        assert asyncio.run(store.load_recent_messages(
            principal_id="another-owner",
            conversation_id=payload["conversation_id"],
            limit=10,
        )) == ()
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def test_json_idempotency_key_conflicts_when_selected_model_changes(tmp_path):
    """The same key/message cannot replay a response generated by a different model."""
    LocalOpenAICompatibleProvider.requests.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalOpenAICompatibleProvider)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        app = create_app(settings=_settings(tmp_path, server), authenticator=E2EAuthenticator())
        first_payload = {
            "conversation_id": "idempotency-model-binding",
            "message": "Keep the request identical except for model choice",
            "model_id": "secondary-local-model",
        }
        changed_payload = {**first_payload, "model_id": "local-fixture-model"}
        headers = {
            "Authorization": "Bearer e2e-owner-token",
            "Idempotency-Key": str(uuid4()),
        }
        with TestClient(app) as client:
            first = client.post("/v1/lila/turns", headers=headers, json=first_payload)
            conflict = client.post("/v1/lila/turns", headers=headers, json=changed_payload)

        assert first.status_code == 200
        assert conflict.status_code == 409
        assert conflict.json()["detail"] == "Idempotency-Key was already used for a different request"
        # A conflicting retry should be rejected before attempting to contact the model.
        assert [item["method"] for item in LocalOpenAICompatibleProvider.requests] == [
            "GET", "POST"
        ]
        inference = LocalOpenAICompatibleProvider.requests[1]
        assert inference["payload"]["model"] == "secondary-local-model"
        store = app.state.lila_store
        messages = asyncio.run(store.load_recent_messages(
            principal_id="e2e-owner", conversation_id="idempotency-model-binding", limit=10
        ))
        assert [item.content for item in messages] == [
            first_payload["message"], "Local Lila reply"
        ]
        assert asyncio.run(store.load_recent_messages(
            principal_id="another-owner", conversation_id="idempotency-model-binding", limit=10
        )) == ()
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)
