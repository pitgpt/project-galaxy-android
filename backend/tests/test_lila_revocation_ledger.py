import json

import pytest

from galaxy_backend.lila_core.revocation_ledger import (
    RevocationCheckpoint, RevocationEntry, RevocationLedger, RevocationScope, RevocationTarget, verify_revocation_ledger,
)


SCOPE = RevocationScope(installation_id="windows-installation-1", owner_id="owner-1")
LESSON = RevocationTarget(kind="lesson", namespace="workspace", identifier="revoked-lesson")
SOURCE = RevocationTarget(kind="source", namespace="chat", identifier="revoked-source")
INDEPENDENT_LESSON = RevocationTarget(kind="lesson", namespace="chat", identifier="independent-lesson")
INDEPENDENT_SOURCE = RevocationTarget(kind="source", namespace="chat", identifier="independent-source")


def ledger(*targets, scope=SCOPE):
    return RevocationLedger(scope=scope, entries=tuple(
        RevocationEntry(sequence=index, target=target) for index, target in enumerate(targets, 1)
    ))


def verify(journal, checkpoint, *, scope=SCOPE, authority_retained=True):
    return verify_revocation_ledger(
        journal.model_dump_json() if isinstance(journal, RevocationLedger) else journal,
        checkpoint.model_dump_json() if isinstance(checkpoint, RevocationCheckpoint) else checkpoint,
        expected_scope=scope, authority_retained=authority_retained,
    )


@pytest.mark.parametrize("revoked", [LESSON, SOURCE])
def test_current_ledger_rejects_revocation_and_allows_an_independent_lesson(revoked):
    journal = ledger(revoked)
    result = verify(journal, journal.checkpoint())
    assert result.status == "current"
    assert not result.allows(LESSON, (INDEPENDENT_SOURCE,) if revoked == LESSON else (INDEPENDENT_SOURCE, SOURCE))
    assert result.allows(INDEPENDENT_LESSON, (INDEPENDENT_SOURCE,))
    assert not result.allows(INDEPENDENT_LESSON, ())
    assert not result.allows(INDEPENDENT_LESSON, (LESSON,))
    assert not result.allows(INDEPENDENT_SOURCE, (INDEPENDENT_SOURCE,))


def test_missing_inputs_and_stale_sequence_fail_closed():
    before = ledger(LESSON)
    after = ledger(LESSON, SOURCE)
    cases = (
        (None, after.checkpoint(), "missing_ledger"),
        (after, None, "missing_checkpoint"),
        (after, before.checkpoint(), "stale_checkpoint"),
        (before, after.checkpoint(), "stale_ledger"),
    )
    for journal, checkpoint, expected in cases:
        result = verify(journal, checkpoint)
        assert result.status == expected
        assert not result.allows(INDEPENDENT_LESSON, (INDEPENDENT_SOURCE,))


@pytest.mark.parametrize("scope", [
    RevocationScope(installation_id="windows-installation-2", owner_id="owner-1"),
    RevocationScope(installation_id="windows-installation-1", owner_id="owner-2"),
])
def test_ledger_and_checkpoint_must_match_the_local_installation_and_owner(scope):
    local = ledger(LESSON)
    foreign = ledger(LESSON, scope=scope)
    assert verify(foreign, foreign.checkpoint()).status == "scope_mismatch"
    assert verify(local, foreign.checkpoint()).status == "scope_mismatch"
    assert verify(local, local.checkpoint(), scope=scope).status == "scope_mismatch"


def test_matching_rolled_back_pair_cannot_substitute_for_retained_authority():
    old = ledger()
    result = verify(old, old.checkpoint(), authority_retained=False)
    assert result.status == "authority_unavailable"
    assert not result.allows(INDEPENDENT_LESSON, (INDEPENDENT_SOURCE,))


def test_malformed_gapped_and_tampered_journals_fail_closed():
    journal = ledger(LESSON, SOURCE)
    checkpoint = journal.checkpoint()
    gap = journal.model_dump(mode="json")
    gap["entries"][1]["sequence"] = 3
    assert verify(json.dumps(gap), checkpoint).status == "invalid_ledger"
    assert verify("{broken", checkpoint).status == "invalid_ledger"
    assert verify(journal, "{broken").status == "invalid_checkpoint"
    assert verify(ledger(SOURCE, LESSON), checkpoint).status == "digest_mismatch"


def test_explicit_empty_current_journal_and_separate_namespaces():
    empty = ledger()
    assert empty.checkpoint().sequence == 0
    assert verify(empty, empty.checkpoint()).allows(INDEPENDENT_LESSON, (INDEPENDENT_SOURCE,))
    same_id_other_namespace = RevocationTarget(kind="source", namespace="workspace", identifier=SOURCE.identifier)
    journal = ledger(SOURCE)
    assert verify(journal, journal.checkpoint()).allows(INDEPENDENT_LESSON, (same_id_other_namespace,))
