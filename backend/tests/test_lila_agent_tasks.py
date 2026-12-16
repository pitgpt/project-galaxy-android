import asyncio
import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from galaxy_backend.lila_core.agent_tasks import AgentGoal, TaskConflict, TaskState
from galaxy_backend.lila_core.agent_execution import AgentExecution
from galaxy_backend.lila_core.agent_planning import AgentPlanProposal
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.main import create_app
from test_lila_core_api import FakeAuthenticator, FakeHttpClient, make_settings


@pytest.mark.asyncio
async def test_successful_read_with_wrong_owner_digest_cannot_complete(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "fixture.txt").write_bytes(b"actual fixture")
    store = SqliteLilaStore(tmp_path / "store.sqlite3", b"v" * 32)
    executor = AgentExecution(store, {"owner": {"test": root}})
    goal = AgentGoal(
        objective="Verify expected file", autonomy="A1", workspace_id="test",
        deliverables=["Digest"], acceptance=["Matches the owner digest"],
        evidence=[{"path": "fixture.txt", "check": "sha256", "expected_sha256": "0" * 64}],
    )
    task = await store.create_agent_task("owner", "verification", goal)
    task = await store.advance_agent_task("owner", task.task_id, task.revision, TaskState.PLANNING)
    task = await executor.save_plan("owner", task, AgentPlanProposal(steps=[{
        "id": "hash", "tool_id": "workspace.read", "tool_version": 1,
        "arguments": {"path": "fixture.txt"}, "expected_result": "Matches the owner digest",
        "verification": "sha256", "timeout_seconds": 2,
    }]))
    task = await executor.approve("owner", task, task.plan.digest, ttl_seconds=60)
    task = await executor.run_next("owner", task.task_id)
    assert task.state is TaskState.VERIFYING
    result = await executor.run_next("owner", task.task_id)
    assert result.state is TaskState.FAILED and result.error_code == "verification"
    reopened = SqliteLilaStore(tmp_path / "store.sqlite3", b"v" * 32)
    experiences = await reopened.list_experiences("owner")
    assert len(experiences) == 1
    experience = experiences[0]
    assert experience.source_id == result.task_id
    assert experience.source_revision == result.revision
    assert experience.identity_id == result.identity_id
    assert experience.assessment == "discrepancy"
    assert experience.checks[0].expected_sha256 == "0" * 64
    assert experience.checks[0].observed_sha256 == result.checkpoints[0].observation.sha256
    assert experience.checks[0].assessment == "mismatch"
    assert not await reopened.list_experiences("another-owner")
    backup = tmp_path / "backup.sqlite3"
    await reopened.backup_to(backup)
    assert await SqliteLilaStore(backup, b"v" * 32).list_experiences("owner") == experiences

KEY = b"\x31" * 32


def test_experience_api_exposes_only_authenticated_owner_outcomes(tmp_path):
    store = SqliteLilaStore(tmp_path / "core.sqlite3", KEY)

    async def record():
        goal = AgentGoal(objective="Review a fixture", deliverables=["Review"], acceptance=["Review returned"])
        task = await store.create_agent_task("user-a", "review", goal)
        return await store.cancel_agent_task("user-a", task.task_id, task.revision)

    outcome = asyncio.run(record())
    app = create_app(
        settings=make_settings(), authenticator=FakeAuthenticator(),
        http_client=FakeHttpClient(), lila_store=store,
    )
    with TestClient(app) as client:
        path = "/v1/lila/experiences"
        assert client.get(path).status_code == 401
        response = client.get(path, headers={"Authorization": "Bearer user-a-token"})
        assert response.status_code == 200
        assert [(item["source_id"], item["assessment"]) for item in response.json()] == [
            (str(outcome.task_id), "inconclusive"),
        ]
        other = client.get(path, headers={"Authorization": "Bearer user-b-token"})
        assert other.status_code == 200
        assert other.json() == []
        reflection = f"{path}/{response.json()[0]['experience_id']}/reflection"
        assert client.get(reflection, headers={"Authorization": "Bearer user-a-token"}).status_code == 404
        assert client.post(reflection, headers={"Authorization": "Bearer user-b-token"}).status_code == 404
        first = client.post(reflection, headers={"Authorization": "Bearer user-a-token"})
        assert first.status_code == 200
        assert first.json()["findings"] == ["missing_verification", "cause_unconfirmed"]
        second = client.post(reflection, headers={"Authorization": "Bearer user-a-token"})
        assert second.json() == first.json()


def test_goal_forbids_client_owned_identity_and_permissions():
    for field in ("principal_id", "identity_revision", "grants", "workspace_root"):
        with pytest.raises(ValidationError):
            AgentGoal.model_validate({
                "objective": "Inventory fixtures", "deliverables": ["Inventory"],
                "acceptance": ["All names accounted for"], field: "claimed",
            })


@pytest.mark.asyncio
async def test_task_revisions_survive_backup_and_are_owner_scoped(tmp_path):
    database = tmp_path / "core.sqlite3"
    backup = tmp_path / "backup.sqlite3"
    store = SqliteLilaStore(database, KEY)
    goal = AgentGoal(
        objective="Inventory synthetic fixture directory", deliverables=["Inventory"],
        acceptance=["All fixture names accounted for"],
    )
    a, b = await asyncio.gather(*(
        store.create_agent_task("owner", "create-1", goal) for _ in range(2)
    ))
    assert a == b
    identity = await store.get_identity("owner")
    assert (a.identity_id, a.identity_revision) == (identity.identity_id, identity.revision)
    with pytest.raises(TaskConflict):
        await store.create_agent_task(
            "owner", "create-1", goal.model_copy(update={"objective": "Different"})
        )
    assert await store.get_agent_task("other", a.task_id) is None
    assert not await store.list_agent_tasks("other")
    assert not await store.list_agent_task_events("other", a.task_id)
    with pytest.raises(TaskConflict):
        await store.advance_agent_task("owner", a.task_id, a.revision, TaskState.COMPLETED)

    planned, rival = await asyncio.gather(
        store.advance_agent_task("owner", a.task_id, a.revision, TaskState.PLANNING),
        store.advance_agent_task("owner", a.task_id, a.revision, TaskState.CANCELLED),
        return_exceptions=True,
    )
    assert sum(isinstance(item, TaskConflict) for item in (planned, rival)) == 1
    current = await store.get_agent_task("owner", a.task_id)
    assert current.revision == 2
    assert current.goal == goal
    assert await store.list_agent_tasks("owner") == (current,)
    assert await store.list_agent_task_events("owner", a.task_id, after=1) == (current,)
    assert await asyncio.to_thread(store.backup_existing_to, backup) == SqliteLilaStore._SCHEMA_VERSION
    assert await SqliteLilaStore(backup, KEY).get_agent_task("owner", a.task_id) == current
    with closing(sqlite3.connect(backup)) as connection:
        rows = connection.execute("SELECT ciphertext FROM lila_agent_task_revisions").fetchall()
    assert len(rows) == 2
    assert goal.objective.encode() not in backup.read_bytes()


def test_task_api_requires_authenticated_owner_and_revisions(tmp_path):
    app = create_app(
        settings=make_settings(),
        authenticator=FakeAuthenticator(), http_client=FakeHttpClient(),
        lila_store=SqliteLilaStore(tmp_path / "core.sqlite3", KEY),
    )
    a = {"Authorization": "Bearer user-a-token", "Idempotency-Key": str(uuid4())}
    b = {"Authorization": "Bearer user-b-token"}
    goal = {
        "objective": "Inventory synthetic fixtures", "deliverables": ["Inventory"],
        "acceptance": ["All names accounted for"],
    }
    base = "/v1/lila/tasks"
    with TestClient(app) as client:
        assert client.get(base).status_code == 401
        response = client.post(base, headers=a, json=goal)
        assert response.status_code == 201
        snapshot = response.json()
        task = f"{base}/{snapshot['task_id']}"
        assert client.post(base, headers=a, json=goal).json() == snapshot
        assert client.get(base, headers=b).json() == []
        assert client.get(task, headers=b).status_code == 404
        assert client.get(f"{task}/events", headers=b).status_code == 404
        assert client.post(f"{task}/cancel", headers=b, json={"revision": 1}).status_code == 404
        cancelled = client.post(f"{task}/cancel", headers=a, json={"revision": 1})
        assert cancelled.status_code == 200 and cancelled.json()["state"] == "cancelled"
        assert client.post(f"{task}/cancel", headers=a, json={"revision": 1}).status_code == 409
        assert [x["state"] for x in client.get(f"{task}/events", headers=a).json()] == ["created", "cancelled"]
