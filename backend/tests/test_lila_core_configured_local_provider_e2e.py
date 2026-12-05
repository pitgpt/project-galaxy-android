"""Core streaming over local TCP with a controlled or real model server.

Set LILA_LIVE_LOCAL_BASE_URL and LILA_LIVE_LOCAL_MODEL_ID to run this test
against an already-started local Ollama, LM Studio, or llama.cpp server.
No provider is launched, downloaded, or silently substituted by this test.
"""

import asyncio
from contextlib import AsyncExitStack
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import socket
from threading import Event, Thread
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
import uvicorn
from fastapi import HTTPException
from fastapi.testclient import TestClient

from galaxy_backend.config import Settings
from galaxy_backend.main import create_app


STORE_KEY = bytes.fromhex(
    "3031323334353637383961626364656630313233343536373839616263646566"
)


class LiveLocalAuthenticator:
    def authenticate(self, token):
        if token not in {"live-local-test-owner", "another-owner"}:
            raise HTTPException(status_code=401, detail="Invalid or expired access token")
        return token


def _settings(tmp_path, base_url, model_id, api_key=None):
    return Settings(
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
        lila_provider_api_key=api_key,
        lila_database_path=str(tmp_path / "lila-live-local.sqlite3"),
        lila_storage_encryption_key=STORE_KEY,
        lila_provider_timeout_seconds=120,
    )


@pytest.fixture
def live_settings(tmp_path):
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

    return _settings(tmp_path, base_url, model_id, os.getenv("LILA_LIVE_LOCAL_API_KEY") or None)


@pytest.fixture
def stalled_provider(tmp_path):
    peer_closed = Event()

    class StalledProvider(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n')
            self.wfile.flush()
            self.connection.settimeout(8)
            try:
                if self.connection.recv(1) == b"":
                    peer_closed.set()
            except ConnectionResetError:
                peer_closed.set()
            except TimeoutError:
                pass

        def log_message(self, _format, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), StalledProvider) as provider:
        worker = Thread(target=provider.serve_forever, daemon=True)
        worker.start()
        try:
            yield _settings(tmp_path, f"http://127.0.0.1:{provider.server_port}/v1", "fixture"), peer_closed
        finally:
            provider.shutdown()
            worker.join(timeout=2)


def test_authenticated_core_uses_real_configured_local_model_and_persists_turn(live_settings):
    model_id = live_settings.lila_provider_model_id
    app = create_app(settings=live_settings, authenticator=LiveLocalAuthenticator())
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
        assert "event: error" not in response.text
        frames = response.text.strip().split("\n\n")
        deltas = [json.loads(frame.split("\ndata: ", 1)[1])["text"]
                  for frame in frames if frame.startswith("event: delta\n")]
        assert deltas
        assert frames[-1].startswith("event: completed\n")
        completed = json.loads(frames[-1].split("\ndata: ", 1)[1])["response"]
        assert completed["provider_id"] == "live-local"
        assert completed["model_id"] == model_id
        provider_key = os.getenv("LILA_LIVE_LOCAL_API_KEY")
        if provider_key:
            assert provider_key not in response.text

    restarted = create_app(settings=live_settings, authenticator=LiveLocalAuthenticator())
    history_path = f"/v1/lila/conversations/{payload['conversation_id']}/messages"
    with TestClient(restarted) as client:
        history = client.get(history_path, headers=headers)
        assert history.status_code == 200
        messages = history.json()["messages"]
        assert [item["role"] for item in messages] == ["user", "assistant"]
        assert messages[0]["content"] == payload["message"]
        assert messages[1]["content"] == completed["text"]
        assert messages[1]["provider_id"] == "live-local"
        assert messages[1]["model_id"] == model_id

        other = client.get(history_path, headers={"Authorization": "Bearer another-owner"})
        assert other.status_code == 200
        assert other.json()["messages"] == []


@pytest.mark.parametrize("provider_case", ["stalled_provider", "live_settings"])
def test_disconnecting_from_core_closes_local_stream_without_committing(request, provider_case):
    configured = request.getfixturevalue(provider_case)
    if provider_case == "stalled_provider":
        settings, peer_closed = configured
    else:
        settings, peer_closed = configured, None

    async def run():
        upstream_turns = []

        async def record_upstream(response):
            if response.request.method == "POST":
                upstream_turns.append(response)

        async with AsyncExitStack() as stack:
            upstream = await stack.enter_async_context(httpx.AsyncClient(
                trust_env=False, event_hooks={"response": [record_upstream]}
            ))
            listener = stack.enter_context(socket.socket())
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            app = create_app(
                settings=settings,
                authenticator=LiveLocalAuthenticator(),
                http_client=upstream,
            )
            server = uvicorn.Server(uvicorn.Config(app, lifespan="on", access_log=False))
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        if task.done():
                            await task
                            pytest.fail("Core did not start")
                        await asyncio.sleep(0.01)

                payload = {
                    "conversation_id": "cancel-" + uuid4().hex,
                    "message": "Write a detailed 1,000-word story in English about a lighthouse keeper.",
                }
                headers = {
                    "Authorization": "Bearer live-local-test-owner",
                    "Idempotency-Key": str(uuid4()),
                }
                async with httpx.AsyncClient(
                    base_url=f"http://127.0.0.1:{port}", timeout=settings.lila_provider_timeout_seconds,
                    trust_env=False,
                ) as client:
                    async with client.stream(
                        "POST", "/v1/lila/turns/stream", headers=headers, json=payload,
                    ) as stream:
                        assert stream.status_code == 200
                        lines = stream.aiter_lines()
                        assert await anext(lines) == "event: delta"
                        assert json.loads((await anext(lines)).removeprefix("data: "))["text"]
                        assert len(upstream_turns) == 1
                        assert not upstream_turns[0].is_closed

                    async with asyncio.timeout(5):
                        while not upstream_turns[0].is_closed:
                            await asyncio.sleep(0.01)
                    if peer_closed is not None:
                        assert await asyncio.to_thread(peer_closed.wait, 2)

                    replay = await client.post("/v1/lila/turns/stream", headers=headers, json=payload)
                    assert replay.status_code == 200
                    assert "event: error" in replay.text
                    assert json.loads(replay.text.strip().split("\ndata: ", 1)[1])["status"] == 409
                    assert len(upstream_turns) == 1
                    history = await client.get(
                        f"/v1/lila/conversations/{payload['conversation_id']}/messages",
                        headers=headers,
                    )
                    assert history.status_code == 200
                    assert history.json()["messages"] == []
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, timeout=10)

    asyncio.run(run())


def test_local_provider_read_timeout_does_not_commit_partial_output(stalled_provider):
    settings, peer_closed = stalled_provider
    app = create_app(
        settings=replace(settings, lila_provider_timeout_seconds=1),
        authenticator=LiveLocalAuthenticator(),
    )
    headers = {
        "Authorization": "Bearer live-local-test-owner",
        "Idempotency-Key": str(uuid4()),
    }
    payload = {"conversation_id": "read-timeout", "message": "Read-timeout regression"}
    with TestClient(app) as client:
        response = client.post("/v1/lila/turns/stream", headers=headers, json=payload)
        assert response.status_code == 200
        assert "event: delta" in response.text
        assert "event: completed" not in response.text
        assert "event: error" in response.text
        terminal = response.text.strip().split("\n\n")[-1]
        assert json.loads(terminal.split("\ndata: ", 1)[1]) == {
            "status": 503,
            "detail": "Lila model provider is temporarily unavailable",
        }
        assert peer_closed.wait(2)
        history = client.get("/v1/lila/conversations/read-timeout/messages", headers=headers)
        assert history.status_code == 200
        assert history.json()["messages"] == []
