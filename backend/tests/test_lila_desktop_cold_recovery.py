"""Opt-in Desktop recovery through real Core and separate synthetic processes."""

import io
import json
import os
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from desktop.lila_windows.client import ConnectionSettings, LilaClient
from desktop.lila_windows.cold_recovery import RecoveryAttempt, RecoveryScope, check_saved_response
from desktop.lila_windows.route_draft_slots import Scope
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.local_auth import LocalTokenStore
from galaxy_backend.main import create_app
from test_lila_provider_registry import KEY, make_settings, run

ORIGIN = "http://127.0.0.1:18800"
CHAT, OWNER, PROVIDER, MODEL = "test-chat", "test-owner", "test-provider", "test-model"
ANSWER = "Оригинальный тестовый ответ"



def child(stage: str, scratch: Path):
    auth, saved_path = scratch / "auth.sqlite3", scratch / "attempt.json"
    store = SqliteLilaStore(scratch / "core.sqlite3", KEY)
    if stage != "check":
        installation = run(store.provision_recovery_installation())
        _, token = LocalTokenStore(auth).issue(OWNER, ttl_seconds=120, new_database=True)
        fd = os.open(scratch / "fixture-token", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(token)
    else:
        installation = run(store.recovery_installation())
        token = (scratch / "fixture-token").read_text(encoding="utf-8")
    assert installation is not None
    wire, generations, recovered = [], [], None

    async def upstream(request):
        if request.method == "GET" and request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": MODEL}]})
        assert request.method == "POST" and request.url.path == "/v1/chat/completions"
        generations.append(request.url.path)
        return httpx.Response(200, json={"choices": [{"message": {"content": ANSWER}}]})

    settings = replace(
        make_settings(), lila_database_path=str(scratch / "core.sqlite3"),
        lila_local_auth_database_path=str(auth), lila_provider_id=PROVIDER,
        lila_provider_model_id=MODEL, lila_provider_base_url=ORIGIN + "/v1",
    )
    fixture = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
    core = create_app(settings=settings, http_client=fixture, lila_store=store,
                      recovery_installation_id=installation)
    with TestClient(core) as api:
        try:
            def opener(request, timeout):
                path = urlsplit(request.full_url).path
                wire.append([request.method, path])
                response = api.request(request.method, path, headers=dict(request.header_items()),
                                       content=request.data)
                if response.status_code >= 400:
                    raise HTTPError(request.full_url, response.status_code, "synthetic fixture",
                                    response.headers, io.BytesIO(response.content))
                return io.BytesIO(response.content)

            client = LilaClient(ConnectionSettings(ORIGIN), opener=opener)
            client.connect_local(token)
            if stage != "check":
                key = str(uuid4())
                scope = RecoveryScope(ORIGIN, **client.get_scoped_recovery_context(CHAT))
                with saved_path.open("x", encoding="utf-8") as file:
                    json.dump(asdict(RecoveryAttempt(scope, key)), file)
                if stage == "sent":
                    response = api.post("/v1/lila/turns/stream", headers={
                        "Authorization": "Bearer " + token, "Idempotency-Key": key,
                    }, json={"conversation_id": CHAT, "message": "synthetic request", "model_id": MODEL})
                    assert response.status_code == 200 and "event: completed" in response.text
            else:
                persisted = json.loads(saved_path.read_text(encoding="utf-8"))
                key = persisted["key"]
                attempt = RecoveryAttempt(RecoveryScope(**persisted["scope"]), key)
                view = Scope(1, CHAT)
                wire.clear()
                result = check_saved_response(client, view, attempt)
                recovered = result.text_for(client, view, attempt)
                assert result.status == ("completed" if recovered else "unknown")
                assert json.loads(saved_path.read_text(encoding="utf-8")) == persisted
        finally:
            api.portal.call(fixture.aclose)
    print(json.dumps({"pid": os.getpid(), "wire": wire, "generations": len(generations),
                      "recovered": recovered, "key": key}))


@pytest.mark.parametrize("sent", [True, False], ids=["saved-response", "before-send"])
def test_desktop_reopens_exact_original_without_resending(tmp_path, sent):
    here = Path(__file__).resolve()
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, (here.parents[2], here.parents[1], here.parent)))}

    def stage(name):
        p = subprocess.run([sys.executable, "-B", str(here), name, str(tmp_path)],
                           env=env, text=True, capture_output=True, timeout=25)
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout.splitlines()[-1])

    first = stage("sent" if sent else "unsent")
    second = stage("check")
    assert first["pid"] != second["pid"]
    assert first["key"] == second["key"]
    assert first["generations"] == int(sent)
    assert second["generations"] == 0
    assert second["recovered"] == (ANSWER if sent else None)
    assert second["wire"] == [
        ["GET", f"/v1/lila/conversations/{CHAT}/recovery-context"],
        ["GET", f"/v1/lila/conversations/{CHAT}/recovery/{first['key']}"],
    ]


if __name__ == "__main__":
    child(sys.argv[1], Path(sys.argv[2]))
