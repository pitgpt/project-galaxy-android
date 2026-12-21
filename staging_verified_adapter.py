"""M01 laboratory acceptance summary, not a Core or restore API."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import hmac
from pathlib import Path
import re
from typing import Literal

from portable_backup_manifest import CONTRACT_VERSION
from ready_staging_reader import ReadyStagingError, ReadyStagingReport, inspect_ready


class Status(str, Enum):
    NOT_READY = 'NOT_READY'
    INVALID = 'INVALID'
    VALIDATED = 'VALIDATED'


class Reason(str, Enum):
    READY_MISSING = 'READY_MISSING'
    STAGING_INVALID = 'STAGING_INVALID'
    READER_FAILURE = 'READER_FAILURE'
    EXPECTED_DIGEST_INVALID = 'EXPECTED_DIGEST_INVALID'
    DIGEST_MISMATCH = 'DIGEST_MISMATCH'
    VERIFIED = 'VERIFIED'


@dataclass(frozen=True)
class AcceptanceSummary:
    status: Status
    reason: Reason
    manifest_sha256: str | None = None
    restore_authorized: Literal[False] = field(default=False, init=False)


_DIGEST = re.compile(r'[0-9a-f]{64}', re.ASCII)


def _valid_digest(value: object) -> bool:
    return type(value) is str and _DIGEST.fullmatch(value) is not None


def summarize_staging(
    root: Path, *, expected_manifest_sha256: str | None = None
) -> AcceptanceSummary:
    """Freshly inspect the entire staging on every call; never reuse a report.

    If supplied, expected_manifest_sha256 pins the exact manifest bytes (not
    parsed/canonical JSON). The caller must obtain this pin independently if
    identity matters. No pin means internal consistency only. A trusted,
    quiescent tree is required throughout the call, as for the pinned reader.
    No result is a restore authorization or a guarantee about future bytes.
    No filesystem names, payload, raw exception text or per-entry metadata
    cross this boundary. Only a successful inspection exposes its digest.
    """
    if expected_manifest_sha256 is not None and not _valid_digest(expected_manifest_sha256):
        return AcceptanceSummary(Status.INVALID, Reason.EXPECTED_DIGEST_INVALID)
    try:
        report = inspect_ready(root)
        if (type(report) is not ReadyStagingReport
                or report.version != CONTRACT_VERSION
                or not _valid_digest(report.manifest_sha256)):
            return AcceptanceSummary(Status.INVALID, Reason.READER_FAILURE)
        digest = report.manifest_sha256
        if (expected_manifest_sha256 is not None
                and not hmac.compare_digest(digest, expected_manifest_sha256)):
            return AcceptanceSummary(Status.INVALID, Reason.DIGEST_MISMATCH)
        return AcceptanceSummary(Status.VALIDATED, Reason.VERIFIED, digest)
    except ReadyStagingError as exc:
        # Never pass exception messages to callers, even for known errors.
        if exc.args == ('NOT_READY',):
            return AcceptanceSummary(Status.NOT_READY, Reason.READY_MISSING)
        return AcceptanceSummary(Status.INVALID, Reason.STAGING_INVALID)
    except Exception:
        # Unexpected inspection failures are not evidence of validation.
        # Process-control exceptions (KeyboardInterrupt/SystemExit) propagate.
        return AcceptanceSummary(Status.INVALID, Reason.READER_FAILURE)
