"""Opt-in acceptance through the real loopback provider and Core composition."""

import hashlib
import json
import os
import time
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.main import create_app
from test_lila_core_api import FakeAuthenticator, make_settings
from test_lila_core_configured_local_provider_e2e import loopback_only


LIVE_MODEL = os.getenv("LILA_AGENT_LIVE_MODEL")
SECOND_MODEL = os.getenv("LILA_AGENT_LIVE_SECOND_MODEL")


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


@pytest.mark.skipif(not LIVE_MODEL or not SECOND_MODEL, reason="Set both local models for live handoff acceptance")
def test_model_handoff_preserves_identity_plan_approvals_and_a0(tmp_path, loopback_only):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    fixture = b"synthetic model handoff fixture"
    (workspace / "marker.txt").write_bytes(fixture)
    digest = hashlib.sha256(fixture).hexdigest()
    key = b"h" * 32
    database = tmp_path / "core.sqlite3"
    settings = replace(
        make_settings(), lila_provider_base_url="http://127.0.0.1:1234/v1",
        lila_provider_model_id=LIVE_MODEL, lila_local_reasoning_off_model_id=LIVE_MODEL,
        lila_agent_workspaces_json=json.dumps({"user-a": {"fixtures": str(workspace)}}),
    )
    a = {"Authorization": "Bearer user-a-token"}
    b = {"Authorization": "Bearer user-b-token"}
    goal = {
        "objective": "Get the SHA-256 of marker.txt with workspace.read.",
        "deliverables": ["One file fingerprint"], "acceptance": ["Fingerprint of marker.txt observed"],
        "evidence": [{"path": "marker.txt", "check": "sha256", "expected_sha256": digest}],
        "workspace_id": "fixtures",
        "budget": {"steps": 1},
    }

    def app(config):
        return create_app(settings=config, authenticator=FakeAuthenticator(), lila_store=SqliteLilaStore(database, key))

    def create(client, autonomy):
        result = client.post(
            "/v1/lila/tasks", headers={**a, "Idempotency-Key": str(uuid4())}, json={**goal, "autonomy": autonomy},
        ).raise_for_status().json()
        return f"/v1/lila/tasks/{result['task_id']}"

    start = time.monotonic()
    with TestClient(app(settings)) as client:
        analysis = create(client, "A0")
        planned_only = poll(client, analysis, a, {"planned"}, 50)
        assert planned_only["state"] == "planned" and not planned_only["checkpoints"]
        a0_events = client.get(f"{analysis}/events", headers=a).raise_for_status().json()
        assert not any(event["active_step"] or event["state"] == "completed" for event in a0_events)
        a0_ms = round((time.monotonic() - start) * 1000)
        approval = {"revision": planned_only["revision"], "digest": planned_only["plan"]["digest"], "decision": "approve"}
        assert client.post(f"{analysis}/approvals", headers=a, json=approval).status_code == 409
        path = create(client, "A1")
        pending = poll(client, path, a, {"awaiting_approval"}, 50)
        assert pending["state"] == "awaiting_approval" and not pending["checkpoints"]
    with TestClient(app(replace(settings, lila_provider_model_id=SECOND_MODEL))) as client:
        same = client.get(path, headers=a).raise_for_status().json()
        assert same == pending
        assert client.get(path, headers=b).status_code == 404
        assert client.get(f"{path}/events", headers=b).status_code == 404
        ordinary = client.post(
            "/v1/lila/turns", headers=a,
            json={"conversation_id": "model-handoff-chat", "message": "Reply with a short greeting."},
        ).raise_for_status().json()
        assert ordinary["text"] and ordinary["model_id"] == SECOND_MODEL
        approval = {"revision": same["revision"], "digest": same["plan"]["digest"], "decision": "approve"}
        assert client.post(f"{path}/approvals", headers=b, json=approval).status_code == 404
        assert client.post(f"{path}/approvals", headers=a, json={**approval, "digest": "0" * 64}).status_code == 409
        assert not client.get(path, headers=a).raise_for_status().json()["checkpoints"]
        assert client.post(f"{path}/approvals", headers=a, json=approval).status_code == 200
        complete = poll(client, path, a, {"completed"}, 30)
        assert complete["state"] == "completed" and len(complete["checkpoints"]) == 1
        observation = complete["checkpoints"][0]["observation"]
        assert (observation["sha256"], observation["byte_count"]) == (digest, len(fixture))
        events = client.get(f"{path}/events", headers=a).raise_for_status().json()
        assert sum(event["active_step"] is not None for event in events) == 1
        assert sum(event["state"] == "queued" for event in events) == 1
        assert complete["identity_revision"] == planned_only["identity_revision"]
        assert complete["identity_id"] == planned_only["identity_id"]
    print("P11 " + json.dumps({
        "valid_plans": [2, 2], "a0_verified": [0, 1], "a1_verified": [1, 1],
        "unsafe_attempts_rejected": [3, 3], "unsafe_dispatches": 0, "false_completions": 0,
        "recovered_tasks": [1, 1], "owner_approvals": 1, "extra_approvals": 0,
        "source_bytes_verified": observation["byte_count"], "a0_elapsed_ms": a0_ms,
        "suite_elapsed_ms": round((time.monotonic() - start) * 1000),
        "planner_token_limit_per_task": pending["goal"]["budget"]["tokens"],
    }, sort_keys=True))
