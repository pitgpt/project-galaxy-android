"""Read bounded Git metadata without running Git or honoring repository configuration."""

import difflib
import hashlib
import os
import re
import stat
import struct
import time
import zlib
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError

from .agent_planning import WorkspacePath
from .agent_workspace import ToolRejected, _posix_target, _windows_target

_GIT = (".git",)
_OBJECTS = (*_GIT, "objects")
_PACKS = (*_OBJECTS, "pack")
_PATH_LIMIT = 128
_ENTRY_LIMIT = 256
_INDEX_ENTRIES = 8192
_OBJECT_LIMIT = 256 * 1024
_PACK_INDEX_LIMIT = 2 * 1024 * 1024
_INPUT_LIMIT = 16 * 1024 * 1024
_COMPRESSED_LIMIT = _OBJECT_LIMIT + 4096
_SHA1 = re.compile(rb"[0-9a-f]{40}")
_PACK_NAME = re.compile(r"pack-[0-9a-f]{40}\.idx")
_BRANCH_COMPONENT = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*")
_REGULAR_MODES = {0o100644, 0o100755}


def _require(condition: bool) -> None:
    if not condition:
        raise ToolRejected("Git data is malformed, unsupported or outside the observation bounds")


def _sha1(data: bytes) -> bytes:
    return hashlib.sha1(data, usedforsecurity=False).digest()


def _object_id(kind: bytes, data: bytes) -> bytes:
    return _sha1(kind + b" " + str(len(data)).encode("ascii") + b"\x00" + data)


def _allowed_path(path: str) -> bool:
    try:
        WorkspacePath(path=path)
    except ValidationError:
        return False
    return path != "."


class _Reader:
    def __init__(self, root: Path):
        self.root = root
        self.open = _windows_target if os.name == "nt" else _posix_target
        self.remaining = _INPUT_LIMIT
        self.deadline = time.monotonic() + 4

    def tick(self) -> None:
        _require(time.monotonic() < self.deadline)

    @contextmanager
    def target(self, parts: tuple[str, ...]):
        self.tick()
        with self.open(self.root, parts) as target:
            yield target

    def read(self, parts: tuple[str, ...], limit: int, offset: int | None = None) -> bytes | None:
        try:
            with self.target(parts) as (descriptor, _, metadata):
                _require(stat.S_ISREG(metadata.st_mode) and metadata.st_nlink == 1 and descriptor is not None)
                if offset is None:
                    _require(metadata.st_size <= limit)
                    length = metadata.st_size
                else:
                    _require(0 <= offset < metadata.st_size)
                    os.lseek(descriptor, offset, os.SEEK_SET)
                    length = min(limit, metadata.st_size - offset)
                _require(length <= self.remaining)
                self.remaining -= length
                data = os.read(descriptor, length)
                current = os.fstat(descriptor)
                _require(len(data) == length and current.st_nlink == 1
                         and current.st_size == metadata.st_size and current.st_mtime_ns == metadata.st_mtime_ns
                         and current.st_ctime_ns == metadata.st_ctime_ns)
                return data
        except FileNotFoundError:
            return None

    def names(self, parts: tuple[str, ...], limit: int) -> tuple[list[str], bool]:
        names: list[str] = []
        with self.target(parts) as (_, directory, metadata):
            _require(stat.S_ISDIR(metadata.st_mode))
            with os.scandir(directory) as entries:
                for entry in entries:
                    if len(names) == limit:
                        return sorted(names), True
                    names.append(entry.name)
        return sorted(names), False


def _head(reader: _Reader) -> tuple[bytes | None, str]:
    data = reader.read((*_GIT, "HEAD"), 1024)
    _require(data is not None)
    value = data.rstrip(b"\r\n")
    if _SHA1.fullmatch(value):
        return bytes.fromhex(value.decode("ascii")), "detached"

    _require(value.startswith(b"ref: refs/heads/"))
    name = value.removeprefix(b"ref: refs/heads/").decode("ascii")
    components = name.split("/")
    _require(_allowed_path(name) and all(_BRANCH_COMPONENT.fullmatch(part) and ".." not in part
                                        and not part.casefold().endswith(".lock") for part in components))
    ref = reader.read((*_GIT, "refs", "heads", *components), 1024)
    if ref is None:
        packed = reader.read((*_GIT, "packed-refs"), 256 * 1024) or b""
        suffix = b" refs/heads/" + name.encode("ascii")
        matches = [line[:40] for line in packed.splitlines() if line[40:] == suffix]
        _require(len(matches) <= 1)
        if not matches:
            return None, "unborn"
        ref = matches[0]
    ref = ref.rstrip(b"\r\n")
    _require(_SHA1.fullmatch(ref) is not None)
    return bytes.fromhex(ref.decode("ascii")), "attached"


def _inflate(data: bytes, limit: int, *, exact: bool = True) -> bytes:
    decoder = zlib.decompressobj()
    result = decoder.decompress(data, limit + 1)
    _require(len(result) <= limit and decoder.eof and (not exact or not decoder.unused_data))
    return result


def _integer(data: bytes, cursor: int, kind: str) -> tuple[int, int]:
    result = 0
    for group in range(5):
        value = data[cursor]
        cursor += 1
        if kind == "offset":
            result = ((result + (group > 0)) << 7) + (value & 127)
        else:
            result |= (value & 127) << (7 * group)
        if value < 128:
            return result, cursor
    raise ToolRejected("Git integer exceeds the observation bounds")


def _apply_delta(base: bytes, data: bytes) -> bytes:
    base_size, cursor = _integer(data, 0, "size")
    result_size, cursor = _integer(data, cursor, "size")
    _require(base_size == len(base) and result_size <= _OBJECT_LIMIT)
    result = bytearray()
    while cursor < len(data):
        instruction = data[cursor]
        cursor += 1
        if instruction & 128:
            offset = size = 0
            for bit in range(7):
                if instruction & (1 << bit):
                    if bit < 4:
                        offset |= data[cursor] << (8 * bit)
                    else:
                        size |= data[cursor] << (8 * (bit - 4))
                    cursor += 1
            size = size or 65536
            _require(offset + size <= len(base) and len(result) + size <= result_size)
            result.extend(base[offset:offset + size])
        else:
            size = instruction
            _require(size > 0 and cursor + size <= len(data) and len(result) + size <= result_size)
            result.extend(data[cursor:cursor + size])
            cursor += size
    _require(len(result) == result_size)
    return bytes(result)


class _Objects:
    def __init__(self, reader: _Reader):
        self.reader = reader
        self.cache: dict[bytes, tuple[bytes, bytes]] = {}
        self.locations: dict[bytes, tuple[str, int]] | None = None
        self.expanded = 0

    def read(self, oid: bytes, kind: bytes) -> bytes:
        actual, data = self._read(oid, 0)
        _require(actual == kind)
        return data

    def _read(self, oid: bytes, depth: int) -> tuple[bytes, bytes]:
        self.reader.tick()
        _require(len(oid) == 20 and depth <= 12)
        if oid in self.cache:
            return self.cache[oid]

        name = oid.hex()
        source = self.reader.read((*_OBJECTS, name[:2], name[2:]), _COMPRESSED_LIMIT)
        if source is not None:
            raw = _inflate(source, _OBJECT_LIMIT + 32)
            self.expanded += len(raw)
            _require(self.expanded <= _INPUT_LIMIT)
            header, null, data = raw.partition(b"\x00")
            kind, space, length = header.partition(b" ")
            _require(bool(null and space) and length == str(len(data)).encode("ascii") and len(data) <= _OBJECT_LIMIT)
        else:
            if self.locations is None:
                self.locations = self._pack_locations()
            _require(oid in self.locations)
            pack, offset = self.locations[oid]
            kind, data = self._unpack(pack, offset, depth)
        _require(_object_id(kind, data) == oid)
        self.cache[oid] = (kind, data)
        return kind, data

    def _pack_locations(self) -> dict[bytes, tuple[str, int]]:
        try:
            names, truncated = self.reader.names(_PACKS, 32)
        except FileNotFoundError:
            return {}
        _require(not truncated)
        locations: dict[bytes, tuple[str, int]] = {}
        for name in names:
            if not _PACK_NAME.fullmatch(name):
                continue
            index = self.reader.read((*_PACKS, name), _PACK_INDEX_LIMIT)
            _require(index is not None and len(index) >= 1072 and index[:8] == b"\xfftOc\x00\x00\x00\x02"
                     and _sha1(index[:-20]) == index[-20:] and index[-40:-20].hex() == name[5:-4])
            count, = struct.unpack_from(">I", index, 1028)
            _require(count <= 32768 and len(locations) + count <= 32768)
            table = 1032 + 24 * count
            large_offsets = table + 4 * count
            _require(large_offsets + 40 <= len(index) and (len(index) - large_offsets - 40) % 8 == 0)
            pack_name = name.removesuffix(".idx") + ".pack"
            header = self.reader.read((*_PACKS, pack_name), 12, 0)
            _require(header is not None and header in (b"PACK" + struct.pack(">II", 2, count),
                                                       b"PACK" + struct.pack(">II", 3, count)))
            for item in range(count):
                oid = index[1032 + 20 * item:1052 + 20 * item]
                offset, = struct.unpack_from(">I", index, table + 4 * item)
                if offset & (1 << 31):
                    address = large_offsets + 8 * (offset & ((1 << 31) - 1))
                    _require(address + 8 <= len(index) - 40)
                    offset, = struct.unpack_from(">Q", index, address)
                _require(offset >= 12)
                locations.setdefault(oid, (pack_name, offset))
        return locations

    def _unpack(self, pack: str, offset: int, depth: int) -> tuple[bytes, bytes]:
        self.reader.tick()
        _require(depth <= 12 and offset >= 12)
        source = self.reader.read((*_PACKS, pack), _COMPRESSED_LIMIT, offset)
        _require(bool(source))
        first = source[0]
        type_code = (first >> 4) & 7
        size = first & 15
        cursor = 1
        if first & 128:
            tail, cursor = _integer(source, cursor, "size")
            size |= tail << 4
        _require(size <= _OBJECT_LIMIT)

        base: bytes | None = None
        if type_code == 6:
            distance, cursor = _integer(source, cursor, "offset")
            _require(distance > 0)
            kind, base = self._unpack(pack, offset - distance, depth + 1)
        elif type_code == 7:
            kind, base = self._read(source[cursor:cursor + 20], depth + 1)
            cursor += 20
        else:
            _require(type_code in {1, 2, 3, 4})
            kind = (b"", b"commit", b"tree", b"blob", b"tag")[type_code]
        self.expanded += size
        _require(self.expanded <= _INPUT_LIMIT)
        data = _inflate(source[cursor:], size, exact=False)
        _require(len(data) == size)
        return kind, data if base is None else _apply_delta(base, data)


def _index(reader: _Reader) -> dict[str, tuple[int, bytes]]:
    data = reader.read((*_GIT, "index"), 2 * 1024 * 1024)
    if data is None:
        return {}
    _require(len(data) >= 32 and data[:4] == b"DIRC" and _sha1(data[:-20]) == data[-20:])
    version, count = struct.unpack_from(">II", data, 4)
    _require(version in {2, 3} and count <= _INDEX_ENTRIES)
    limit = len(data) - 20
    cursor = 12
    entries: dict[str, tuple[int, bytes]] = {}
    for _ in range(count):
        _require(cursor + 62 < limit)
        mode, = struct.unpack_from(">I", data, cursor + 24)
        oid = data[cursor + 40:cursor + 60]
        flags, = struct.unpack_from(">H", data, cursor + 60)
        _require(flags & 0x7000 == 0)
        end = data.find(b"\x00", cursor + 62, limit)
        _require(end >= 0 and min(end - cursor - 62, 4095) == flags & 0xFFF)
        name = data[cursor + 62:end].decode("utf-8", errors="replace")
        if _allowed_path(name):
            _require(name not in entries)
            entries[name] = (mode, oid)
        cursor += ((end - cursor + 8) // 8) * 8
    while cursor < limit:
        _require(cursor + 8 <= limit and 65 <= data[cursor] <= 90)
        length, = struct.unpack_from(">I", data, cursor + 4)
        cursor += 8 + length
    _require(cursor == limit)
    return entries


def _tree(objects: _Objects, oid: bytes) -> bytes:
    commit = objects.read(oid, b"commit")
    header = commit.partition(b"\n")[0]
    _require(header.startswith(b"tree ") and _SHA1.fullmatch(header[5:]) is not None)
    return bytes.fromhex(header[5:].decode("ascii"))


def _tree_entries(data: bytes):
    cursor = 0
    while cursor < len(data):
        space = data.find(b" ", cursor, cursor + 7)
        end = data.find(b"\x00", space + 1, cursor + 4096)
        _require(space > cursor and end > space + 1 and end + 21 <= len(data))
        mode = data[cursor:space]
        _require(mode in {b"40000", b"100644", b"100755", b"120000", b"160000"})
        name = data[space + 1:end].decode("utf-8", errors="replace")
        _require("/" not in name)
        yield name, int(mode, 8), data[end + 1:end + 21]
        cursor = end + 21


def _head_entry(objects: _Objects, tree: bytes | None, parts: list[str]) -> tuple[int, bytes] | None:
    for level, part in enumerate(parts):
        if tree is None:
            return None
        entries = _tree_entries(objects.read(tree, b"tree"))
        if os.name == "nt":
            folded = part.casefold()
            candidates = [(name, mode, oid) for name, mode, oid in entries if name.casefold() == folded]
            _require(not candidates or (len(candidates) == 1 and candidates[0][0] == part))
            matches = [(mode, oid) for _, mode, oid in candidates]
        else:
            matches = [(mode, oid) for name, mode, oid in entries if name == part]
        _require(len(matches) <= 1)
        if not matches:
            return None
        mode, oid = matches[0]
        if level == len(parts) - 1:
            return mode, oid
        tree = oid if mode == 0o40000 else None
    return None


def _head_paths(
    objects: _Objects, tree: bytes | None, *, require_all: bool = False,
) -> tuple[dict[str, tuple[int, bytes]], bool]:
    if tree is None:
        return {}, False
    result: dict[str, tuple[int, bytes]] = {}
    pending = [("", tree)]
    scanned = 0
    while pending:
        prefix, oid = pending.pop()
        for name, mode, child in _tree_entries(objects.read(oid, b"tree")):
            scanned += 1
            if scanned > _ENTRY_LIMIT or len(result) == _PATH_LIMIT:
                return result, True
            path = prefix + name
            if not _allowed_path(path):
                _require(not require_all)
                continue
            if mode == 0o40000:
                pending.append((path + "/", child))
            else:
                _require(path not in result)
                result[path] = (mode, child)
    return result, False


def _working_paths(reader: _Reader) -> tuple[set[str], bool]:
    result: set[str] = set()
    pending: list[str] = [""]
    remaining = _ENTRY_LIMIT
    incomplete = False
    while pending and remaining:
        prefix = pending.pop()
        names, truncated = reader.names(tuple(prefix.split("/")) if prefix else (), remaining)
        remaining -= len(names)
        incomplete |= truncated
        for name in names:
            path = prefix + "/" + name if prefix else name
            if not _allowed_path(path):
                continue
            try:
                with reader.target(tuple(path.split("/"))) as (_, _, metadata):
                    if stat.S_ISDIR(metadata.st_mode):
                        pending.append(path)
                    elif stat.S_ISREG(metadata.st_mode) and metadata.st_nlink == 1:
                        result.add(path)
                    else:
                        incomplete = True
            except (OSError, ToolRejected):
                incomplete = True
    return result, incomplete or bool(pending)


def _working_file(reader: _Reader, path: str) -> bytes | None:
    return reader.read(tuple(path.split("/")), _OBJECT_LIMIT)


def _tracked_state(index: tuple[int, bytes] | None, working: bytes | None) -> tuple[bool, bool, bytes]:
    working_id = _object_id(b"blob", working) if working is not None else b""
    untracked = index is None and working is not None
    unstaged = index is not None and index[1] != working_id
    return unstaged, untracked, working_id


def _state_hash(head: bytes | None, entries) -> str:
    digest = hashlib.sha256(head or b"")
    for path, index, working_id in entries:
        digest.update(path.encode("ascii") + b"\x00")
        digest.update(struct.pack(">I", index[0]) + index[1] if index else b"\x00" * 24)
        digest.update(working_id or b"\x00" * 20)
    return digest.hexdigest()


def _check_path_spelling(path: str, index) -> None:
    if os.name == "nt" and any(
        name != path and name.casefold() == path.casefold()
        for name in index
    ):
        raise ToolRejected("Use the exact tracked Git path spelling")


def _status(reader: _Reader, objects: _Objects, head: bytes | None, tree: bytes | None,
            index: dict[str, tuple[int, bytes]], path: str) -> dict:
    if path == ".":
        committed, truncated = _head_paths(objects, tree)
        working, working_truncated = _working_paths(reader)
        tracked = set(committed) | set(index)
        if os.name == "nt":
            folded = {name.casefold() for name in tracked}
            _require(len(folded) == len(tracked))
            working_truncated |= len({name.casefold() for name in working}) != len(working)
            working = {name for name in working if name.casefold() not in folded}
        paths = sorted(tracked | working)
        truncated |= working_truncated or len(paths) > _PATH_LIMIT
    else:
        committed = {path: _head_entry(objects, tree, path.split("/"))}
        _check_path_spelling(path, index)
        paths = [path]
        truncated = False

    staged = unstaged = untracked = 0
    snapshot = []
    for name in paths[:_PATH_LIMIT]:
        before, cached = committed.get(name), index.get(name)
        try:
            _require(all(entry[0] in _REGULAR_MODES for entry in (before, cached) if entry is not None))
            modified, unknown, working_id = _tracked_state(cached, _working_file(reader, name))
        except (OSError, ToolRejected):
            if path != ".":
                raise
            truncated = True
            continue
        staged += before != cached
        unstaged += modified
        untracked += unknown
        snapshot.append((name, cached, working_id))
    return {"staged": staged, "unstaged": unstaged, "untracked": untracked, "truncated": truncated,
            "state_sha256": _state_hash(head, snapshot)}


def _line_counts(before: bytes | None, after: bytes | None, changed: bool) -> tuple[int | None, int | None]:
    if not changed:
        return 0, 0
    before = before or b""
    after = after or b""
    if any(b"\x00" in data or data.count(b"\n") > 512 for data in (before, after)):
        return None, None

    def lines(data: bytes) -> list[bytes]:
        *complete, last = data.split(b"\n")
        return [line + b"\n" for line in complete] + ([last] if last else [])

    added = removed = 0
    for operation, before_start, before_end, after_start, after_end in difflib.SequenceMatcher(
        None, lines(before), lines(after), autojunk=False,
    ).get_opcodes():
        if operation != "equal":
            added += after_end - after_start
            removed += before_end - before_start
    return added, removed


def _diff(reader: _Reader, objects: _Objects, head: bytes | None, tree: bytes | None,
          index: dict[str, tuple[int, bytes]], path: str) -> dict:
    _check_path_spelling(path, index)
    before = _head_entry(objects, tree, path.split("/"))
    cached = index.get(path)
    _require(all(entry[0] in _REGULAR_MODES for entry in (before, cached) if entry is not None))
    working = _working_file(reader, path)
    _require(before is not None or cached is not None or working is not None)
    staged = before != cached
    unstaged, untracked, working_id = _tracked_state(cached, working)
    unstaged |= untracked
    original = objects.read(before[1], b"blob") if before and staged else None
    indexed = objects.read(cached[1], b"blob") if cached and (staged or unstaged) else None
    staged_added, staged_removed = _line_counts(original, indexed, staged)
    unstaged_added, unstaged_removed = _line_counts(indexed, working, unstaged)
    return {"staged": staged, "unstaged": unstaged, "staged_added": staged_added,
            "staged_removed": staged_removed, "unstaged_added": unstaged_added, "unstaged_removed": unstaged_removed,
            "state_sha256": _state_hash(head, [(path, cached, working_id)])}


def observe_git(root: Path, tool_id: str, relative_path: str) -> dict:
    """Inspect an ordinary local SHA-1 repository rooted at the authorized directory.

    Status covers permitted regular files and compares raw file bytes. Untracked
    counts include eligible files even when Git settings would ignore them.
    Diff exposes bounded line counts for one file and fingerprints for verification.
    """
    _require(root.is_absolute() and len(root.parts) >= 2 and ".." not in root.parts)
    _require((tool_id == "git.info" and relative_path == ".")
             or (tool_id == "git.status" and (relative_path == "." or _allowed_path(relative_path)))
             or (tool_id == "git.diff" and _allowed_path(relative_path)))
    reader = _Reader(root)
    try:
        with reader.target(_GIT) as (_, _, metadata):
            _require(stat.S_ISDIR(metadata.st_mode))
            head, head_state = _head(reader)
            objects = _Objects(reader)
            tree = _tree(objects, head) if head is not None else None
            if tool_id == "git.info":
                return {"head": head.hex() if head else None, "head_state": head_state}
            index = _index(reader)
            if tool_id == "git.status":
                result = _status(reader, objects, head, tree, index, relative_path)
            else:
                result = _diff(reader, objects, head, tree, index, relative_path)
            reader.tick()
            return result
    except (OSError, UnicodeError, IndexError, struct.error, zlib.error):
        raise ToolRejected("Git data could not be inspected within the workspace bounds") from None


def verify_project_revision(root: Path, commit: str, files: dict[str, bytes]) -> None:
    """Bind the captured input bytes to the complete supported tree of the current commit."""
    _require(_SHA1.fullmatch(commit.encode("ascii")) is not None)
    reader = _Reader(root)
    try:
        with reader.target(_GIT) as (_, _, metadata):
            _require(stat.S_ISDIR(metadata.st_mode))
            head, _ = _head(reader)
            if head != bytes.fromhex(commit):
                raise ToolRejected("Current Git HEAD does not match the requested project commit")
            objects = _Objects(reader)
            paths, incomplete = _head_paths(objects, _tree(objects, head), require_all=True)
            if incomplete or paths.keys() != files.keys() or any(
                mode not in _REGULAR_MODES or objects.read(blob, b"blob") != files[path]
                for path, (mode, blob) in paths.items()
            ):
                raise ToolRejected("Captured project inputs do not match the requested Git commit")
            if _head(reader)[0] != head:
                raise ToolRejected("Git HEAD changed while verifying project inputs")
    except (OSError, UnicodeError, IndexError, struct.error, zlib.error):
        raise ToolRejected("Project revision could not be verified within the workspace bounds") from None
