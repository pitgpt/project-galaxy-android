"""M01 read-only entry point: trusted local roots + bounded candidate descriptors.

Not a security sandbox. Roots and their trees must be local, dedicated to staging,
quiescent, and protected against concurrent mutation; see README-READINESS.md.
"""
from __future__ import annotations

import sys
if __name__ == '__main__':
    sys.dont_write_bytecode = True

import argparse
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import stat

from operator_candidate_handoff import (
    Candidate, HandoffReport, MAX_CANDIDATES, MAX_INPUT_BYTES, inspect_candidates,
)

MAX_ROOTS = 16
MAX_COMPONENTS = 32
MAX_TREE_OBJECTS = 8192
_SEGMENT = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}', re.ASCII)
_VERSION = re.compile(r'[A-Za-z0-9_.-]{1,128}', re.ASCII)
_DIGEST = re.compile(r'[0-9a-f]{64}', re.ASCII)
_RESERVED = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)),
             *(f'LPT{i}' for i in range(1, 10))}
_FIELDS = {'root', 'staging', 'contract_version', 'expected_manifest_sha256'}

EXIT_COMPLETED = 0
EXIT_INPUT = 64
EXIT_POLICY = 65
EXIT_UNAVAILABLE = 30


@dataclass(frozen=True)
class ReadinessReport:
    status: str
    reason: str
    candidate_number: int | None = None
    report: HandoffReport | None = None
    restore_authorized: bool = field(default=False, init=False)


class _Refusal(Exception):
    def __init__(self, code: str):
        self.code = code


def _deny(code):
    raise _Refusal(code)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _deny('INPUT_DUPLICATE_KEY')
        result[key] = value
    return result


def _reject_number(_):
    _deny('INPUT_SCHEMA_INVALID')


def _bounded_int(value):
    if len(value) > 2:
        _deny('INPUT_SCHEMA_INVALID')
    return int(value)


def _parts(value):
    if type(value) is not str or not 1 <= len(value) <= 4096:
        _deny('PATH_INVALID')
    parts = value.split('/')
    if len(parts) > MAX_COMPONENTS or any(
            not _SEGMENT.fullmatch(p) or p.endswith('.') or
            p.split('.')[0].upper() in _RESERVED for p in parts):
        _deny('PATH_INVALID')
    return parts


def _parse(raw):
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_INPUT_BYTES:
        _deny('INPUT_SIZE_INVALID')
    try:
        rows = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique,
                          parse_int=_bounded_int, parse_float=_reject_number,
                          parse_constant=_reject_number)
    except (ValueError, RecursionError, TypeError):
        _deny('INPUT_JSON_INVALID')
    if type(rows) is not list or not 1 <= len(rows) <= MAX_CANDIDATES:
        _deny('INPUT_SCHEMA_INVALID')
    for row in rows:
        if (type(row) is not dict or row.keys() != _FIELDS or
                type(row['root']) is not int or
                type(row['contract_version']) is not str or
                not _VERSION.fullmatch(row['contract_version']) or
                (row['expected_manifest_sha256'] is not None and
                 (type(row['expected_manifest_sha256']) is not str or
                  not _DIGEST.fullmatch(row['expected_manifest_sha256'])))):
            _deny('INPUT_SCHEMA_INVALID')
    return rows


def _info(path):
    try:
        info = path.lstat()
    except (OSError, ValueError, UnicodeError):
        _deny('PATH_UNAVAILABLE')
    if (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0)
            & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)):
        _deny('PATH_LINK_FORBIDDEN')
    return info


def _directory(path):
    info = _info(path)
    if not stat.S_ISDIR(info.st_mode):
        _deny('PATH_NOT_DIRECTORY')
    return info


def _root(value):
    # Reject UNC/device spellings before any filesystem operation. Local mapped
    # drives/mounts are an external operator precondition, not proved by syntax.
    if (type(value) is not str or not value or len(value) > 4096 or
            '\x00' in value or value.startswith(('//', '\\\\')) or
            any(0xD800 <= ord(c) <= 0xDFFF for c in value)):
        _deny('ROOT_INVALID')
    p = Path(value)
    if not p.is_absolute() or p == Path(p.anchor) or '..' in p.parts:
        _deny('ROOT_INVALID')
    if os.name == 'nt' and (not re.fullmatch(r'[A-Za-z]:', p.drive) or
                            any(not _SEGMENT.fullmatch(x) or x.endswith('.') or
                                x.split('.')[0].upper() in _RESERVED
                                for x in p.parts[1:])):
        _deny('ROOT_INVALID')
    # Walk ancestors without resolve(), which would silently follow links.
    for parent in reversed(p.parents):
        _directory(parent)
    info = _directory(p)
    return p, info


def _same_mount(path, info, device):
    try:
        mounted = os.path.ismount(path)
    except (OSError, ValueError, UnicodeError):
        _deny('PATH_UNAVAILABLE')
    if info.st_dev != device or mounted:
        _deny('PATH_MOUNT_FORBIDDEN')


def _tree_preflight(path, device):
    # Metadata only: do not open payload or manifest. The existing reader remains
    # the sole verifier of content. Reject unexpected object kinds and mount
    # crossings even in incomplete staging, before the child is launched.
    pending = [path]
    count = 0
    try:
        while pending:
            directory = pending.pop()
            with os.scandir(directory) as entries:
                for entry in entries:
                    count += 1
                    if count > MAX_TREE_OBJECTS:
                        _deny('TREE_LIMIT_EXCEEDED')
                    p = Path(entry.path)
                    info = _info(p)
                    _same_mount(p, info, device)
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(p)
                    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        _deny('PATH_OBJECT_FORBIDDEN')
    except (OSError, ValueError, UnicodeError):
        _deny('PATH_UNAVAILABLE')


def _candidate(row, roots):
    index = row['root']
    if not 1 <= index <= len(roots):
        _deny('ROOT_NOT_ALLOWED')
    parts = _parts(row['staging'])
    p, rootinfo = roots[index - 1]
    for part in parts:
        p = p / part
        info = _directory(p)
        _same_mount(p, info, rootinfo.st_dev)
    _tree_preflight(p, rootinfo.st_dev)
    return (Candidate(str(p), row['contract_version'], row['expected_manifest_sha256']),
            (info.st_dev, info.st_ino))


def inspect_allowed(raw: bytes, *, allowed_roots: tuple[str, ...]) -> ReadinessReport:
    """All-or-nothing admission, then one existing handoff call; no retry."""
    try:
        rows = _parse(raw)
    except _Refusal as exc:
        return ReadinessReport('INPUT_INVALID', exc.code)
    if type(allowed_roots) is not tuple or not 1 <= len(allowed_roots) <= MAX_ROOTS:
        return ReadinessReport('POLICY_REJECTED', 'ROOT_CONFIG_INVALID')
    try:
        roots = tuple(_root(value) for value in allowed_roots)
        identities = [(s.st_dev, s.st_ino) for _, s in roots]
        if (any(not s.st_ino for _, s in roots) or len(set(identities)) != len(roots) or
                any(a == b or a in b.parents or b in a.parents
                    for i, (a, _) in enumerate(roots) for b, _ in roots[i+1:])):
            _deny('ROOT_CONFIG_INVALID')
    except _Refusal as exc:
        return ReadinessReport('POLICY_REJECTED', exc.code)
    candidates = []
    seen = set()
    for number, row in enumerate(rows, 1):
        try:
            candidate, identity = _candidate(row, roots)
            if not identity[1]:
                _deny('PATH_IDENTITY_UNAVAILABLE')
            if identity in seen:
                _deny('CANDIDATE_DUPLICATE')
            seen.add(identity)
            candidates.append(candidate)
        except _Refusal as exc:
            return ReadinessReport('POLICY_REJECTED', exc.code, number)
    try:
        result = inspect_candidates(tuple(candidates))
        if (type(result) is not HandoffReport or result.batch_status != 'COMPLETED'
                or result.restore_authorized is not False):
            return ReadinessReport('REPORT_UNAVAILABLE', 'HANDOFF_REJECTED')
    except Exception:
        return ReadinessReport('REPORT_UNAVAILABLE', 'HANDOFF_FAILURE')
    return ReadinessReport('COMPLETED', 'CANDIDATES_PROCESSED', report=result)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _deny('ARGUMENTS_INVALID')


def main(argv=None):
    parser = _Parser(add_help=False, allow_abbrev=False)
    parser.add_argument('--allow-root', action='append', required=True)
    try:
        args = parser.parse_args(argv)
        raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    except _Refusal as exc:
        result = ReadinessReport('INPUT_INVALID', exc.code)
    except (OSError, AttributeError, ValueError):
        result = ReadinessReport('INPUT_INVALID', 'INPUT_READ_FAILED')
    else:
        result = inspect_allowed(raw, allowed_roots=tuple(args.allow_root))
    print(json.dumps(asdict(result), ensure_ascii=True, separators=(',', ':')))
    return {'COMPLETED': EXIT_COMPLETED, 'INPUT_INVALID': EXIT_INPUT,
            'POLICY_REJECTED': EXIT_POLICY, 'REPORT_UNAVAILABLE': EXIT_UNAVAILABLE}[result.status]


if __name__ == '__main__':
    raise SystemExit(main())
