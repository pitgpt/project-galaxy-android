from uuid import UUID

import pytest

from galaxy_backend.lila_core import revocation_service_state as service_state
from galaxy_backend.lila_core.revocation_ledger import RevocationEntry, RevocationLedger, RevocationScope, RevocationTarget
from galaxy_backend.lila_core.revocation_service_state import RevocationServiceState, RevocationStateError


SCOPE = RevocationScope(installation_id="installation-1", owner_id="owner-1")
OPERATION = UUID("7a909a9d-c7d4-40a8-a485-c6aac59ba910")
REVOKED = RevocationTarget(kind="source", namespace="chat-turn", identifier="turn-4")
SOURCE = RevocationTarget(kind="source", namespace="chat-turn", identifier="turn-5")
LESSON = RevocationTarget(kind="lesson", namespace="chat", identifier="lesson-1")


class SimulatedInterruption(Exception):
    pass


def open_authority(directory):
    return RevocationServiceState(directory, SCOPE)


@pytest.mark.parametrize("boundary", ["intent", "journal", "projection", "checkpoint"])
def test_restart_finishes_exactly_the_intended_revocation(tmp_path, monkeypatch, boundary):
    authority = open_authority(tmp_path)
    authority.enroll(RevocationLedger(scope=SCOPE, entries=()))
    applied = {}
    projection_calls = []

    def project(operation, targets):
        projection_calls.append(operation)
        applied.setdefault(operation, targets)

    def interrupted_projection(operation, targets):
        project(operation, targets)
        if boundary == "projection":
            raise SimulatedInterruption

    publish = service_state._publish

    def interrupted_publication(path, payload):
        publish(path, payload)
        if path == authority.ledger_path:
            phase = "journal"
        else:
            phase = "intent" if '"pending":null' not in payload else "checkpoint"
        if phase == boundary:
            raise SimulatedInterruption

    with monkeypatch.context() as patch:
        patch.setattr(service_state, "_publish", interrupted_publication)
        with pytest.raises(SimulatedInterruption):
            authority.revoke(OPERATION, lambda: (REVOKED,), interrupted_projection)

    recovered = open_authority(tmp_path)
    with recovered.verified(authority_retained=True) as verification:
        assert verification.status == ("current" if boundary == "checkpoint" else "authority_unavailable")
        assert not verification.allows(LESSON, (REVOKED,))

    checkpoint = recovered.recover(project)
    assert checkpoint.sequence == 1 and applied == {OPERATION: (REVOKED,)}
    expected_calls = 2 if boundary == "projection" else 1
    assert projection_calls == [OPERATION] * expected_calls
    assert recovered.recover(project) == checkpoint
    assert projection_calls == [OPERATION] * expected_calls
    with recovered.verified(authority_retained=True) as verification:
        assert not verification.allows(LESSON, (REVOKED,))
        assert verification.allows(LESSON, (SOURCE,))


def test_unexplained_advance_cannot_be_promoted_on_restart(tmp_path):
    authority = open_authority(tmp_path)
    authority.enroll(RevocationLedger(scope=SCOPE, entries=()))
    advanced = RevocationLedger(scope=SCOPE, entries=(RevocationEntry(sequence=1, target=REVOKED),))
    authority.ledger_path.write_text(advanced.model_dump_json(), encoding="utf-8")
    with authority.verified(authority_retained=True) as verification:
        assert verification.status == "stale_checkpoint"
        assert not verification.allows(LESSON, (SOURCE,))
    with pytest.raises(RevocationStateError, match="without a durable intent"):
        authority.recover(lambda *_: pytest.fail("No projection is authorized"))


def test_intent_cannot_repair_a_different_journal(tmp_path, monkeypatch):
    authority = open_authority(tmp_path)
    authority.enroll(RevocationLedger(scope=SCOPE, entries=(RevocationEntry(sequence=1, target=SOURCE),)))
    publish = service_state._publish

    def interrupt_after_intent(path, payload):
        publish(path, payload)
        raise SimulatedInterruption

    with monkeypatch.context() as patch:
        patch.setattr(service_state, "_publish", interrupt_after_intent)
        with pytest.raises(SimulatedInterruption):
            authority.revoke(OPERATION, lambda: (REVOKED,), lambda *_: pytest.fail("Unexpected projection"))

    different = RevocationLedger(scope=SCOPE, entries=(RevocationEntry(sequence=1, target=REVOKED),))
    authority.ledger_path.write_text(different.model_dump_json(), encoding="utf-8")
    with pytest.raises(RevocationStateError, match="Journal prefix"):
        open_authority(tmp_path).recover(lambda *_: pytest.fail("Unexpected projection"))


def test_missing_checkpoint_cannot_be_reenrolled_from_the_remaining_journal(tmp_path):
    authority = open_authority(tmp_path)
    journal = RevocationLedger(scope=SCOPE, entries=())
    authority.enroll(journal)
    authority.checkpoint_path.unlink()
    with authority.verified(authority_retained=True) as verification:
        assert not verification.allows(LESSON, (SOURCE,))
    with pytest.raises(RevocationStateError, match="already present"):
        authority.enroll(journal)


def test_validation_failure_precedes_publication_and_projection(tmp_path):
    authority = open_authority(tmp_path)
    checkpoint = authority.enroll(RevocationLedger(scope=SCOPE, entries=()))

    def validate_targets():
        raise ValueError("Wrong lesson revision")

    with pytest.raises(ValueError, match="Wrong lesson revision"):
        authority.revoke(OPERATION, validate_targets, lambda *_: pytest.fail("Unexpected projection"))
    assert authority.recover(lambda *_: pytest.fail("Unexpected projection")) == checkpoint
