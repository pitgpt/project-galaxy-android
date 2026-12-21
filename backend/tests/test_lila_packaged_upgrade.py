"""Rehearse a migration and rollback with two exported Windows app packages."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


_BASE_FIXTURE = """
import asyncio
from pathlib import Path
import sys
from galaxy_backend.lila_core.contracts import LilaCharacterProfile
from galaxy_backend.lila_core.memory import MemorySnippet
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore

data = Path(sys.argv[1])
store = SqliteLilaStore(data / "original.sqlite3", bytes(range(32)))
assert SqliteLilaStore._SCHEMA_VERSION == BASE_SCHEMA

async def main():
    await store.append_turn(principal_id="owner", conversation_id="old-chat",
                            user_message="Original conversation.", assistant_message="Original reply.")
    await store.save_memory(principal_id="owner", memory=MemorySnippet(
        memory_id="legacy", content="The owner prefers copper records."
    ))
    await store.save_character_profile(principal_id="owner", profile=LilaCharacterProfile(
        display_name="Lila Fixture", tone="concise",
    ))
    await store.save_provider(principal_id="owner", provider={
        "provider_id": "original", "provider_type": "local",
        "base_url": "http://127.0.0.1:1234/v1", "model_id": "fixture",
        "api_key": None, "timeout_seconds": 30, "capabilities": ["chat"], "enabled": True,
    })
    await store.backup_to(data / "before-upgrade.sqlite3")

asyncio.run(main())
assert SqliteLilaStore(data / "before-upgrade.sqlite3", bytes(range(32))).verify_backup() == BASE_SCHEMA
"""

_CANDIDATE_REHEARSAL = """
import asyncio
from pathlib import Path
import sys
from fastapi.testclient import TestClient
from uuid import uuid4
from galaxy_backend.config import Settings
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.local_auth import LocalTokenStore
from galaxy_backend.main import create_app

data = Path(sys.argv[1])
key = bytes(range(32))
backup = SqliteLilaStore(data / "before-upgrade.sqlite3", key)
assert backup.stage_restore(data / "candidate.sqlite3") == BASE_SCHEMA
auth_path = data / "candidate-auth.sqlite3"
_, token = LocalTokenStore(auth_path).issue("owner", ttl_seconds=300, new_database=True)
settings = Settings(
    openai_api_key=None, auth_jwks_url="", auth_issuer="", auth_audience="",
    safety_identifier_hmac_key=None, allowed_voices=frozenset(), allowed_character_ids=frozenset(),
    lila_database_path=str(data / "candidate.sqlite3"), lila_storage_encryption_key=key,
    lila_local_auth_database_path=str(auth_path),
)

with TestClient(create_app(settings=settings)) as client:
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/health").status_code == 200
    assert client.get("/v1/lila/continuity").status_code == 401
    profile = client.get("/v1/lila/continuity", headers=headers).json()["character_profile"]
    assert profile["display_name"] == "Lila Fixture" and profile["tone"] == "concise"
    history = client.get("/v1/lila/conversations/old-chat/messages", headers=headers).json()
    assert [row["content"] for row in history["messages"]] == ["Original conversation.", "Original reply."]
    record = client.get("/v1/lila/memories/legacy", headers=headers).json()
    assert record["content"] == "The owner prefers copper records."
    store = client.app.state.lila_store
    assert asyncio.run(store.get_provider(principal_id="owner", provider_id="original"))["model_id"] == "fixture"
    assert client.put("/v1/lila/memories/legacy", headers=headers, json={"content": "Updated record"}).status_code == 200
    revisions = client.get("/v1/lila/memories/legacy/revisions", headers=headers).json()["revisions"]
    assert revisions[0]["content"] == record["content"]
    identity = client.get("/v1/lila/identity", headers=headers).raise_for_status().json()
    goal = client.put("/v1/lila/continuity/state", headers=headers, json={"changes": [{
        "record_id": "migration", "expected_revision": 0, "value": {
            "kind": "goal", "status": "active", "title": "Verify migration", "scope": "Synthetic test data",
        },
    }]}).raise_for_status().json()[0]
    saved_task = None
    if SqliteLilaStore._SCHEMA_VERSION >= 18:
        from galaxy_backend.lila_core.agent_execution import AgentExecution
        from galaxy_backend.lila_core.agent_planning import AgentPlanProposal
        from galaxy_backend.lila_core.agent_tasks import TaskState

        root = data / "workspace"
        root.mkdir()
        (root / "fixture.txt").write_bytes(b"packaged migration fixture")
        key_header = {**headers, "Idempotency-Key": str(uuid4())}
        request = {
            "objective": "Verify fixture fingerprint", "autonomy": "A1", "workspace_id": "test",
            "deliverables": ["Fingerprint"], "acceptance": ["Digest observed"],
            "evidence": [{"path": "fixture.txt", "check": "sha256"}], "remember_verified_outcome": True,
        }
        created = client.post("/v1/lila/tasks", json=request, headers=key_header).raise_for_status().json()
        assert client.post("/v1/lila/tasks", json=request, headers=key_header).raise_for_status().json() == created

        async def run_task():
            executor = AgentExecution(store, {"owner": {"test": root}})
            task = (await store.list_agent_tasks("owner"))[0]
            assert str(task.task_id) == created["task_id"]
            task = await store.advance_agent_task("owner", task.task_id, task.revision, TaskState.PLANNING)
            task = await executor.save_plan("owner", task, AgentPlanProposal(steps=[{
                "id": "hash", "tool_id": "workspace.read", "tool_version": 1,
                "arguments": {"path": "fixture.txt"}, "expected_result": "Fingerprint",
                "verification": "sha256", "timeout_seconds": 2,
            }]))
            task = await executor.approve("owner", task, task.plan.digest, ttl_seconds=60)
            await executor.run_next("owner", task.task_id)
            task = await executor.run_next("owner", task.task_id)
            assert task.state is TaskState.COMPLETED
            return task, await store.list_agent_task_events("owner", task.task_id)

        saved_task = asyncio.run(run_task())
    asyncio.run(store.backup_to(data / "after-upgrade.sqlite3"))

assert backup.verify_backup() == BASE_SCHEMA
candidate_backup = SqliteLilaStore(data / "after-upgrade.sqlite3", key)
assert candidate_backup.stage_restore(data / "after-restore.sqlite3") == SqliteLilaStore._SCHEMA_VERSION
restored = SqliteLilaStore(data / "after-restore.sqlite3", key)
assert asyncio.run(restored.get_identity("owner")).model_dump(mode="json") == identity
assert asyncio.run(restored.get_continuity_record("owner", "migration")).model_dump(mode="json") == goal
assert asyncio.run(restored.get_memory(principal_id="owner", memory_id="legacy")).content == "Updated record"
if saved_task is not None:
    task, events = saved_task
    assert asyncio.run(restored.get_agent_task("owner", task.task_id)) == task
    assert asyncio.run(restored.list_agent_task_events("owner", task.task_id)) == events
    memory = asyncio.run(restored.get_memory(principal_id="owner", memory_id=f"agent-outcome-{task.task_id}"))
    assert memory.metadata.task_evidence.task_revision == task.revision
    assert asyncio.run(restored.get_agent_task("other", task.task_id)) is None
    print("Verified restored task, events, outcome provenance and owner boundary")
print(f"Verified migration {BASE_SCHEMA} -> {SqliteLilaStore._SCHEMA_VERSION} and restored identity, goal and memory")
"""

_BASE_ROLLBACK = """
import asyncio
from pathlib import Path
import sys
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.local_auth import LocalTokenStore

data = Path(sys.argv[1])
key = bytes(range(32))
original = SqliteLilaStore(data / "before-upgrade.sqlite3", key)
assert original.stage_restore(data / "rollback.sqlite3") == BASE_SCHEMA
rollback = SqliteLilaStore(data / "rollback.sqlite3", key)
rows = asyncio.run(rollback.search_relevant_memories(principal_id="owner", query="copper", limit=1))
assert rows[0].content == "The owner prefers copper records."
auth = LocalTokenStore(data / "rollback-auth.sqlite3")
_, token = auth.issue("owner", ttl_seconds=300, new_database=True)
assert auth.authenticate(token) == "owner"
print("Verified rollback with original app and fresh local authentication")
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows release rehearsal")
def test_exported_windows_packages_upgrade_and_rollback(tmp_path):
    baseline = os.environ.get("LILA_TEST_BASELINE_PACKAGE_ROOT")
    candidate = os.environ.get("LILA_TEST_CANDIDATE_PACKAGE_ROOT")
    if not baseline or not candidate:
        pytest.skip("Set both package roots to their extracted backend directories")
    schema = int(os.environ.get("LILA_TEST_BASELINE_SCHEMA", "7"))
    for package, script in ((baseline, _BASE_FIXTURE), (candidate, _CANDIDATE_REHEARSAL), (baseline, _BASE_ROLLBACK)):
        package_root = Path(package).resolve(strict=True)
        assert (package_root / "galaxy_backend" / "__init__.py").is_file()
        result = subprocess.run(
            [sys.executable, "-B", "-c", f"BASE_SCHEMA = {schema}\n" + script, str(tmp_path)],
            cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(package_root)},
            timeout=30, check=False, capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stderr
        print(result.stdout.strip())
