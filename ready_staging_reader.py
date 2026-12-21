"""Read-only inspection of M01 laboratory staging; not a restore or Core parser."""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import stat

from portable_backup_manifest import Entry, Manifest, NamedStream, VerificationError, verify


class ReadyStagingError(ValueError):
    """Stable refusal code; no partial success, source path or payload in errors."""


@dataclass(frozen=True)
class ReadyStagingReport:
    version: str
    entries: tuple[Entry, ...]
    total_bytes: int
    manifest_sha256: str


def _fail(code: str):
    raise ReadyStagingError(code)


def _object_kind(path: Path, expected: str):
    info = path.lstat()
    # Reject symlinks, special files, and reparse points when stat reports them.
    if (getattr(info, 'st_file_attributes', 0)
            & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)):
        _fail('UNEXPECTED_OBJECT')
    if expected == 'dir':
        if not stat.S_ISDIR(info.st_mode):
            _fail('UNEXPECTED_OBJECT')
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        _fail('UNEXPECTED_OBJECT')
    return info


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            _fail('DUPLICATE_JSON_KEY')
        obj[key] = value
    return obj


def _manifest(raw: bytes) -> Manifest:
    try:
        obj = json.loads(raw.decode('ascii'), object_pairs_hook=_unique_object)
    except (UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, ReadyStagingError):
            raise
        _fail('INVALID_MANIFEST_JSON')
    if (type(obj) is not dict or set(obj) != {'version', 'entries'}
            or type(obj['version']) is not str or type(obj['entries']) is not list):
        _fail('INVALID_MANIFEST_SCHEMA')
    entries = []
    for item in obj['entries']:
        if (type(item) is not dict or set(item) != {'name', 'role', 'size', 'sha256'}
                or type(item['name']) is not str or type(item['role']) is not str
                or type(item['size']) is not int or type(item['sha256']) is not str):
            _fail('INVALID_MANIFEST_SCHEMA')
        entries.append(Entry(**item))
    return Manifest(obj['version'], tuple(entries))


def _root_layout(root: Path):
    _object_kind(root, 'dir')
    names = {p.name for p in root.iterdir()}
    if 'READY' not in names:
        _fail('NOT_READY')
    if names != {'READY', 'manifest.json', 'payload'}:
        _fail('STAGING_LAYOUT_MISMATCH')
    _object_kind(root / 'READY', 'dir')
    if any((root / 'READY').iterdir()):
        _fail('READY_NOT_EMPTY')
    _object_kind(root / 'manifest.json', 'file')
    _object_kind(root / 'payload', 'dir')


def _inventory(payload: Path):
    # Independently enumerate actual directory entries; never open a path taken
    # from the manifest. No traversal through symbolic links or special objects.
    files = {}
    dirs = set()
    pending = [payload]
    while pending:
        parent = pending.pop()
        for path in parent.iterdir():
            name = path.relative_to(payload).as_posix()
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                _object_kind(path, 'dir')
                dirs.add(name)
                pending.append(path)
            else:
                _object_kind(path, 'file')
                files[name] = path
    return files, dirs


def inspect_ready(root: Path) -> ReadyStagingReport:
    """Verify a quiescent staging tree under a trusted local parent.

    READY must be an empty directory, and the complete root and payload inventory
    must match the pinned writer contract. No writes, cleanup, SQLite access, or
    restore. Caller must prevent concurrent changes and supply trusted ancestry;
    lstat checks are not a hostile-filesystem/race or authorization boundary.
    The returned metadata describes this verification only, not future contents.
    """
    try:
        root = Path(root)
        _root_layout(root)
        raw = (root / 'manifest.json').read_bytes()
        manifest = _manifest(raw)
        files, dirs = _inventory(root / 'payload')
        roles = {e.name: e.role for e in manifest.entries}
        if files.keys() - roles.keys():
            _fail('UNDECLARED_SOURCE')
        if roles.keys() - files.keys():
            _fail('MISSING_SOURCE')
        expected_dirs = {'/'.join(e.name.split('/')[:i])
                         for e in manifest.entries for i in range(1, len(e.name.split('/')))}
        if dirs != expected_dirs:
            _fail('STAGED_DIRECTORY_MISMATCH')
        with ExitStack() as stack:
            sources = tuple(NamedStream(name, roles[name],
                                        stack.enter_context(files[name].open('rb')))
                            for name in sorted(files))
            report = verify(manifest, sources)
        # Detect some accidental changes during verification; no race guarantee.
        _root_layout(root)
        if (root / 'manifest.json').read_bytes() != raw:
            _fail('MANIFEST_CHANGED')
        if _inventory(root / 'payload') != (files, dirs):
            _fail('INVENTORY_CHANGED')
        return ReadyStagingReport(report.version, report.entries,
                                  sum(e.size for e in report.entries),
                                  hashlib.sha256(raw).hexdigest())
    except ReadyStagingError:
        raise
    except VerificationError as exc:
        raise ReadyStagingError(str(exc)) from None
    except (OSError, ValueError, TypeError, RecursionError):
        raise ReadyStagingError('STAGING_READ_ERROR') from None
