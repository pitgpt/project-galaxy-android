"""Verify REF-01 revocations against a retained, independent checkpoint.

The caller supplies the installation and owner from local configuration and
the checkpoint from trusted service state outside the restore set. The caller
must also establish that this state was retained on the same installation.
Matching documents alone cannot establish that after a joint rollback.
"""

import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator


Identifier = Annotated[str, StringConstraints(min_length=1, max_length=256)]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
VerificationStatus = Literal[
    "current", "authority_unavailable", "missing_ledger", "missing_checkpoint",
    "invalid_ledger", "invalid_checkpoint", "scope_mismatch", "stale_ledger", "stale_checkpoint", "digest_mismatch",
]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class RevocationScope(_Record):
    installation_id: Identifier
    owner_id: Identifier


class RevocationTarget(_Record):
    kind: Literal["lesson", "source"]
    namespace: Identifier
    identifier: Identifier


class RevocationEntry(_Record):
    sequence: int = Field(ge=1)
    target: RevocationTarget


class RevocationCheckpoint(_Record):
    version: Literal[1] = 1
    scope: RevocationScope
    sequence: int = Field(ge=0)
    digest: Digest


class RevocationSnapshotBinding(_Record):
    checkpoint: RevocationCheckpoint
    snapshot_digest: Digest
    seal: Digest


class RevocationLedger(_Record):
    version: Literal[1] = 1
    scope: RevocationScope
    entries: tuple[RevocationEntry, ...]

    @model_validator(mode="after")
    def check_sequence(self) -> "RevocationLedger":
        if any(entry.sequence != position for position, entry in enumerate(self.entries, 1)):
            raise ValueError("Revocation ledger requires a contiguous sequence starting at one")
        return self

    def checkpoint(self) -> RevocationCheckpoint:
        """Compute a checkpoint value for the caller to publish independently."""
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        digest = hashlib.sha256(b"lila-ref-01-ledger-v1\0" + canonical.encode("ascii")).hexdigest()
        return RevocationCheckpoint(scope=self.scope, sequence=len(self.entries), digest=digest)


@dataclass(frozen=True)
class RevocationVerification:
    status: VerificationStatus
    revoked: frozenset[RevocationTarget] = frozenset()
    journal: RevocationLedger | None = None

    def covers(self, checkpoint: RevocationCheckpoint) -> bool:
        journal = self.journal
        return (
            self.status == "current" and journal is not None and journal.scope == checkpoint.scope
            and checkpoint.sequence <= len(journal.entries)
            and RevocationLedger(scope=journal.scope, entries=journal.entries[:checkpoint.sequence]).checkpoint()
            == checkpoint
        )

    def allows(self, lesson: RevocationTarget, sources: tuple[RevocationTarget, ...]) -> bool:
        """Check one lesson lineage and its complete, separately resolved source set."""
        return (
            self.status == "current" and lesson.kind == "lesson" and lesson not in self.revoked
            and bool(sources) and all(source.kind == "source" and source not in self.revoked for source in sources)
        )


def verify_revocation_ledger(
    ledger: str | bytes | None,
    trusted_checkpoint: str | bytes | None,
    *,
    expected_scope: RevocationScope,
    authority_retained: bool,
) -> RevocationVerification:
    """Check exact agreement without I/O, activation or repair of either input.

    Integrators must serialize verification and publication with revocation.
    A result covers only the documents supplied at this verification boundary.
    """
    if authority_retained is not True:
        return RevocationVerification("authority_unavailable")
    if ledger is None:
        return RevocationVerification("missing_ledger")
    if trusted_checkpoint is None:
        return RevocationVerification("missing_checkpoint")
    try:
        journal = RevocationLedger.model_validate_json(ledger)
    except ValidationError:
        return RevocationVerification("invalid_ledger")
    try:
        checkpoint = RevocationCheckpoint.model_validate_json(trusted_checkpoint)
    except ValidationError:
        return RevocationVerification("invalid_checkpoint")
    if journal.scope != expected_scope or checkpoint.scope != expected_scope:
        return RevocationVerification("scope_mismatch")
    if len(journal.entries) < checkpoint.sequence:
        return RevocationVerification("stale_ledger")
    if len(journal.entries) > checkpoint.sequence:
        return RevocationVerification("stale_checkpoint")
    if not hmac.compare_digest(journal.checkpoint().digest, checkpoint.digest):
        return RevocationVerification("digest_mismatch")
    return RevocationVerification("current", frozenset(entry.target for entry in journal.entries), journal)
