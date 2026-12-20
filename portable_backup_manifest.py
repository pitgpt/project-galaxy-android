"""M01 normalized input verifier, NOT a Core archive parser or restore API."""

from dataclasses import dataclass
import hashlib
import hmac
import re
from typing import BinaryIO

# This version belongs ONLY to this adapter boundary, not the Core format.
CONTRACT_VERSION = "M01-normalized-v1"
_CHUNK = 64 * 1024
_ROLES = ("DB", "ASSET")
_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", re.ASCII)
_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
_RESERVED = frozenset(("CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))))


class VerificationError(ValueError):
    """Stable error code, no payload bytes or source exception text."""


@dataclass(frozen=True)
class Entry:
    name: str
    role: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Manifest:
    version: str
    entries: tuple[Entry, ...]


@dataclass(frozen=True)
class NamedStream:
    name: str
    role: str
    stream: BinaryIO


@dataclass(frozen=True)
class VerificationReport:
    version: str
    entries: tuple[Entry, ...]


def _fail(code: str) -> None:
    raise VerificationError(code)


def _name(value: str) -> str:
    # Logical identifiers only. No path access or restore-path guarantee.
    if type(value) is not str or not value:
        _fail("INVALID_NAME")
    for part in value.split("/"):
        if (not _SEGMENT.fullmatch(part) or part.endswith(".")
                or part.split(".", 1)[0].upper() in _RESERVED):
            _fail("INVALID_NAME")
    return value.casefold()


def _role(value: str) -> None:
    if type(value) is not str or value not in _ROLES:
        _fail("INVALID_ROLE")


def _register_name(name: str, seen: set[str], code: str) -> None:
    folded = _name(name)
    if folded in seen:
        _fail(code)
    seen.add(folded)


def _check_prefixes(seen: set[str]) -> None:
    # A logical file cannot also be a directory prefix of another file.
    for name in seen:
        parts = name.split("/")
        if any("/".join(parts[:i]) in seen for i in range(1, len(parts))):
            _fail("NAME_PREFIX_CONFLICT")


def verify(manifest: Manifest, sources: tuple[NamedStream, ...]) -> VerificationReport:
    """Verify all declared bytes against a complete, independently named inventory.

    Inputs must preserve duplicates. Streams are blocking binary readers positioned
    at the beginning of each entry; b'' means EOF. Caller owns the streams and
    their lifetime. No close, seek, path access, parsing, authorization or restore.
    All inventory/metadata validation precedes the first payload read. A successful
    result is not authentication, authorization, or permission to restore.
    """
    if type(manifest) is not Manifest:
        _fail("INVALID_MANIFEST")
    if type(manifest.version) is not str or manifest.version != CONTRACT_VERSION:
        _fail("UNSUPPORTED_VERSION")
    if type(manifest.entries) is not tuple:
        _fail("INVALID_MANIFEST_ENTRIES")
    if type(sources) is not tuple:
        _fail("INVALID_SOURCE_INVENTORY")

    expected: dict[str, Entry] = {}
    manifest_names: set[str] = set()
    db_count = asset_count = 0
    for entry in manifest.entries:
        if type(entry) is not Entry:
            _fail("INVALID_ENTRY")
        _register_name(entry.name, manifest_names, "DUPLICATE_MANIFEST_NAME")
        _role(entry.role)
        if type(entry.size) is not int or entry.size < 0:
            _fail("INVALID_SIZE")
        if type(entry.sha256) is not str or not _DIGEST.fullmatch(entry.sha256):
            _fail("INVALID_SHA256")
        db_count += entry.role == "DB"
        asset_count += entry.role == "ASSET"
        expected[entry.name] = entry
    _check_prefixes(manifest_names)
    if db_count != 1:
        _fail("REQUIRED_DB_COUNT")
    if asset_count < 1:
        _fail("REQUIRED_ASSETS")

    actual: dict[str, NamedStream] = {}
    source_names: set[str] = set()
    stream_ids: set[int] = set()
    for source in sources:
        if type(source) is not NamedStream:
            _fail("INVALID_SOURCE")
        _register_name(source.name, source_names, "DUPLICATE_SOURCE_NAME")
        _role(source.role)
        if id(source.stream) in stream_ids:
            _fail("REUSED_STREAM")
        stream_ids.add(id(source.stream))
        actual[source.name] = source
    _check_prefixes(source_names)
    if actual.keys() - expected.keys():
        _fail("UNDECLARED_SOURCE")
    if expected.keys() - actual.keys():
        _fail("MISSING_SOURCE")
    for name, entry in expected.items():
        if actual[name].role != entry.role:
            _fail("ROLE_MISMATCH")
    readers = {}
    for name, source in actual.items():
        try:
            read = getattr(source.stream, "read", None)
        except Exception:
            raise VerificationError("INVALID_STREAM") from None
        if not callable(read):
            _fail("INVALID_STREAM")
        readers[name] = read

    for name, entry in expected.items():
        digest = hashlib.sha256()
        remaining = entry.size
        while True:
            # Include a one-byte EOF probe, even for an empty entry.
            limit = min(_CHUNK, remaining + 1)
            try:
                chunk = readers[name](limit)
            except Exception:
                raise VerificationError("STREAM_READ_ERROR") from None
            if type(chunk) is not bytes or len(chunk) > limit:
                _fail("INVALID_STREAM_READ")
            if not chunk:
                if remaining:
                    _fail("LENGTH_MISMATCH")
                break
            if len(chunk) > remaining:
                _fail("LENGTH_MISMATCH")
            digest.update(chunk)
            remaining -= len(chunk)
        if not hmac.compare_digest(digest.hexdigest(), entry.sha256):
            _fail("SHA256_MISMATCH")

    return VerificationReport(CONTRACT_VERSION, manifest.entries)
