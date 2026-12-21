"""Read-only multi-candidate entry point for the pinned M01 laboratory operator.

Input is a bounded JSON array on stdin, not a Core backup or report format.
One existing operator call per accepted descriptor; no restore or staging writes.
"""
from __future__ import annotations

import sys
if __name__ == '__main__':
    sys.dont_write_bytecode = True

from dataclasses import asdict, dataclass, field
import json
import re
from typing import Literal

from readonly_backup_operator import inspect_operator
from staging_report_summary import REPORT_CONTRACT_VERSION, OperatorSummary

MAX_INPUT_BYTES = 65536
MAX_CANDIDATES = 16
MAX_PATH_CHARS = 4096
MAX_VERSION_CHARS = 128
_DIGEST = re.compile(r'[0-9a-f]{64}', re.ASCII)
_FIELDS = frozenset(('staging', 'contract_version', 'expected_manifest_sha256'))


@dataclass(frozen=True)
class Candidate:
    staging: str
    contract_version: str
    expected_manifest_sha256: str | None = None


@dataclass(frozen=True)
class CandidateResult:
    candidate_number: int
    version_group: int
    contract_version: str | None
    version_supported: bool
    expected_manifest_sha256: str | None
    summary: OperatorSummary


@dataclass(frozen=True)
class HandoffReport:
    batch_status: str
    reason: str
    candidates: tuple[CandidateResult, ...] = ()
    restore_authorized: Literal[False] = field(default=False, init=False)


def _invalid() -> HandoffReport:
    return HandoffReport('INPUT_INVALID', 'INVALID_CANDIDATE_INPUT')


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result


def _reject_number(value):
    raise ValueError('number not supported')


def _valid(c: Candidate) -> bool:
    return (type(c) is Candidate and type(c.staging) is str and
            0 < len(c.staging) <= MAX_PATH_CHARS and '\x00' not in c.staging and
            not any(0xD800 <= ord(ch) <= 0xDFFF for ch in c.staging) and
            type(c.contract_version) is str and
            0 < len(c.contract_version) <= MAX_VERSION_CHARS and
            (c.expected_manifest_sha256 is None or
             (type(c.expected_manifest_sha256) is str and
              _DIGEST.fullmatch(c.expected_manifest_sha256) is not None)))


def inspect_candidates(candidates: tuple[Candidate, ...]) -> HandoffReport:
    """All-or-nothing input admission; independent sequential reports thereafter.

    Candidate numbers identify input positions, not paths. Version groups preserve
    equality/difference even for unknown selectors, without echoing their text.
    Exact duplicate descriptors are rejected before any operator call. Aliases or
    different selectors/pins are separate descriptors, not deduplicated by digest.
    """
    if (type(candidates) is not tuple or not 1 <= len(candidates) <= MAX_CANDIDATES
            or not all(_valid(c) for c in candidates)
            or len(set(candidates)) != len(candidates)):
        return _invalid()
    groups: dict[str, int] = {}
    results = []
    for number, c in enumerate(candidates, 1):
        group = groups.setdefault(c.contract_version, len(groups) + 1)
        supported = c.contract_version == REPORT_CONTRACT_VERSION
        try:
            summary = inspect_operator(c.staging, contract_version=c.contract_version,
                                       expected_manifest_sha256=c.expected_manifest_sha256)
        except Exception:
            # Never include exception strings or retry. Continue other candidates.
            summary = OperatorSummary('REPORT_UNAVAILABLE', 'OPERATOR_FAILURE',
                                      'Отчёт недоступен', 'Не удалось получить отчёт оператора.')
        results.append(CandidateResult(number, group,
                       REPORT_CONTRACT_VERSION if supported else None, supported,
                       c.expected_manifest_sha256, summary))
    return HandoffReport('COMPLETED', 'CANDIDATES_PROCESSED', tuple(results))


def inspect_input(raw: bytes) -> HandoffReport:
    """Bounded in-memory parser of the service input, not a producer wire change."""
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_INPUT_BYTES:
        return _invalid()
    try:
        obj = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object,
                         parse_int=_reject_number, parse_float=_reject_number,
                         parse_constant=_reject_number)
        if type(obj) is not list or not 1 <= len(obj) <= MAX_CANDIDATES:
            return _invalid()
        if any(type(row) is not dict or row.keys() != _FIELDS for row in obj):
            return _invalid()
        candidates = tuple(Candidate(**row) for row in obj)
    except (ValueError, RecursionError, TypeError):
        return _invalid()
    return inspect_candidates(candidates)


def main(argv=None) -> int:
    """One JSON on stdout; 0 means processed, 64 means rejected input, never restore."""
    args = sys.argv[1:] if argv is None else argv
    if args:
        report = _invalid()
    else:
        try:
            raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        except (OSError, AttributeError, ValueError):
            report = _invalid()
        else:
            report = inspect_input(raw)
    print(json.dumps(asdict(report), ensure_ascii=True, separators=(',', ':')))
    return 0 if report.batch_status == 'COMPLETED' else 64


if __name__ == '__main__':
    raise SystemExit(main())
