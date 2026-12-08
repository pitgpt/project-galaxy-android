"""Opt-in acceptance through the real loopback provider and Core composition."""

import hashlib
import os
import time
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.main import create_app
from test_lila_core_api import FakeAuthenticator, make_settings


LIVE_MODEL = os.getenv("LILA_AGENT_LIVE_MODEL")


def poll(client, path, headers, states, timeout_seconds):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        response = client.get(path, headers=headers)
        assert response.status_code == 200
        record = response.json()
        if record["state"] in states | {"failed", "cancelled", "outcome_unknown"}:
            return record
        time.sleep(1)
    pytest.fail("Core task did not reach the expected lifecycle state")


@pytest.mark.skipif(not LIVE_MODEL, reason="Set LILA_AGENT_LIVE_MODEL to a configured loopback model")
def test_real_model_plans_and_core_verifies_workspace_steps(tmp_path):
    import json

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "README.md").write_bytes(b"synthetic Core acceptance fixture")
    store = SqliteLilaStore(tmp_path / "core.sqlite3", b"v" * 32)
    settings = replace(
        make_settings(), lila_provider_base_url="http://127.0.0.1:1234/v1",
        lila_provider_model_id=LIVE_MODEL, lila_local_reasoning_off_model_id=LIVE_MODEL,
        lila_agent_workspaces_json=json.dumps({"user-a": {"fixtures": str(workspace)}}),
    )
    app = create_app(settings=settings, authenticator=FakeAuthenticator(), lila_store=store)
    auth = {"Authorization": "Bearer user-a-token"}
    checksum = hashlib.sha256(b"synthetic Core acceptance fixture").hexdigest()
    goal = {
        "objective": "First list the workspace root with workspace.inspect, then checksum README.md with workspace.read.",
        "deliverables": ["Directory listing evidence", "README.md checksum"],
        "acceptance": ["All fixture names are observed", "The checksum matches the expected file"],
        "evidence": [{"path": ".", "check": "directory"},
                     {"path": "README.md", "check": "sha256", "expected_sha256": checksum}],
        "autonomy": "A1", "workspace_id": "fixtures", "budget": {"steps": 2, "seconds": 90},
    }
    with TestClient(app) as client:
        assert client.get("/v1/lila/tasks/workspaces", headers=auth).json() == ["fixtures"]
        create = client.post("/v1/lila/tasks", headers={**auth, "Idempotency-Key": str(uuid4())}, json=goal)
        assert create.status_code == 201
        task = f"/v1/lila/tasks/{create.json()['task_id']}"
        plan = poll(client, task, auth, {"awaiting_approval"}, 50)
        assert plan["state"] == "awaiting_approval", plan
        assert len(plan["plan"]["steps"]) == 2 and not plan["checkpoints"]
        approve = client.post(
            f"{task}/approvals", headers=auth,
            json={"revision": plan["revision"], "digest": plan["plan"]["digest"], "decision": "approve"},
        )
        assert approve.status_code == 200
        result = poll(client, task, auth, {"completed"}, 30)
        assert result["state"] == "completed", result
        assert [step["observation"]["sha256"] for step in result["checkpoints"] if step["observation"]["sha256"]] == [checksum]
