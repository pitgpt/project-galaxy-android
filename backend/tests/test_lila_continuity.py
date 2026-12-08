import pytest

from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore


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
