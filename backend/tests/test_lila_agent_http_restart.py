"""Rehearse a forced Windows Core process stop during a real authorized task."""

import asyncio
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import time

import httpx
import pytest

from galaxy_backend.lila_core.agent_execution import AgentExecution
from galaxy_backend.lila_core.agent_planning import AgentPlanProposal
from galaxy_backend.lila_core.agent_tasks import AgentGoal, TaskState
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.local_auth import LocalTokenStore


_SERVER = """
import json
from pathlib import Path
import socket
import sys
import time
import uvicorn
from galaxy_backend.config import Settings
from galaxy_backend.lila_core import agent_execution
from galaxy_backend.main import create_app

data = Path(sys.argv[1])
if sys.argv[2] == "interrupt":
    observe = agent_execution.observe_workspace

    def interrupt_at_second_step(root, tool, arguments, **options):
        if arguments.path == "second.txt":
            (data / "second-dispatched").touch()
            time.sleep(20)
        return observe(root, tool, arguments, **options)

    agent_execution.observe_workspace = interrupt_at_second_step

settings = Settings(
    openai_api_key=None, auth_jwks_url="", auth_issuer="", auth_audience="",
    safety_identifier_hmac_key=None, allowed_voices=frozenset(), allowed_character_ids=frozenset(),
    lila_database_path=str(data / "core.sqlite3"), lila_storage_encryption_key=b"r" * 32,
    lila_local_auth_database_path=str(data / "auth.sqlite3"),
    lila_agent_workspaces_json=json.dumps({"owner": {"test": str(data / "workspace")}}),
)
with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    port_record = data / f"port-{sys.argv[2]}"
    temporary_port = port_record.with_suffix(".tmp")
    temporary_port.write_text(str(listener.getsockname()[1]), encoding="ascii")
    temporary_port.replace(port_record)
    uvicorn.Server(uvicorn.Config(
        create_app(settings=settings), lifespan="on", access_log=False,
    )).run(sockets=[listener])
"""


def _wait(predicate, *, process, timeout=15, interval=0.1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        assert process.poll() is None, "Disposable Core exited early"
        result = predicate()
        if result:
            return result
        time.sleep(interval)
    pytest.fail("Disposable Core did not reach expected state")


@contextmanager
def _server(data, phase, token):
    backend = Path(__file__).resolve().parents[1]
    with (data / f"server-{phase}.log").open("w+b") as output, subprocess.Popen(
        [sys.executable, "-B", "-c", _SERVER, str(data), phase],
        cwd=backend, stdout=output, stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as process:
        try:
            port_record = data / f"port-{phase}"
            port = _wait(
                lambda: port_record.read_text(encoding="ascii") if port_record.exists() else None,
                process=process,
            )
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", headers={"Authorization": f"Bearer {token}"},
                trust_env=False, timeout=3,
            ) as client:
                def ready():
                    try:
                        return client.get("/health").status_code == 200
                    except httpx.TransportError:
                        return False

                _wait(ready, process=process)
                yield client, process
        except Exception:
            output.seek(0)
            print(output.read(3000).decode(errors="replace"))
            raise
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)


@pytest.mark.skipif(
    os.name != "nt" or not os.getenv("LILA_TEST_AGENT_PROCESS_RESTART"),
    reason="Opt-in Windows HTTP process rehearsal",
)
def test_core_recovers_interrupted_http_execution_without_replaying_verified_step(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    _, token = LocalTokenStore(tmp_path / "auth.sqlite3").issue("owner", ttl_seconds=300, new_database=True)
    paths = ["first.txt", "second.txt"]
    for path in paths:
        (root / path).write_text(f"fixture {path}", encoding="ascii")

    async def seed():
        store = SqliteLilaStore(tmp_path / "core.sqlite3", b"r" * 32)
        executor = AgentExecution(store, {"owner": {"test": root}})
        task = await store.create_agent_task("owner", "rehearsal", AgentGoal(
            objective="Verify both file fingerprints", autonomy="A1", workspace_id="test",
            deliverables=["Two fingerprints"], acceptance=paths,
            evidence=[{"path": path, "check": "sha256"} for path in paths],
        ))
        task = await store.advance_agent_task("owner", task.task_id, task.revision, TaskState.PLANNING)
        return await executor.save_plan("owner", task, AgentPlanProposal(steps=[{
            "id": path, "tool_id": "workspace.read", "tool_version": 1, "arguments": {"path": path},
            "expected_result": "Fingerprint", "verification": "sha256", "timeout_seconds": 4,
        } for path in paths]))

    task = asyncio.run(seed())
    route = f"/v1/lila/tasks/{task.task_id}"
    with _server(tmp_path, "interrupt", token) as (client, process):
        client.post(f"{route}/approvals", json={
            "decision": "approve", "revision": task.revision, "digest": task.plan.digest, "ttl_seconds": 120,
        }).raise_for_status()
        _wait((tmp_path / "second-dispatched").exists, process=process)
        interrupted = client.get(route).raise_for_status().json()
        assert interrupted["state"] == "running" and interrupted["active_step"] == "second.txt"
        assert [item["step_id"] for item in interrupted["checkpoints"]] == ["first.txt"]
        first_pid = process.pid

    with _server(tmp_path, "resume", token) as (client, process):
        assert process.pid != first_pid

        def completed():
            response = client.get(route).raise_for_status().json()
            return response if response["state"] == "completed" else None

        result = _wait(completed, process=process, timeout=24, interval=1)
        events = client.get(f"{route}/events").raise_for_status().json()
        assert [item["step_id"] for item in result["checkpoints"]] == paths
        assert [event["active_step"] for event in events].count("first.txt") == 1
        assert any(event["state"] == "interrupted" for event in events)
