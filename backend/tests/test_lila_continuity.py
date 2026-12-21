import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from galaxy_backend.lila_core.sqlite_store import LilaStoreIntegrityError, SqliteLilaStore


KEY = b"c" * 32


@pytest.mark.asyncio
async def test_goal_decision_and_checkpoint_share_an_atomic_durable_transition(tmp_path):
    from galaxy_backend.lila_core.continuity import (
        Checkpoint, ContinuityChange, ContinuityConflict, Decision, Goal,
    )

    path = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(path, KEY)
    goal = Goal(title="Catalog the observatory", scope="Local inventory", status="active")
    decision = Decision(
        context="Two catalogs disagree",
        evaluation="The original inventory has source dates",
        intention="Keep the catalog verifiable",
        choice="Use the original inventory",
        action="Compared the manifests",
        result="Confirmed the first page",
        lesson="Check dates before copying",
        goal_id="inventory",
    )
    checkpoint = Checkpoint(focus="First page verified", active_goal_ids=("inventory",))
    changes = (
        ContinuityChange(record_id="inventory", expected_revision=0, value=goal),
        ContinuityChange(record_id="manifest-choice", expected_revision=0, value=decision),
        ContinuityChange(record_id="current", expected_revision=0, value=checkpoint),
    )
    records = await store.update_continuity("owner", changes)
    assert [record.revision for record in records] == [1, 1, 1]
    reopened = SqliteLilaStore(path, KEY)
    assert await reopened.update_continuity("owner", changes) == records
    assert set(await reopened.load_continuity_records("other")) == set()
    assert {record.record_id: record.value for record in await reopened.load_continuity_records("owner")} == {
        "inventory": goal, "manifest-choice": decision, "current": checkpoint,
    }

    with pytest.raises(ContinuityConflict):
        await reopened.update_continuity("owner", (
            ContinuityChange(record_id="inventory", expected_revision=1, value=goal.model_copy(
                update={"progress": "Verified one page"},
            )),
            ContinuityChange(record_id="current", expected_revision=0, value=checkpoint),
        ))
    assert await reopened.load_continuity_records("owner") == await store.load_continuity_records("owner")
    assert {record.revision for record in await reopened.load_continuity_records("owner")} == {1}
    backup = tmp_path / "backup.sqlite3"
    await reopened.backup_to(backup)
    restored = SqliteLilaStore(backup, KEY)
    assert await restored.load_continuity_records("owner") == await reopened.load_continuity_records("owner")


@pytest.mark.asyncio
async def test_procedural_self_model_requires_matching_live_memory_and_degrades_after_archive(tmp_path):
    from galaxy_backend.lila_core.continuity import ContinuityChange, ContinuityConflict, SelfModelFact
    from galaxy_backend.lila_core.memory import MemoryEvidence, MemoryMetadata, MemorySnippet

    store = SqliteLilaStore(tmp_path / "core.sqlite3", KEY)
    evidence = MemoryEvidence(conversation_id="proof", sequence=1)
    statement = "Verify registry dates before catalog import"
    await store.append_turn(
        principal_id="owner", conversation_id="proof", user_message=statement, assistant_message="Recorded",
    )
    await store.save_memory(principal_id="owner", memory=MemorySnippet(
        memory_id="procedure", content=statement, metadata=MemoryMetadata(
            kind="fact", subject="procedure", observed_at_ms=0, confidence=1.0,
            layer="procedural", evidence=(evidence,),
        ),
    ))
    fact = SelfModelFact(
        domain="procedure", statement=statement, status="evidence_backed",
        memory_ids=("procedure",), evidence=(evidence,),
    )
    with pytest.raises(ContinuityConflict):
        await store.update_continuity("owner", (ContinuityChange(
            record_id="invented", expected_revision=0, value=fact.model_copy(update={"statement": "Invented"}),
        ),))
    await store.update_continuity("owner", (ContinuityChange(record_id="procedure", expected_revision=0, value=fact),))
    assert (await store.load_self_model("owner")).records[0].value.status == "evidence_backed"
    await store.set_memory_state(principal_id="owner", memory_id="procedure", state="archived")
    assert (await store.load_self_model("owner")).records[0].value.status == "unknown"
    assert (await store.get_continuity_record("owner", "procedure")).value.status == "evidence_backed"


@pytest.mark.asyncio
async def test_core_reopens_last_committed_checkpoint_after_process_death(tmp_path):
    from galaxy_backend.lila_core.continuity import Checkpoint, ContinuityChange

    path = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(path, KEY)
    original = await store.update_continuity("owner", (
        ContinuityChange(record_id="current", expected_revision=0, value=Checkpoint(focus="Committed")),
    ))
    interrupted_update = """
import os
import sys
from galaxy_backend.lila_core.continuity import Checkpoint, ContinuityRevision
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore

store = SqliteLilaStore(sys.argv[1], b"c" * 32)
connection = store._connect()
connection.execute("BEGIN IMMEDIATE")
store._write_continuity_revision(connection, store._owner_key("owner"), ContinuityRevision(
    record_id="current", revision=2, recorded_at_ms=1, value=Checkpoint(focus="Uncommitted"),
))
os._exit(41)
"""
    result = subprocess.run([sys.executable, "-B", "-c", interrupted_update, str(path)], timeout=15)
    assert result.returncode == 41
    recovered = SqliteLilaStore(path, KEY)
    assert (await recovered.load_self_model("owner")).records == original


@pytest.mark.asyncio
async def test_self_model_detects_missing_active_goal_in_checkpoint(tmp_path):
    from galaxy_backend.lila_core.continuity import Checkpoint, ContinuityChange, Goal

    path = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(path, KEY)
    await store.update_continuity("owner", (
        ContinuityChange(record_id="linked", expected_revision=0, value=Goal(
            title="Catalog", scope="Local inventory", status="active",
        )),
        ContinuityChange(record_id="current", expected_revision=0, value=Checkpoint(active_goal_ids=("linked",))),
    ))
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("DELETE FROM lila_continuity_revisions WHERE record_key=?", (
            store._resource_key("continuity", "linked", 80),
        ))
    with pytest.raises(LilaStoreIntegrityError):
        await store.load_self_model("owner")
    with pytest.raises(LilaStoreIntegrityError):
        await store.backup_to(tmp_path / "inconsistent.sqlite3")
