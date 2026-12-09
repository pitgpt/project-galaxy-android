"""Encrypted, owner-scoped SQLite persistence for Lila conversations and memories.

Sensitive message/memory content is stored as AES-GCM ciphertext and raw owner,
conversation, and memory identifiers are replaced by HMAC-derived indexes.
The retrieval index stores only per-owner HMAC token digests, never plaintext
terms; it reveals term equality/frequency metadata within one owner's index.
Roles, sequence numbers, timestamps, and schema metadata remain visible.
The 32-byte master key is supplied by the application composition root and is
never persisted by this adapter.
"""
from __future__ import annotations

import asyncio
import ctypes
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import time
from collections.abc import Awaitable
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Lock
from typing import Callable, NamedTuple, Sequence
from uuid import UUID, uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .agent_state import TaskSnapshot, check_successor
from .agent_tasks import AgentGoal, TaskConflict, TaskState
from .contracts import CoreTurnResponse, LilaCharacterProfile
from .continuity import (
    Checkpoint, ContinuityChange, ContinuityConflict, ContinuityRevision, Decision, Goal,
    IdentityProposal, IdentityProposalRequest,
    RuntimeSelfModel, SelfModelFact, SelfModelSnapshot,
)
from .embeddings import validate_embedding_vectors
from .identity import IdentityAttributes, IdentityRevision, IdentityRevisionNotFound, IdentityVersionConflict
from .memory import (
    ConversationMessage,
    IdempotencyKeyConflict,
    IdempotentTurnInProgress,
    LilaContinuitySnapshot,
    MemoryEvidence,
    MemoryKind,
    MemoryLayer,
    MemoryMetadata,
    MemorySnippet,
    MemoryState,
    ResolvedMemoryEvidence,
    StoredConversationMessage,
    StoredMemoryRecord,
    TaskMemoryEvidence,
)
from .memory_extraction import ExtractedMemory, extract_user_memory, normalize_memory_content, opposite_preferences
from .memory_model_extraction import LocalModelMemoryExtractor

logger = logging.getLogger(__name__)


class MemoryVectorIndexBatch(NamedTuple):
    previous: tuple[str, str] | None
    position: tuple[str, str] | None
    memories: tuple[MemorySnippet, ...]


_MEMORY_EXCLUSIONS_SCHEMA = """CREATE TABLE IF NOT EXISTS lila_memory_exclusions (
    owner_key TEXT NOT NULL,
    memory_key TEXT NOT NULL,
    PRIMARY KEY(owner_key, memory_key)
) WITHOUT ROWID"""

_MEMORY_SOURCE_EXCLUSIONS_SCHEMA = """CREATE TABLE IF NOT EXISTS lila_memory_source_exclusions (
    owner_key TEXT NOT NULL,
    conversation_key TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    PRIMARY KEY(owner_key, conversation_key, sequence)
) WITHOUT ROWID"""

_MEMORY_JOB_ROWS = (
    "SELECT j.owner_key, j.conversation_key, j.sequence, j.nonce, j.ciphertext, "
    "m.nonce AS message_nonce, m.ciphertext AS message_ciphertext, m.created_at_ms "
    "FROM lila_memory_jobs AS j JOIN lila_messages AS m USING (owner_key, conversation_key, sequence) "
)


class ProviderAlreadyExists(RuntimeError):
    """An owner already has a provider with this identifier."""


class ProviderLimitExceeded(RuntimeError):
    """The owner has reached the provider catalog limit."""


class ProviderNotFound(RuntimeError):
    """The selected provider does not belong to the authenticated owner."""


class ProviderDisabled(RuntimeError):
    """The selected provider is disabled."""


class LilaStoreIntegrityError(RuntimeError):
    """Stored Lila data failed authenticated decryption or validation."""


_WINDOWS_ADMINISTRATIVE_SIDS = {"SY", "BA", "S-1-5-18", "S-1-5-32-544"}
_WINDOWS_OWNER_SIDS = {"CO", "OW", "S-1-3-0", "S-1-3-4"}


def _is_windows_platform() -> bool:
    return os.name == "nt"


def _check_private_directory(path: Path) -> None:
    if _is_windows_platform():
        is_private = _windows_acl_is_private(path)
    else:
        is_private = not (stat.S_IMODE(path.stat().st_mode) & 0o077)
    if not is_private:
        raise RuntimeError("Lila database directory must be private to the service account")


def _has_sqlite_sidecars(path: Path) -> bool:
    return any(
        os.path.lexists(path.with_name(path.name + suffix))
        for suffix in ("-wal", "-shm", "-journal")
    )


def _sid_is_private(sid: str, owner_sid: str, service_sid: str | None = None) -> bool:
    sid = sid.upper()
    return (
        sid == owner_sid.upper()
        or (service_sid is not None and sid == service_sid.upper())
        or sid in _WINDOWS_ADMINISTRATIVE_SIDS
        or sid in _WINDOWS_OWNER_SIDS
    )


def _windows_process_user_sid(
    sid_to_string: Callable[[ctypes.c_void_p], str | None],
) -> str | None:
    """Read TokenUser of the Core process."""
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_process = kernel32.GetCurrentProcess
    get_process.argtypes = []
    get_process.restype = ctypes.c_void_p
    open_token = advapi32.OpenProcessToken
    open_token.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)
    ]
    open_token.restype = ctypes.c_int
    get_token_info = advapi32.GetTokenInformation
    get_token_info.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
        ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
    ]
    get_token_info.restype = ctypes.c_int
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [ctypes.c_void_p]
    close_handle.restype = ctypes.c_int

    token = ctypes.c_void_p()
    if not open_token(get_process(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        return None
    try:
        size = ctypes.c_uint32()
        get_token_info(token, 1, None, 0, ctypes.byref(size))  # TokenUser
        if not size.value:
            return None
        info = ctypes.create_string_buffer(size.value)
        if not get_token_info(token, 1, info, size.value, ctypes.byref(size)):
            return None
        # TOKEN_USER begins with SID_AND_ATTRIBUTES, whose first field is PSID.
        user_sid = ctypes.cast(info, ctypes.POINTER(ctypes.c_void_p)).contents
        return sid_to_string(user_sid) if user_sid else None
    finally:
        close_handle(token)


def _windows_acl_is_private(path: Path) -> bool:
    """Check ownership and the inherited DACL without changing permissions."""
    if not _is_windows_platform():
        return False
    try:
        if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return False
    except OSError:
        return False

    class AclSizeInformation(ctypes.Structure):
        _fields_ = [
            ("ace_count", ctypes.c_uint32),
            ("acl_bytes_in_use", ctypes.c_uint32),
            ("acl_bytes_free", ctypes.c_uint32),
        ]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_named_security_info = advapi32.GetNamedSecurityInfoW
    get_named_security_info.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    get_named_security_info.restype = ctypes.c_uint32
    get_acl_information = advapi32.GetAclInformation
    get_acl_information.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_int,
    ]
    get_acl_information.restype = ctypes.c_int
    get_ace = advapi32.GetAce
    get_ace.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
    get_ace.restype = ctypes.c_int
    convert_sid_to_string = advapi32.ConvertSidToStringSidW
    convert_sid_to_string.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
    convert_sid_to_string.restype = ctypes.c_int
    local_free = kernel32.LocalFree
    local_free.argtypes = [ctypes.c_void_p]
    local_free.restype = ctypes.c_void_p

    owner = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    try:
        error = get_named_security_info(
            str(path), 1, 5, ctypes.byref(owner), None, ctypes.byref(dacl), None,
            ctypes.byref(descriptor)
        )
        if error != 0 or not owner.value or not dacl.value:
            return False

        def sid_to_string(sid: ctypes.c_void_p) -> str | None:
            value = ctypes.c_wchar_p()
            if not convert_sid_to_string(sid, ctypes.byref(value)):
                return None
            try:
                return value.value
            finally:
                local_free(ctypes.cast(value, ctypes.c_void_p))

        owner_sid = sid_to_string(owner)
        if not owner_sid:
            return False
        # An object owner can normally rewrite its DACL without an explicit ACE.
        service_sid = _windows_process_user_sid(sid_to_string)
        if not service_sid or (
            owner_sid != service_sid and owner_sid not in _WINDOWS_ADMINISTRATIVE_SIDS
        ):
            return False
        acl_info = AclSizeInformation()
        if not get_acl_information(
            dacl, ctypes.byref(acl_info), ctypes.sizeof(acl_info), 2
        ):
            return False
        for index in range(acl_info.ace_count):
            ace = ctypes.c_void_p()
            if not get_ace(dacl, index, ctypes.byref(ace)) or not ace.value:
                return False
            ace_type = ctypes.c_ubyte.from_address(ace.value).value
            if ace_type not in {0, 5, 9, 11}:  # ACCESS_ALLOWED* ACE variants
                if ace_type == 4:  # Obsolete ACCESS_ALLOWED_COMPOUND_ACE.
                    return False
                continue
            if ace_type in {5, 11}:  # Object ACEs place optional GUIDs before the SID.
                object_flags = ctypes.c_uint32.from_address(ace.value + 8).value
                sid_offset = 12 + (16 if object_flags & 1 else 0) + (16 if object_flags & 2 else 0)
            else:
                sid_offset = 8
            sid = ctypes.c_void_p(ace.value + sid_offset)
            sid_string = sid_to_string(sid)
            if not sid_string:
                return False
            if not _sid_is_private(sid_string, owner_sid, service_sid):
                return False
    except (AttributeError, OSError, TypeError, ValueError, ctypes.ArgumentError):
        return False
    finally:
        if descriptor.value:
            local_free(descriptor)
    return True


class SqliteLilaStore:
    """One-file encrypted store implementing history and memory reader/writers.

    SQLite WAL plus FULL synchronous commits provide local durability for one
    backend instance on a local persistent volume. Do not share this WAL database
    across replicas or network filesystems. Production must supply an absolute
    database path on a persistent volume and a stable key from a secret manager.
    This adapter does not make an ephemeral container filesystem durable.
    """

    _SCHEMA_VERSION = 18
    _NONCE_BYTES = 12
    _MEMORY_BACKFILL_BATCH = 128
    _MAX_MEMORY_CANDIDATES = 256
    _MAX_MEMORY_TERMS = 256
    _MAX_QUERY_TERMS = 64

    def __init__(
        self, database_path: str | Path, encryption_key: bytes, *, consolidation_min_sources: int = 2,
        model_extraction_enabled: bool = False,
    ) -> None:
        path = Path(database_path)
        if not path.is_absolute():
            raise ValueError("Lila database path must be absolute")
        if path.name in {"", ".", ".."}:
            raise ValueError("Lila database path must identify a file")
        if not isinstance(encryption_key, (bytes, bytearray)) or len(encryption_key) != 32:
            raise ValueError("Lila storage encryption key must contain exactly 32 bytes")
        if consolidation_min_sources != 0 and not 2 <= consolidation_min_sources <= 32:
            raise ValueError("Lila memory consolidation source count must be 0 or between 2 and 32")

        master = bytes(encryption_key)
        encryption_subkey = hmac.new(master, b"lila-storage-encryption-v1", hashlib.sha256).digest()
        self._index_key = hmac.new(master, b"lila-storage-index-v1", hashlib.sha256).digest()
        self._cipher = AESGCM(encryption_subkey)
        self._path = path
        self._consolidation_min_sources = consolidation_min_sources
        self._model_extraction_enabled = model_extraction_enabled
        self._initialized = False
        self._init_lock = Lock()

    def __repr__(self) -> str:
        return f"{type(self).__name__}(database_path={str(self._path)!r})"

    async def initialize(self) -> None:
        await asyncio.to_thread(self._ensure_initialized_sync)

    async def backup_to(self, backup_path: str | Path) -> None:
        """Create a private, standalone SQLite snapshot without replacing files."""
        destination = self._backup_destination(backup_path)
        await self.initialize()
        await asyncio.to_thread(self._backup_sync, destination, require_current_schema=True)

    def backup_existing_to(self, backup_path: str | Path) -> int:
        """Snapshot an existing database without initializing or migrating it."""
        destination = self._backup_destination(backup_path)
        return self._backup_sync(destination, require_current_schema=False)

    def _backup_destination(self, backup_path: str | Path) -> Path:
        destination = Path(backup_path)
        if not destination.is_absolute() or destination == self._path:
            raise ValueError("Lila backup path must be absolute and distinct from the database")
        if destination.name in {"", ".", ".."}:
            raise ValueError("Lila backup path must identify a file")
        return destination

    def verify_backup(self) -> int:
        """Verify an offline standalone snapshot without migrations or file changes."""
        self._check_backup_file()
        return self._verify_backup_file(self._path)

    def stage_restore(
        self, restore_path: str | Path, *, exclusions_from: str | Path | None = None
    ) -> int:
        """Publish a verified recovery copy under a new name in a private directory."""
        destination = Path(restore_path)
        if not destination.is_absolute() or destination.name in {"", ".", ".."}:
            raise ValueError("Lila restore destination must be an absolute file path")
        self._check_backup_file()
        if not stat.S_ISDIR(destination.parent.lstat().st_mode):
            raise ValueError("Lila restore destination must be in an existing private directory")
        _check_private_directory(destination.parent)
        if os.path.lexists(destination) or _has_sqlite_sidecars(destination):
            raise FileExistsError("Lila restore destination already exists or has SQLite sidecars")

        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{destination.name}.", suffix=".restore.tmp", dir=destination.parent
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as target:
                _check_private_directory(temporary)
                with self._path.open("rb") as source:
                    shutil.copyfileobj(source, target)
                target.flush()
                os.fsync(target.fileno())
            version = self._verify_backup_file(temporary)
            if exclusions_from is not None:
                self._apply_restore_exclusions(temporary, Path(exclusions_from))
                version = self._verify_backup_file(temporary)
            if _has_sqlite_sidecars(destination):
                raise FileExistsError("Lila restore destination already exists or has SQLite sidecars")
            os.link(temporary, destination)
            return version
        finally:
            temporary.unlink(missing_ok=True)

    def _apply_restore_exclusions(self, staged: Path, source: Path) -> None:
        if not source.is_absolute() or source.resolve() == self._path.resolve():
            raise ValueError("Restore exclusions must come from a distinct, absolute database path")
        _check_private_directory(source.parent)
        if not stat.S_ISREG(source.lstat().st_mode) or source.stat().st_nlink != 1:
            raise LilaStoreIntegrityError("Restore exclusions require a private regular database file")
        _check_private_directory(source)
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as ledger,
            closing(sqlite3.connect(staged)) as recovery,
        ):
            ledger.execute("BEGIN")
            row = ledger.execute("SELECT key_check FROM lila_meta WHERE singleton=1").fetchone()
            if row is None or not isinstance(row[0], bytes) or not hmac.compare_digest(row[0], self._key_check()):
                raise LilaStoreIntegrityError("Restore exclusions database does not match the storage key")
            ledger_version = ledger.execute("PRAGMA user_version").fetchone()[0]
            if not 10 <= ledger_version <= self._SCHEMA_VERSION:
                raise LilaStoreIntegrityError("Restore exclusions database has no supported exclusion ledger")
            recovery.execute("PRAGMA journal_mode=DELETE")
            recovery.execute("PRAGMA foreign_keys=ON")
            recovery.execute("PRAGMA secure_delete=ON")
            recovery.execute("BEGIN IMMEDIATE")
            with recovery:
                recovery.execute(_MEMORY_EXCLUSIONS_SCHEMA)
                recovery.execute(_MEMORY_SOURCE_EXCLUSIONS_SCHEMA)
                recovery.executemany(
                    "INSERT OR IGNORE INTO lila_memory_exclusions (owner_key, memory_key) VALUES (?, ?)",
                    ledger.execute("SELECT owner_key, memory_key FROM lila_memory_exclusions"),
                )
                if ledger_version >= 11:
                    recovery.executemany(
                        "INSERT OR IGNORE INTO lila_memory_source_exclusions VALUES (?, ?, ?)",
                        ledger.execute("SELECT owner_key, conversation_key, sequence FROM lila_memory_source_exclusions"),
                    )
                recovery.execute(
                    "DELETE FROM lila_memories WHERE (owner_key, memory_key) IN "
                    "(SELECT owner_key, memory_key FROM lila_memory_exclusions)"
                )

    def _check_backup_file(self) -> None:
        self._check_private_database_file()
        if _has_sqlite_sidecars(self._path):
            raise LilaStoreIntegrityError("Lila backup must be standalone without SQLite sidecars")

    def _check_private_database_file(self) -> None:
        file_stat = self._path.lstat()
        if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_nlink != 1:
            raise LilaStoreIntegrityError("Lila database must be a private regular file")
        _check_private_directory(self._path.parent)
        _check_private_directory(self._path)

    def _verify_backup_file(self, path: Path) -> int:
        uri = path.as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as snapshot:
            return self._validate_backup(snapshot, require_current_schema=False)

    def _ensure_initialized_sync(self) -> None:
        with self._init_lock:
            if self._initialized:
                return
            self._initialize_sync()
            self._initialized = True

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self._path), timeout=5.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA secure_delete=ON")
        connection.execute("PRAGMA temp_store=MEMORY")
        return connection

    def _backup_sync(self, destination: Path, *, require_current_schema: bool) -> int:
        self._check_private_database_file()
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _check_private_directory(destination.parent)
        if os.path.lexists(destination) or _has_sqlite_sidecars(destination):
            raise FileExistsError("Lila backup destination already exists or has SQLite sidecars")

        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{destination.name}.", suffix=".backup.tmp", dir=destination.parent
        )
        temporary = Path(temporary_name)
        os.close(descriptor)
        try:
            if _is_windows_platform():
                _check_private_directory(temporary)
            else:
                os.chmod(temporary, 0o600)
            source_uri = self._path.as_uri() + "?mode=ro"
            with closing(sqlite3.connect(str(temporary), timeout=5.0, isolation_level=None)) as snapshot:
                with closing(sqlite3.connect(source_uri, uri=True, timeout=5.0)) as source:
                    source.backup(snapshot)
                if snapshot.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                    raise LilaStoreIntegrityError("Lila backup could not be made standalone")
                version = self._validate_backup(snapshot, require_current_schema=require_current_schema)
            if _has_sqlite_sidecars(destination):
                raise FileExistsError("Lila backup destination already exists or has SQLite sidecars")
            os.link(temporary, destination)
            return version
        finally:
            temporary.unlink(missing_ok=True)
            temporary.with_name(temporary.name + "-journal").unlink(missing_ok=True)

    def _validate_backup(self, snapshot: sqlite3.Connection, *, require_current_schema: bool) -> int:
        try:
            result = snapshot.execute("PRAGMA integrity_check").fetchall()
        except sqlite3.DatabaseError:
            raise LilaStoreIntegrityError("Lila backup failed SQLite integrity validation") from None
        if result != [("ok",)]:
            raise LilaStoreIntegrityError("Lila backup failed SQLite integrity validation")
        return self._validate_backup_data(snapshot, require_current_schema=require_current_schema)

    def _validate_backup_data(
        self, snapshot: sqlite3.Connection, *, require_current_schema: bool,
    ) -> int:
        """Check authenticated records one at a time in the private snapshot."""
        try:
            version = snapshot.execute("PRAGMA user_version").fetchone()[0]
            row = snapshot.execute("SELECT key_check FROM lila_meta WHERE singleton=1").fetchone()
            if (
                not 1 <= version <= self._SCHEMA_VERSION
                or (require_current_schema and version != self._SCHEMA_VERSION)
                or row is None
                or not isinstance(row[0], bytes)
                or not hmac.compare_digest(row[0], self._key_check())
            ):
                raise LilaStoreIntegrityError("Snapshot schema or key does not match the store")
            if snapshot.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise LilaStoreIntegrityError("Snapshot contains invalid references")
            tables = {
                name for (name,) in snapshot.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            schema_tables = {
                "lila_meta": 1,
                "lila_messages": 1,
                "lila_memories": 1,
                "lila_memory_terms": 2,
                "lila_turn_requests": 3,
                "lila_turn_metadata": 4,
                "lila_providers": 5,
                "lila_conversation_models": 6,
                "lila_character_profiles": 7,
                "lila_memory_revisions": 8,
                "lila_memory_jobs": 9,
                "lila_memory_exclusions": 10,
                "lila_memory_source_exclusions": 11,
                "lila_memory_maintenance": 12,
                "lila_memory_vectors": 14,
                "lila_memory_vector_checkpoint": 15,
                "lila_identity_revisions": 16,
                "lila_continuity_revisions": 17,
                "lila_agent_task_revisions": 18,
            }
            if any(name not in tables for name, added in schema_tables.items() if version >= added):
                raise LilaStoreIntegrityError("Snapshot is missing a required table")
            if version >= 13:
                job_columns = {row[1] for row in snapshot.execute("PRAGMA table_info(lila_memory_jobs)")}
                if not {"requires_model", "retry_after_ms"} <= job_columns:
                    raise LilaStoreIntegrityError("Snapshot is missing required memory queue columns")

            for owner, conversation, sequence, role, nonce, ciphertext in snapshot.execute(
                "SELECT owner_key, conversation_key, sequence, role, nonce, ciphertext FROM lila_messages"
            ):
                content = self._decrypt(
                    nonce, ciphertext, self._aad("message", owner, conversation, f"{sequence}:{role}"),
                )
                ConversationMessage(role=role, content=content.decode("utf-8"))
            for owner, memory, nonce, ciphertext in snapshot.execute(
                "SELECT owner_key, memory_key, nonce, ciphertext FROM lila_memories"
            ):
                self._decode_memory(owner, memory, nonce, ciphertext)
            if "lila_memory_revisions" in tables:
                for owner, memory, revision, nonce, ciphertext in snapshot.execute(
                    "SELECT owner_key, memory_key, revision, nonce, ciphertext FROM lila_memory_revisions"
                ):
                    self._decode_memory_revision(owner, memory, revision, nonce, ciphertext)
            if "lila_memory_vectors" in tables:
                for owner, memory, profile, nonce, ciphertext in snapshot.execute(
                    "SELECT owner_key, memory_key, profile_key, nonce, ciphertext FROM lila_memory_vectors"
                ):
                    self._decode_memory_vector(owner, memory, profile, nonce, ciphertext)
            if "lila_memory_jobs" in tables:
                for owner, conversation, sequence, nonce, ciphertext in snapshot.execute(
                    "SELECT owner_key, conversation_key, sequence, nonce, ciphertext FROM lila_memory_jobs"
                ):
                    self._decode_memory_job(owner, conversation, sequence, nonce, ciphertext)
            if "lila_turn_requests" in tables:
                for owner, request, conversation, nonce, ciphertext in snapshot.execute(
                    "SELECT owner_key, request_key, conversation_key, response_nonce, response_ciphertext "
                    "FROM lila_turn_requests WHERE state='completed'"
                ):
                    plaintext = self._decrypt(nonce, ciphertext, self._aad("turn_response", owner, request))
                    response = CoreTurnResponse.model_validate_json(plaintext)
                    if self._resource_key("conversation", response.conversation_id, 128) != conversation:
                        raise LilaStoreIntegrityError("Snapshot turn belongs to a different conversation")
            if "lila_providers" in tables:
                for owner, provider, nonce, ciphertext in snapshot.execute(
                    "SELECT owner_key, provider_key, nonce, ciphertext FROM lila_providers"
                ):
                    self._decode_provider(owner, provider, nonce, ciphertext)
            if "lila_conversation_models" in tables:
                for owner, conversation, provider, nonce, ciphertext in snapshot.execute(
                    "SELECT owner_key, conversation_key, provider_key, nonce, ciphertext "
                    "FROM lila_conversation_models"
                ):
                    self._decode_conversation_model(owner, conversation, provider, nonce, ciphertext)
            if "lila_character_profiles" in tables:
                for owner, nonce, ciphertext in snapshot.execute(
                    "SELECT owner_key, nonce, ciphertext FROM lila_character_profiles"
                ):
                    self._decode_character_profile(owner, nonce, ciphertext)
            if "lila_identity_revisions" in tables:
                previous_owner = previous = None
                for owner, revision, nonce, ciphertext in snapshot.execute(
                    "SELECT owner_key, revision, nonce, ciphertext FROM lila_identity_revisions "
                    "ORDER BY owner_key, revision"
                ):
                    record = self._decode_identity(owner, revision, nonce, ciphertext)
                    if owner != previous_owner:
                        if revision != 1:
                            raise LilaStoreIntegrityError("Snapshot identity has no first revision")
                    elif revision != previous.revision + 1 or record.identity_id != previous.identity_id:
                        raise LilaStoreIntegrityError("Snapshot identity revision history is inconsistent")
                    if record.applied_proposal_id is not None:
                        approved = self._read_continuity_record(snapshot, owner, record.applied_proposal_id)
                        if (
                            approved is None or not isinstance(approved.value, IdentityProposal)
                            or approved.value.status != "accepted" or approved.value.lifetime != "persistent"
                            or approved.value.expected_identity_revision != revision - 1
                            or approved.value.attributes != record.attributes
                        ):
                            raise LilaStoreIntegrityError("Snapshot identity proposal approval is inconsistent")
                    previous_owner, previous = owner, record
            if "lila_continuity_revisions" in tables:
                previous_key = None
                previous = None
                validated_owner = None
                for owner, key, revision, context_key, recorded_at_ms, nonce, ciphertext in snapshot.execute(
                    "SELECT owner_key, record_key, revision, context_key, recorded_at_ms, nonce, ciphertext "
                    "FROM lila_continuity_revisions "
                    "ORDER BY owner_key, record_key, revision"
                ):
                    if owner != validated_owner:
                        self._verify_checkpoint(snapshot, owner)
                        validated_owner = owner
                    record = self._decode_continuity_revision(owner, key, revision, nonce, ciphertext)
                    if context_key != self._continuity_record_context_key(owner, record) or (
                        recorded_at_ms != record.recorded_at_ms
                    ):
                        raise LilaStoreIntegrityError("Snapshot continuity lookup metadata is inconsistent")
                    if (owner, key) != previous_key:
                        if revision != 1:
                            raise LilaStoreIntegrityError("Snapshot continuity record has no first revision")
                    elif revision != previous.revision + 1 or record.value.kind != previous.value.kind:
                        raise LilaStoreIntegrityError("Snapshot continuity revision history is inconsistent")
                    previous_key, previous = (owner, key), record
            if version >= 18:
                previous_task = None
                previous_record = None
                for owner, key, revision, request_key, nonce, ciphertext in snapshot.execute(
                    "SELECT owner_key, task_key, revision, request_key, nonce, ciphertext "
                    "FROM lila_agent_task_revisions ORDER BY owner_key, task_key, revision"
                ):
                    record = self._decode_agent_task(owner, key, revision, request_key, nonce, ciphertext)
                    if (owner, key) != previous_task:
                        identity = self._read_identity(snapshot, owner, record.identity_revision)
                        if (
                            revision != 1 or record.state is not TaskState.CREATED
                            or identity is None or identity.identity_id != record.identity_id
                        ):
                            raise LilaStoreIntegrityError("Snapshot task creation is inconsistent")
                    else:
                        try:
                            check_successor(previous_record, record)
                        except TaskConflict:
                            raise LilaStoreIntegrityError("Snapshot task history is inconsistent") from None
                    previous_task, previous_record = (owner, key), record
            return version
        except (LilaStoreIntegrityError, sqlite3.DatabaseError, TypeError, ValueError):
            raise LilaStoreIntegrityError("Lila backup failed authenticated data validation") from None

    def _initialize_sync(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _check_private_directory(self._path.parent)
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        if self._path.is_symlink():
            raise RuntimeError("Lila database path must not be a symbolic link")
        descriptor = os.open(self._path, flags, 0o600)
        try:
            file_stat = os.fstat(descriptor)
            if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_nlink != 1:
                raise RuntimeError("Lila database path must be a private regular file")
            if _is_windows_platform():
                _check_private_directory(self._path)
            else:
                os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)

        connection = self._connect()
        try:
            mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            if str(mode).lower() != "wal":
                raise RuntimeError("SQLite WAL mode is required for Lila persistence")
            connection.execute("BEGIN IMMEDIATE")
            try:
                version = int(connection.execute("PRAGMA user_version").fetchone()[0])
                if version == 0:
                    connection.execute(
                        """CREATE TABLE lila_messages (
                            owner_key TEXT NOT NULL,
                            conversation_key TEXT NOT NULL,
                            sequence INTEGER NOT NULL CHECK(sequence > 0),
                            role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                            nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                            ciphertext BLOB NOT NULL,
                            created_at_ms INTEGER NOT NULL,
                            PRIMARY KEY(owner_key, conversation_key, sequence)
                        ) WITHOUT ROWID"""
                    )
                    connection.execute(
                        """CREATE TABLE lila_meta (
                            singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                            key_check BLOB NOT NULL
                        )"""
                    )
                    connection.execute(
                        "INSERT INTO lila_meta(singleton, key_check) VALUES(1, ?)",
                        (self._key_check(),),
                    )
                    connection.execute(
                        """CREATE TABLE lila_memories (
                            owner_key TEXT NOT NULL,
                            memory_key TEXT NOT NULL,
                            nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                            ciphertext BLOB NOT NULL,
                            created_at_ms INTEGER NOT NULL,
                            updated_at_ms INTEGER NOT NULL,
                            PRIMARY KEY(owner_key, memory_key)
                        ) WITHOUT ROWID"""
                    )
                    version = 1
                elif not 1 <= version <= self._SCHEMA_VERSION:
                    raise RuntimeError("Unsupported Lila database schema version")
                else:
                    row = connection.execute(
                        "SELECT key_check FROM lila_meta WHERE singleton=1"
                    ).fetchone()
                    if row is None or not hmac.compare_digest(bytes(row[0]), self._key_check()):
                        raise LilaStoreIntegrityError("Lila storage key does not match the database")
                    # A different Lila development branch also used v7, but
                    # did not have this encrypted table. Do not silently adopt
                    # that layout or recreate a missing v7 profile as empty.
                    if version >= 7 and connection.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        ("lila_character_profiles",),
                    ).fetchone() is None:
                        raise LilaStoreIntegrityError(
                            "Lila schema is missing the required character profile table"
                        )

                # Version 2 adds an owner-bound HMAC term index. Existing
                # encrypted memories are backfilled below in restartable batches.
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_memory_terms (
                        owner_key TEXT NOT NULL,
                        memory_key TEXT NOT NULL,
                        term_key TEXT NOT NULL,
                        PRIMARY KEY(owner_key, term_key, memory_key),
                        FOREIGN KEY(owner_key, memory_key)
                            REFERENCES lila_memories(owner_key, memory_key)
                            ON DELETE CASCADE
                    ) WITHOUT ROWID"""
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_lila_memory_terms_owner_memory "
                    "ON lila_memory_terms(owner_key, memory_key)"
                )
                # Version 3 stores encrypted, replayable results for authenticated
                # idempotency keys. Raw keys, messages, and responses are never indexed.
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_turn_requests (
                        owner_key TEXT NOT NULL,
                        request_key TEXT NOT NULL,
                        conversation_key TEXT NOT NULL,
                        request_digest TEXT NOT NULL,
                        state TEXT NOT NULL CHECK(state IN ('pending', 'completed')),
                        response_nonce BLOB,
                        response_ciphertext BLOB,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL,
                        PRIMARY KEY(owner_key, request_key),
                        CHECK(
                            (state='pending' AND response_nonce IS NULL AND response_ciphertext IS NULL)
                            OR
                            (state='completed' AND response_nonce IS NOT NULL
                                AND length(response_nonce)=12 AND response_ciphertext IS NOT NULL)
                        )
                    ) WITHOUT ROWID"""
                )
                # Version 4 stores non-secret model identity separately from encrypted text.
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_turn_metadata (
                        owner_key TEXT NOT NULL,
                        conversation_key TEXT NOT NULL,
                        assistant_sequence INTEGER NOT NULL CHECK(assistant_sequence > 0),
                        provider_id TEXT CHECK(provider_id IS NULL OR length(provider_id) BETWEEN 1 AND 64),
                        model_id TEXT CHECK(model_id IS NULL OR length(model_id) BETWEEN 1 AND 256),
                        PRIMARY KEY(owner_key, conversation_key, assistant_sequence),
                        FOREIGN KEY(owner_key, conversation_key, assistant_sequence)
                            REFERENCES lila_messages(owner_key, conversation_key, sequence)
                            ON DELETE CASCADE,
                        CHECK(provider_id IS NOT NULL OR model_id IS NOT NULL)
                    ) WITHOUT ROWID"""
                )
                # Version 5 stores owner-managed provider configuration as authenticated ciphertext.
                # Provider IDs and owner IDs are represented only by HMAC-derived indexes.
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_providers (
                        owner_key TEXT NOT NULL,
                        provider_key TEXT NOT NULL,
                        nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                        ciphertext BLOB NOT NULL,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL,
                        PRIMARY KEY(owner_key, provider_key)
                    ) WITHOUT ROWID"""
                )
                # Version 6 stores the selected provider/model per owner conversation.
                # The provider ID and model ID are authenticated ciphertext; indexes
                # contain only HMAC-derived owner/conversation/provider keys.
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_conversation_models (
                        owner_key TEXT NOT NULL,
                        conversation_key TEXT NOT NULL,
                        provider_key TEXT NOT NULL,
                        nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                        ciphertext BLOB NOT NULL,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL,
                        PRIMARY KEY(owner_key, conversation_key)
                    ) WITHOUT ROWID"""
                )
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_character_profiles (
                        owner_key TEXT PRIMARY KEY NOT NULL,
                        nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                        ciphertext BLOB NOT NULL
                    ) WITHOUT ROWID"""
                )
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_memory_revisions (
                        owner_key TEXT NOT NULL,
                        memory_key TEXT NOT NULL,
                        revision INTEGER NOT NULL CHECK(revision > 0),
                        nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                        ciphertext BLOB NOT NULL,
                        PRIMARY KEY(owner_key, memory_key, revision),
                        FOREIGN KEY(owner_key, memory_key)
                            REFERENCES lila_memories(owner_key, memory_key) ON DELETE CASCADE
                    ) WITHOUT ROWID"""
                )
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_memory_jobs (
                        owner_key TEXT NOT NULL,
                        conversation_key TEXT NOT NULL,
                        sequence INTEGER NOT NULL,
                        nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                        ciphertext BLOB NOT NULL,
                        PRIMARY KEY(owner_key, conversation_key, sequence),
                        FOREIGN KEY(owner_key, conversation_key, sequence)
                            REFERENCES lila_messages(owner_key, conversation_key, sequence) ON DELETE CASCADE
                    ) WITHOUT ROWID"""
                )
                connection.execute(_MEMORY_EXCLUSIONS_SCHEMA)
                connection.execute(_MEMORY_SOURCE_EXCLUSIONS_SCHEMA)
                job_columns = {row[1] for row in connection.execute("PRAGMA table_info(lila_memory_jobs)")}
                if "requires_model" not in job_columns:
                    connection.execute(
                        "ALTER TABLE lila_memory_jobs ADD COLUMN requires_model INTEGER NOT NULL "
                        "DEFAULT 0 CHECK(requires_model IN (0, 1))"
                    )
                if "retry_after_ms" not in job_columns:
                    connection.execute(
                        "ALTER TABLE lila_memory_jobs ADD COLUMN retry_after_ms INTEGER NOT NULL DEFAULT 0"
                    )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_lila_memory_model_jobs "
                    "ON lila_memory_jobs(retry_after_ms, owner_key, conversation_key, sequence) WHERE requires_model=1"
                )
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_memory_maintenance (
                        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                        updated_at_ms INTEGER NOT NULL,
                        owner_key TEXT NOT NULL,
                        memory_key TEXT NOT NULL
                    )"""
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_lila_memories_retention "
                    "ON lila_memories(updated_at_ms, owner_key, memory_key)"
                )
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_memory_vectors (
                        owner_key TEXT NOT NULL,
                        memory_key TEXT NOT NULL,
                        profile_key TEXT NOT NULL,
                        nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                        ciphertext BLOB NOT NULL,
                        PRIMARY KEY(owner_key, memory_key),
                        FOREIGN KEY(owner_key, memory_key)
                            REFERENCES lila_memories(owner_key, memory_key) ON DELETE CASCADE
                    ) WITHOUT ROWID"""
                )
                connection.execute(
                    """CREATE TRIGGER IF NOT EXISTS lila_memory_vector_invalidate
                    AFTER UPDATE OF ciphertext ON lila_memories
                    BEGIN
                        DELETE FROM lila_memory_vectors WHERE owner_key=old.owner_key AND memory_key=old.memory_key;
                    END"""
                )
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_memory_vector_checkpoint (
                        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                        profile_key TEXT NOT NULL,
                        owner_key TEXT NOT NULL,
                        memory_key TEXT NOT NULL
                    )"""
                )
                if version < 16:
                    connection.execute(
                        """CREATE TABLE IF NOT EXISTS lila_identity_revisions (
                            owner_key TEXT NOT NULL,
                            revision INTEGER NOT NULL CHECK(revision > 0),
                            nonce BLOB NOT NULL,
                            ciphertext BLOB NOT NULL,
                            PRIMARY KEY(owner_key, revision)
                        ) WITHOUT ROWID"""
                    )
                elif connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='lila_identity_revisions'"
                ).fetchone() is None:
                    raise LilaStoreIntegrityError("Lila store is missing identity revisions")
                if version < 17:
                    connection.execute(
                        """CREATE TABLE IF NOT EXISTS lila_continuity_revisions (
                            owner_key TEXT NOT NULL,
                            record_key TEXT NOT NULL,
                            revision INTEGER NOT NULL CHECK(revision > 0),
                            context_key TEXT,
                            recorded_at_ms INTEGER NOT NULL,
                            nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                            ciphertext BLOB NOT NULL,
                            PRIMARY KEY(owner_key, record_key, revision)
                        ) WITHOUT ROWID"""
                    )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_lila_continuity_context "
                        "ON lila_continuity_revisions(owner_key, context_key, recorded_at_ms DESC, record_key)"
                    )
                elif connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='lila_continuity_revisions'"
                ).fetchone() is None:
                    raise LilaStoreIntegrityError("Lila store is missing continuity revisions")
                if version < 18:
                    connection.execute(
                        """CREATE TABLE IF NOT EXISTS lila_agent_task_revisions (
                            owner_key TEXT NOT NULL,
                            task_key TEXT NOT NULL,
                            revision INTEGER NOT NULL CHECK(revision > 0),
                            request_key TEXT,
                            nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                            ciphertext BLOB NOT NULL,
                            CHECK((revision = 1) = (request_key IS NOT NULL)),
                            PRIMARY KEY(owner_key, task_key, revision),
                            UNIQUE(owner_key, request_key)
                        ) WITHOUT ROWID"""
                    )
                elif connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='lila_agent_task_revisions'"
                ).fetchone() is None:
                    raise LilaStoreIntegrityError("Lila store is missing agent task revisions")
                connection.execute(f"PRAGMA user_version={self._SCHEMA_VERSION}")
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

        self._backfill_memory_terms_sync()

    def _backfill_memory_terms_sync(self) -> None:
        """Index legacy encrypted memories in small, restartable transactions."""
        while True:
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    rows = connection.execute(
                        """SELECT m.owner_key, m.memory_key, m.nonce, m.ciphertext
                        FROM lila_memories AS m
                        WHERE NOT EXISTS (
                            SELECT 1 FROM lila_memory_terms AS t
                            WHERE t.owner_key=m.owner_key AND t.memory_key=m.memory_key
                        )
                        ORDER BY m.owner_key, m.memory_key
                        LIMIT ?""",
                        (self._MEMORY_BACKFILL_BATCH,),
                    ).fetchall()
                    if not rows:
                        connection.execute("COMMIT")
                        return

                    for row in rows:
                        owner_key = str(row["owner_key"])
                        memory_key = str(row["memory_key"])
                        memory = self._decode_memory(
                            owner_key, memory_key, row["nonce"], row["ciphertext"]
                        )
                        term_keys = self._term_keys(owner_key, memory.content)
                        indexed_terms = term_keys or ("",)
                        connection.executemany(
                            "INSERT OR IGNORE INTO lila_memory_terms(owner_key, memory_key, term_key) "
                            "VALUES(?, ?, ?)",
                            ((owner_key, memory_key, term_key) for term_key in indexed_terms),
                        )
                    connection.execute("COMMIT")
                except BaseException:
                    connection.execute("ROLLBACK")
                    raise
            finally:
                connection.close()

            if len(rows) < self._MEMORY_BACKFILL_BATCH:
                return


    def _owner_key(self, principal_id: str) -> str:
        if not isinstance(principal_id, str) or not principal_id.strip() or len(principal_id) > 256:
            raise ValueError("principal_id must be a non-empty authenticated subject")
        return hmac.new(self._index_key, b"owner\0" + principal_id.encode("utf-8"), hashlib.sha256).hexdigest()

    def _resource_key(self, kind: str, value: str, maximum: int) -> str:
        if not isinstance(value, str) or not value.strip() or len(value) > maximum:
            raise ValueError(f"{kind} must be a non-empty string within its supported length")
        return hmac.new(self._index_key, kind.encode("ascii") + b"\0" + value.encode("utf-8"), hashlib.sha256).hexdigest()

    def _key_check(self) -> bytes:
        return hmac.new(self._index_key, b"lila-store-key-check-v1", hashlib.sha256).digest()

    @staticmethod
    def _aad(kind: str, owner_key: str, resource_key: str, suffix: str = "") -> bytes:
        return f"lila:v1:{kind}:{owner_key}:{resource_key}:{suffix}".encode("ascii")

    def _encrypt(self, plaintext: bytes, aad: bytes) -> tuple[bytes, bytes]:
        nonce = os.urandom(self._NONCE_BYTES)
        return nonce, self._cipher.encrypt(nonce, plaintext, aad)

    def _decrypt(self, nonce: bytes, ciphertext: bytes, aad: bytes) -> bytes:
        if not isinstance(nonce, bytes) or not isinstance(ciphertext, bytes):
            raise LilaStoreIntegrityError("Stored Lila data failed authentication")
        try:
            return self._cipher.decrypt(nonce, ciphertext, aad)
        except (InvalidTag, ValueError, TypeError):
            raise LilaStoreIntegrityError("Stored Lila data failed authentication") from None

    def _decode_memory(
        self, owner_key: str, memory_key: str, nonce: bytes, ciphertext: bytes
    ) -> MemorySnippet:
        plaintext = self._decrypt(
            nonce, ciphertext, self._aad("memory", owner_key, memory_key)
        )
        try:
            payload = json.loads(plaintext.decode("utf-8"))
            return MemorySnippet.model_validate(payload)
        except Exception:
            raise LilaStoreIntegrityError("Stored Lila data failed validation") from None

    @staticmethod
    def _tokens(value: str, limit: int = 256) -> tuple[str, ...]:
        """Return a stable, bounded set of Unicode word tokens."""
        seen: set[str] = set()
        tokens: list[str] = []
        for match in re.finditer(r"[^\W_]+", value.casefold(), flags=re.UNICODE):
            token = match.group(0)
            if token in seen:
                continue
            seen.add(token)
            tokens.append(token)
            if len(tokens) >= limit:
                break
        return tuple(tokens)

    def _term_keys(
        self, owner_key: str, value: str, limit: int = 256
    ) -> tuple[str, ...]:
        """Hash normalized terms with a domain-separated, owner-bound HMAC."""
        return tuple(sorted(
            hmac.new(
                self._index_key,
                b"memory-term-v1\0"
                + owner_key.encode("ascii")
                + b"\0"
                + token.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            for token in self._tokens(value, limit)
        ))


    async def load_recent_messages(self, *, principal_id: str, conversation_id: str, limit: int) -> Sequence[ConversationMessage]:
        if not 0 <= limit <= 100:
            raise ValueError("history limit must be between 0 and 100")
        if limit == 0:
            return ()
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        conversation_key = self._resource_key("conversation", conversation_id, 128)
        return await asyncio.to_thread(self._load_recent_sync, owner_key, conversation_key, limit)

    def _load_recent_sync(self, owner_key: str, conversation_key: str, limit: int) -> tuple[ConversationMessage, ...]:
        with closing(self._connect()) as connection:
            connection.execute("BEGIN")
            rows = connection.execute(
                "SELECT m.sequence, m.role, m.nonce, m.ciphertext FROM lila_messages AS m "
                "WHERE m.owner_key=? AND m.conversation_key=? AND NOT EXISTS ("
                "SELECT 1 FROM lila_memory_source_exclusions AS x WHERE x.owner_key=m.owner_key "
                "AND x.conversation_key=m.conversation_key AND x.sequence=m.sequence"
                ") ORDER BY m.sequence DESC LIMIT ?",
                (owner_key, conversation_key, limit),
            ).fetchall()
            excluded = self._find_deleted_memory_replays(connection, owner_key, conversation_key, rows)
        messages = []
        for row in reversed(rows):
            sequence = int(row["sequence"])
            if sequence in excluded:
                continue
            role = str(row["role"])
            plaintext = self._decrypt(
                row["nonce"],
                row["ciphertext"],
                self._aad("message", owner_key, conversation_key, f"{sequence}:{role}"),
            )
            try:
                content = plaintext.decode("utf-8")
                messages.append(ConversationMessage(role=role, content=content))
            except Exception:
                raise LilaStoreIntegrityError("Stored Lila data failed validation") from None
        return tuple(messages)

    def _find_deleted_memory_replays(
        self, connection: sqlite3.Connection, owner_key: str, conversation_key: str, rows: list[sqlite3.Row],
    ) -> set[int]:
        if not rows or connection.execute(
            "SELECT 1 FROM lila_memory_exclusions WHERE owner_key=? LIMIT 1", (owner_key,)
        ).fetchone() is None:
            return set()
        # Inspect the preceding user message even if its assistant reply is
        # the oldest entry and the user message is outside the result window.
        source_sequences = {
            row["sequence"] if row["role"] == "user" else row["sequence"] - 1
            for row in rows
        }
        placeholders = ",".join("?" for _ in source_sequences)
        candidates: dict[str, set[int]] = {}
        for sequence, nonce, ciphertext in connection.execute(
            "SELECT sequence, nonce, ciphertext FROM lila_messages "
            f"WHERE owner_key=? AND conversation_key=? AND role='user' AND sequence IN ({placeholders})",
            (owner_key, conversation_key, *source_sequences),
        ):
            content = self._decrypt(
                nonce, ciphertext, self._aad("message", owner_key, conversation_key, f"{sequence}:user")
            ).decode("utf-8")
            extracted = extract_user_memory(content)
            if extracted is None:
                continue
            normalized = normalize_memory_content(extracted.content)
            if normalized:
                memory_id = self._captured_memory_id(owner_key, normalized, extracted.kind)
                key = self._resource_key("memory", memory_id, 128)
                candidates.setdefault(key, set()).update((sequence, sequence + 1))
        if not candidates:
            return set()
        placeholders = ",".join("?" for _ in candidates)
        return {
            sequence for (key,) in connection.execute(
                f"SELECT memory_key FROM lila_memory_exclusions WHERE owner_key=? AND memory_key IN ({placeholders})",
                (owner_key, *candidates),
            )
            for sequence in candidates[key]
        }

    async def load_conversation_page(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        limit: int = 20,
        before_sequence: int | None = None,
    ) -> tuple[tuple[StoredConversationMessage, ...], int | None]:
        """Load one bounded page, oldest first, for one authenticated owner.

        The cursor is exclusive: a subsequent page returns only lower sequence
        values. Unknown conversations intentionally return an empty page.
        """
        if not 1 <= limit <= 20:
            raise ValueError("history page limit must be between 1 and 20")
        if before_sequence is not None and before_sequence < 1:
            raise ValueError("history cursor must be positive")
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        conversation_key = self._resource_key("conversation", conversation_id, 128)
        return await asyncio.to_thread(
            self._load_conversation_page_sync,
            owner_key,
            conversation_key,
            limit,
            before_sequence,
        )

    def _load_conversation_page_sync(
        self,
        owner_key: str,
        conversation_key: str,
        limit: int,
        before_sequence: int | None,
    ) -> tuple[tuple[StoredConversationMessage, ...], int | None]:
        connection = self._connect()
        try:
            if before_sequence is None:
                rows = connection.execute(
                    "SELECT m.sequence, m.role, m.nonce, m.ciphertext, m.created_at_ms, "
                    "t.provider_id, t.model_id FROM lila_messages AS m "
                    "LEFT JOIN lila_turn_metadata AS t ON "
                    "t.owner_key=m.owner_key AND t.conversation_key=m.conversation_key "
                    "AND t.assistant_sequence=m.sequence "
                    "WHERE m.owner_key=? AND m.conversation_key=? "
                    "ORDER BY m.sequence DESC LIMIT ?",
                    (owner_key, conversation_key, limit + 1),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT m.sequence, m.role, m.nonce, m.ciphertext, m.created_at_ms, "
                    "t.provider_id, t.model_id FROM lila_messages AS m "
                    "LEFT JOIN lila_turn_metadata AS t ON "
                    "t.owner_key=m.owner_key AND t.conversation_key=m.conversation_key "
                    "AND t.assistant_sequence=m.sequence "
                    "WHERE m.owner_key=? AND m.conversation_key=? AND m.sequence < ? "
                    "ORDER BY m.sequence DESC LIMIT ?",
                    (owner_key, conversation_key, before_sequence, limit + 1),
                ).fetchall()
        finally:
            connection.close()

        has_more = len(rows) > limit
        page_rows = rows[:limit]
        messages = tuple(
            self._decode_conversation_message(owner_key, conversation_key, row) for row in reversed(page_rows)
        )
        next_cursor = int(page_rows[-1]["sequence"]) if has_more and page_rows else None
        return messages, next_cursor

    def _decode_conversation_message(
        self, owner_key: str, conversation_key: str, row: sqlite3.Row
    ) -> StoredConversationMessage:
        sequence = int(row["sequence"])
        role = str(row["role"])
        plaintext = self._decrypt(
            row["nonce"], row["ciphertext"],
            self._aad("message", owner_key, conversation_key, f"{sequence}:{role}"),
        )
        try:
            return StoredConversationMessage(
                sequence=sequence,
                role=role,
                content=plaintext.decode("utf-8"),
                created_at_epoch_millis=int(row["created_at_ms"]),
                provider_id=row["provider_id"],
                model_id=row["model_id"],
            )
        except Exception:
            raise LilaStoreIntegrityError("Stored Lila data failed validation") from None

    def _idempotency_material(
        self,
        principal_id: str,
        conversation_id: str,
        idempotency_key: str,
        user_message: str,
        model_id: str | None = None,
    ) -> tuple[str, str, str, str]:
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValueError("idempotency_key must be a non-empty string")
        owner_key = self._owner_key(principal_id)
        conversation_key = self._resource_key("conversation", conversation_id, 128)
        request_key = self._resource_key("turn", idempotency_key, 128)
        selected = model_id if model_id is not None else "<configured-default>"
        digest = self._sign_turn_request(
            owner_key, conversation_key, f"{user_message}\0{selected}",
        )
        return owner_key, conversation_key, request_key, digest

    def _sign_turn_request(self, owner_key: str, conversation_key: str, body: str) -> str:
        message = "\0".join(("lila-idempotency-request-v1", owner_key, conversation_key, body))
        return hmac.new(
            self._index_key, message.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    async def reserve_idempotent_turn(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        idempotency_key: str,
        user_message: str,
        model_id: str | None = None,
    ) -> CoreTurnResponse | None:
        ConversationMessage(role="user", content=user_message)
        await self.initialize()
        owner_key, conversation_key, request_key, digest = self._idempotency_material(
            principal_id, conversation_id, idempotency_key, user_message, model_id
        )
        # Older stores did not include model selection in the signed request.
        # Match those rows only for a default-model retry whose message cannot
        # be mistaken for a model suffix in the newer encoding.
        legacy_digest = (
            self._sign_turn_request(owner_key, conversation_key, user_message)
            if model_id is None and "\0" not in user_message else None
        )
        return await asyncio.to_thread(
            self._load_or_reserve_idempotent_turn_sync,
            owner_key,
            conversation_key,
            request_key,
            digest,
            conversation_id,
            legacy_digest,
            reserve_if_missing=True,
        )

    async def get_idempotent_turn_result(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        idempotency_key: str,
    ) -> tuple[str, CoreTurnResponse | None]:
        """Read one owner's turn status without re-running provider generation."""
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValueError("idempotency_key must be a non-empty string")
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        conversation_key = self._resource_key("conversation", conversation_id, 128)
        request_key = self._resource_key("turn", idempotency_key, 128)
        return await asyncio.to_thread(
            self._get_idempotent_turn_result_sync,
            owner_key,
            conversation_key,
            request_key,
            conversation_id,
        )

    def _get_idempotent_turn_result_sync(
        self,
        owner_key: str,
        conversation_key: str,
        request_key: str,
        conversation_id: str,
    ) -> tuple[str, CoreTurnResponse | None]:
        cached: tuple[bytes, bytes] | None = None
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT conversation_key, state, response_nonce, response_ciphertext "
                "FROM lila_turn_requests WHERE owner_key=? AND request_key=?",
                (owner_key, request_key),
            ).fetchone()
            if row is None or row["conversation_key"] != conversation_key:
                return "not_found", None
            if row["state"] == "pending":
                return "pending", None
            if (
                row["state"] != "completed"
                or row["response_nonce"] is None
                or row["response_ciphertext"] is None
            ):
                raise LilaStoreIntegrityError("Stored Lila idempotency result is invalid")
            cached = (bytes(row["response_nonce"]), bytes(row["response_ciphertext"]))
        finally:
            connection.close()

        plaintext = self._decrypt(
            cached[0],
            cached[1],
            self._aad("turn_response", owner_key, request_key),
        )
        try:
            response = CoreTurnResponse.model_validate_json(plaintext)
        except Exception:
            raise LilaStoreIntegrityError("Stored Lila idempotency result failed validation") from None
        if response.conversation_id != conversation_id:
            raise LilaStoreIntegrityError("Stored Lila idempotency result belongs to another conversation")
        return "completed", response

    async def lookup_selected_turn_replay(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        idempotency_key: str,
        user_message: str,
        model_id: str,
    ) -> CoreTurnResponse | None:
        """Check an explicitly selected turn without creating a reservation."""
        await self.initialize()
        owner_key, conversation_key, request_key, digest = self._idempotency_material(
            principal_id, conversation_id, idempotency_key, user_message, model_id
        )
        return await asyncio.to_thread(
            self._load_or_reserve_idempotent_turn_sync,
            owner_key,
            conversation_key,
            request_key,
            digest,
            conversation_id,
            None,
            reserve_if_missing=False,
        )

    def _load_or_reserve_idempotent_turn_sync(
        self,
        owner_key: str,
        conversation_key: str,
        request_key: str,
        request_digest: str,
        conversation_id: str,
        legacy_digest: str | None,
        *,
        reserve_if_missing: bool,
    ) -> CoreTurnResponse | None:
        cached: tuple[bytes, bytes] | None = None
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE" if reserve_if_missing else "BEGIN")
            try:
                row = connection.execute(
                    "SELECT conversation_key, request_digest, state, response_nonce, response_ciphertext "
                    "FROM lila_turn_requests WHERE owner_key=? AND request_key=?",
                    (owner_key, request_key),
                ).fetchone()
                if row is None:
                    if reserve_if_missing:
                        now = int(time.time() * 1000)
                        connection.execute(
                            "INSERT INTO lila_turn_requests(owner_key, request_key, conversation_key, "
                            "request_digest, state, response_nonce, response_ciphertext, created_at_ms, updated_at_ms) "
                            "VALUES(?, ?, ?, ?, 'pending', NULL, NULL, ?, ?)",
                            (owner_key, request_key, conversation_key, request_digest, now, now),
                        )
                    connection.execute("COMMIT")
                    return None

                stored_digest = str(row["request_digest"])
                digest_matches = hmac.compare_digest(stored_digest, request_digest) or (
                    legacy_digest is not None and hmac.compare_digest(stored_digest, legacy_digest)
                )
                if row["conversation_key"] != conversation_key or not digest_matches:
                    raise IdempotencyKeyConflict(
                        "Idempotency key was already used for a different request"
                    )
                if row["state"] == "pending":
                    raise IdempotentTurnInProgress(
                        "An idempotent turn with this key is still pending"
                    )
                if row["state"] != "completed" or row["response_nonce"] is None:
                    raise LilaStoreIntegrityError("Stored Lila idempotency result is invalid")
                cached = (bytes(row["response_nonce"]), bytes(row["response_ciphertext"]))
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

        plaintext = self._decrypt(
            cached[0],
            cached[1],
            self._aad("turn_response", owner_key, request_key),
        )
        try:
            response = CoreTurnResponse.model_validate_json(plaintext)
        except Exception:
            raise LilaStoreIntegrityError("Stored Lila idempotency result failed validation") from None
        if response.conversation_id != conversation_id:
            raise LilaStoreIntegrityError("Stored Lila idempotency result belongs to another conversation")
        return response

    async def complete_idempotent_turn(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        idempotency_key: str,
        user_message: str,
        model_id: str | None = None,
        assistant_message: str,
        response: CoreTurnResponse,
    ) -> None:
        user = ConversationMessage(role="user", content=user_message)
        assistant = ConversationMessage(role="assistant", content=assistant_message)
        validated_response = CoreTurnResponse.model_validate(response)
        if validated_response.conversation_id != conversation_id:
            raise ValueError("idempotent response conversation does not match the request")
        await self.initialize()
        owner_key, conversation_key, request_key, digest = self._idempotency_material(
            principal_id, conversation_id, idempotency_key, user_message, model_id
        )
        response_payload = bytearray(validated_response.model_dump_json().encode("utf-8"))
        try:
            nonce, ciphertext = self._encrypt(
                bytes(response_payload),
                self._aad("turn_response", owner_key, request_key),
            )
        finally:
            response_payload[:] = bytes(len(response_payload))
        await asyncio.to_thread(
            self._complete_idempotent_turn_sync,
            owner_key,
            conversation_key,
            conversation_id,
            request_key,
            digest,
            user,
            assistant,
            nonce,
            ciphertext,
            validated_response.provider_id,
            validated_response.model_id,
        )

    def _complete_idempotent_turn_sync(
        self,
        owner_key: str,
        conversation_key: str,
        conversation_id: str,
        request_key: str,
        request_digest: str,
        user: ConversationMessage,
        assistant: ConversationMessage,
        response_nonce: bytes,
        response_ciphertext: bytes,
        provider_id: str | None,
        model_id: str | None,
    ) -> None:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                reservation = connection.execute(
                    "SELECT conversation_key, request_digest, state FROM lila_turn_requests "
                    "WHERE owner_key=? AND request_key=?",
                    (owner_key, request_key),
                ).fetchone()
                if (
                    reservation is None
                    or reservation["conversation_key"] != conversation_key
                    or not hmac.compare_digest(str(reservation["request_digest"]), request_digest)
                    or reservation["state"] != "pending"
                ):
                    raise IdempotencyKeyConflict("Idempotent turn reservation is no longer available")

                current = int(
                    connection.execute(
                        "SELECT COALESCE(MAX(sequence), 0) FROM lila_messages "
                        "WHERE owner_key=? AND conversation_key=?",
                        (owner_key, conversation_key),
                    ).fetchone()[0]
                )
                now = int(time.time() * 1000)
                for offset, message in enumerate((user, assistant), start=1):
                    sequence = current + offset
                    role = message.role
                    message_nonce, message_ciphertext = self._encrypt(
                        message.content.encode("utf-8"),
                        self._aad("message", owner_key, conversation_key, f"{sequence}:{role}"),
                    )
                    connection.execute(
                        "INSERT INTO lila_messages(owner_key, conversation_key, sequence, role, nonce, ciphertext, created_at_ms) "
                        "VALUES(?, ?, ?, ?, ?, ?, ?)",
                        (owner_key, conversation_key, sequence, role, message_nonce, message_ciphertext, now),
                    )
                self._insert_turn_metadata(
                    connection, owner_key, conversation_key, current + 2, provider_id, model_id
                )
                updated = connection.execute(
                    "UPDATE lila_turn_requests SET state='completed', response_nonce=?, "
                    "response_ciphertext=?, updated_at_ms=? WHERE owner_key=? AND request_key=? "
                    "AND request_digest=? AND state='pending'",
                    (
                        response_nonce,
                        response_ciphertext,
                        now,
                        owner_key,
                        request_key,
                        request_digest,
                    ),
                )
                if updated.rowcount != 1:
                    raise IdempotencyKeyConflict("Idempotent turn reservation is no longer available")
                self._enqueue_memory_job(connection, owner_key, conversation_key, conversation_id, current + 1)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    async def release_idempotent_turn(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        idempotency_key: str,
        user_message: str,
        model_id: str | None = None,
    ) -> None:
        await self.initialize()
        owner_key, conversation_key, request_key, digest = self._idempotency_material(
            principal_id, conversation_id, idempotency_key, user_message
        )
        await asyncio.to_thread(
            self._release_idempotent_turn_sync,
            owner_key,
            request_key,
            digest,
        )

    def _release_idempotent_turn_sync(
        self,
        owner_key: str,
        request_key: str,
        request_digest: str,
    ) -> None:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "DELETE FROM lila_turn_requests WHERE owner_key=? AND request_key=? "
                    "AND request_digest=? AND state='pending'",
                    (owner_key, request_key, request_digest),
                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    @staticmethod
    def _insert_turn_metadata(
        connection: sqlite3.Connection,
        owner_key: str,
        conversation_key: str,
        assistant_sequence: int,
        provider_id: str | None,
        model_id: str | None,
    ) -> None:
        if provider_id is None and model_id is None:
            return
        if provider_id is not None and (
            not isinstance(provider_id, str) or not provider_id.strip() or len(provider_id) > 64
        ):
            raise ValueError("provider_id must be a non-empty identifier within 64 characters")
        if model_id is not None and (
            not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 256
        ):
            raise ValueError("model_id must be a non-empty identifier within 256 characters")
        connection.execute(
            "INSERT INTO lila_turn_metadata(owner_key, conversation_key, assistant_sequence, provider_id, model_id) "
            "VALUES(?, ?, ?, ?, ?)",
            (owner_key, conversation_key, assistant_sequence, provider_id, model_id),
        )

    async def append_turn(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        user_message: str,
        assistant_message: str,
        provider_id: str | None = None,
        model_id: str | None = None,
    ) -> None:
        user = ConversationMessage(role="user", content=user_message)
        assistant = ConversationMessage(role="assistant", content=assistant_message)
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        conversation_key = self._resource_key("conversation", conversation_id, 128)
        await asyncio.to_thread(
            self._append_turn_sync, owner_key, conversation_key, conversation_id,
            user, assistant, provider_id, model_id
        )

    def _append_turn_sync(
        self,
        owner_key: str,
        conversation_key: str,
        conversation_id: str,
        user: ConversationMessage,
        assistant: ConversationMessage,
        provider_id: str | None,
        model_id: str | None,
    ) -> None:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                current = int(
                    connection.execute(
                        "SELECT COALESCE(MAX(sequence), 0) FROM lila_messages "
                        "WHERE owner_key=? AND conversation_key=?",
                        (owner_key, conversation_key),
                    ).fetchone()[0]
                )
                now = int(time.time() * 1000)
                for offset, message in enumerate((user, assistant), start=1):
                    sequence = current + offset
                    role = message.role
                    nonce, ciphertext = self._encrypt(
                        message.content.encode("utf-8"),
                        self._aad("message", owner_key, conversation_key, f"{sequence}:{role}"),
                    )
                    connection.execute(
                        "INSERT INTO lila_messages(owner_key, conversation_key, sequence, role, nonce, ciphertext, created_at_ms) "
                        "VALUES(?, ?, ?, ?, ?, ?, ?)",
                        (owner_key, conversation_key, sequence, role, nonce, ciphertext, now),
                    )
                self._insert_turn_metadata(
                    connection, owner_key, conversation_key, current + 2, provider_id, model_id
                )
                self._enqueue_memory_job(connection, owner_key, conversation_key, conversation_id, current + 1)
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    def _enqueue_memory_job(
        self, connection: sqlite3.Connection, owner_key: str, conversation_key: str,
        conversation_id: str, sequence: int,
    ) -> None:
        nonce, ciphertext = self._encrypt(
            conversation_id.encode("utf-8"),
            self._aad("memory_job", owner_key, conversation_key, str(sequence)),
        )
        connection.execute(
            "INSERT INTO lila_memory_jobs (owner_key, conversation_key, sequence, nonce, ciphertext) "
            "VALUES (?, ?, ?, ?, ?)",
            (owner_key, conversation_key, sequence, nonce, ciphertext),
        )

    def _decode_memory_job(
        self, owner_key: str, conversation_key: str, sequence: int, nonce: bytes, ciphertext: bytes
    ) -> str:
        plaintext = self._decrypt(
            nonce, ciphertext, self._aad("memory_job", owner_key, conversation_key, str(sequence))
        )
        conversation_id = plaintext.decode("utf-8")
        if self._resource_key("conversation", conversation_id, 128) != conversation_key:
            raise LilaStoreIntegrityError("Memory job belongs to a different conversation")
        return conversation_id

    async def run_memory_maintenance(
        self, stop: asyncio.Event, interval_seconds: int, *,
        archive_after_days: int = 0, archive_max_importance: float = 0.25,
        model_extractor: LocalModelMemoryExtractor | None = None,
        index_memory: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        """Process one bounded owner batch per tick without requiring an inference."""
        cursor = ""
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval_seconds)
            except TimeoutError:
                try:
                    cursor = await asyncio.to_thread(self._maintain_memory_queue, cursor)
                except Exception:
                    logger.warning("Lila memory maintenance deferred after queue selection failed")
                if archive_after_days and not stop.is_set():
                    cutoff_ms = time.time_ns() // 1_000_000 - archive_after_days * 86_400_000
                    try:
                        await asyncio.to_thread(
                            self._archive_stale_memories,
                            cutoff_ms=cutoff_ms, max_importance=archive_max_importance,
                        )
                    except Exception:
                        logger.warning("Lila memory maintenance deferred the archive sweep")
                if model_extractor is not None and not stop.is_set():
                    try:
                        await self.process_model_memory_job(model_extractor, now_ms=time.time_ns() // 1_000_000)
                    except Exception:
                        logger.warning("Lila memory maintenance deferred local model extraction")
                if index_memory is not None and not stop.is_set():
                    try:
                        await index_memory()
                    except Exception:
                        logger.warning("Lila memory maintenance deferred embedding indexing")

    def _archive_stale_memories(
        self, *, cutoff_ms: int, max_importance: float, batch_size: int = 32
    ) -> None:
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                cursor = connection.execute(
                    "SELECT updated_at_ms, owner_key, memory_key FROM lila_memory_maintenance WHERE singleton=1"
                ).fetchone()
                position = tuple(cursor) if cursor is not None else (-1, "", "")
                rows = connection.execute(
                    "SELECT updated_at_ms, owner_key, memory_key, nonce, ciphertext FROM lila_memories "
                    "WHERE updated_at_ms<? AND (updated_at_ms, owner_key, memory_key)>(?, ?, ?) "
                    "ORDER BY updated_at_ms, owner_key, memory_key LIMIT ?",
                    (cutoff_ms, *position, batch_size),
                ).fetchall()
                for _, owner_key, memory_key, nonce, ciphertext in rows:
                    old = self._decode_memory(owner_key, memory_key, nonce, ciphertext)
                    if old.state not in (None, "active") or old.metadata is None:
                        continue
                    if old.metadata.importance <= max_importance:
                        self._archive_memory_revision(connection, owner_key, memory_key, old)
                        self._update_memory_payload(
                            connection, owner_key, memory_key, old.model_copy(update={"state": "archived"})
                        )
                if len(rows) == batch_size:
                    connection.execute(
                        "INSERT OR REPLACE INTO lila_memory_maintenance VALUES (1, ?, ?, ?)",
                        tuple(rows[-1])[:3],
                    )
                else:
                    connection.execute("DELETE FROM lila_memory_maintenance WHERE singleton=1")

    def _maintain_memory_queue(self, after_owner: str) -> str:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT owner_key FROM lila_memory_jobs WHERE owner_key>? AND requires_model=0 "
                "ORDER BY owner_key LIMIT 1",
                (after_owner,),
            ).fetchone()
            if row is None and after_owner:
                row = connection.execute(
                    "SELECT owner_key FROM lila_memory_jobs WHERE requires_model=0 ORDER BY owner_key LIMIT 1"
                ).fetchone()
        if row is None:
            return ""
        owner_key = row[0]
        try:
            self._process_memory_jobs(owner_key)
        except Exception:
            logger.warning("Lila memory maintenance deferred an owner batch after processing failed")
        return owner_key

    def _process_memory_jobs(self, owner_key: str) -> None:
        with closing(self._connect()) as connection:
            if connection.execute(
                "SELECT 1 FROM lila_memory_jobs WHERE owner_key=? AND requires_model=0 LIMIT 1", (owner_key,)
            ).fetchone() is None:
                return
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                rows = connection.execute(
                    _MEMORY_JOB_ROWS + "WHERE j.owner_key=? AND m.role='user' AND j.requires_model=0 "
                    "ORDER BY j.conversation_key, j.sequence LIMIT 24",
                    (owner_key,),
                ).fetchall()
                for row in rows:
                    needs_model = self._integrate_memory_job(connection, owner_key, row)
                    operation = (
                        "UPDATE lila_memory_jobs SET requires_model=1" if needs_model
                        else "DELETE FROM lila_memory_jobs"
                    )
                    connection.execute(
                        operation + " WHERE owner_key=? AND conversation_key=? AND sequence=?",
                        (owner_key, row["conversation_key"], row["sequence"]),
                    )

    def _integrate_memory_job(
        self, connection: sqlite3.Connection, owner_key: str, row: sqlite3.Row
    ) -> bool:
        conversation_key, sequence = row["conversation_key"], row["sequence"]
        plaintext = self._decrypt(
            row["message_nonce"], row["message_ciphertext"],
            self._aad("message", owner_key, conversation_key, f"{sequence}:user"),
        )
        extracted = extract_user_memory(plaintext.decode("utf-8"))
        if extracted is None:
            return self._model_extraction_enabled
        self._capture_memory_job(connection, owner_key, row, extracted)
        return False

    def _capture_memory_job(
        self, connection: sqlite3.Connection, owner_key: str, row: sqlite3.Row, extracted: ExtractedMemory,
    ) -> None:
        conversation_key, sequence = row["conversation_key"], row["sequence"]
        content, kind, layer, origin = extracted
        normalized = normalize_memory_content(content)
        if not normalized:
            return
        memory_id = self._captured_memory_id(owner_key, normalized, kind)
        memory_key = self._resource_key("memory", memory_id, 128)
        if connection.execute(
            "SELECT 1 FROM lila_memory_exclusions WHERE owner_key=? AND memory_key=?",
            (owner_key, memory_key),
        ).fetchone() is not None:
            self._exclude_memory_source_turn(connection, owner_key, conversation_key, sequence)
            return
        conversation_id = self._decode_memory_job(
            owner_key, conversation_key, sequence, row["nonce"], row["ciphertext"]
        )
        source = MemoryEvidence(conversation_id=conversation_id, sequence=sequence)
        previous = connection.execute(
            "SELECT nonce, ciphertext FROM lila_memories WHERE owner_key=? AND memory_key=?",
            (owner_key, memory_key),
        ).fetchone()
        if previous is not None:
            memory = self._decode_memory(owner_key, memory_key, *previous)
            metadata = memory.metadata
            compatible_layers = (None, "episodic", "semantic") if layer == "episodic" else (None, layer)
            if (
                metadata is None or metadata.kind != kind
                or metadata.layer not in compatible_layers
                or memory.state not in (None, "active")
                or normalize_memory_content(memory.content) != normalized
                or len(metadata.evidence) >= 32
                or any(item.conversation_id == conversation_id for item in metadata.evidence)
            ):
                return
            evidence = (*metadata.evidence, source)
            updated_layer = metadata.layer or layer
            if (
                updated_layer == "episodic" and self._consolidation_min_sources
                and len({reference.conversation_id for reference in evidence}) >= self._consolidation_min_sources
            ):
                updated_layer = "semantic"
            self._archive_memory_revision(connection, owner_key, memory_key, memory)
            updated = memory.model_copy(update={"metadata": metadata.model_copy(update={
                "evidence": evidence,
                "layer": updated_layer,
                "observed_at_ms": max(metadata.observed_at_ms, row["created_at_ms"]),
            })})
            self._update_memory_payload(connection, owner_key, memory_key, updated)
            return
        conflicts = (
            self._mark_preference_conflicts(connection, owner_key, memory_id, normalized)
            if kind == "preference" else ()
        )
        claim_state, claim_links = self._resolve_matching_claim(
            connection, owner_key, memory_id, normalized, kind
        )
        memory = MemorySnippet(
            memory_id=memory_id,
            content=content,
            state="disputed" if conflicts else claim_state,
            related_memory_ids=conflicts or claim_links or None,
            metadata=MemoryMetadata(
                kind=kind, layer=layer, subject=content[:256], observed_at_ms=row["created_at_ms"],
                confidence=0.5 if kind == "hypothesis" or origin else 1.0, evidence=(source,), origin=origin,
            ),
        )
        nonce, ciphertext = self._encrypt(
            memory.model_dump_json(exclude_none=True).encode("utf-8"),
            self._aad("memory", owner_key, memory_key),
        )
        now = int(time.time() * 1000)
        cursor = connection.execute(
            "INSERT INTO lila_memories (owner_key, memory_key, nonce, ciphertext, created_at_ms, updated_at_ms) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(owner_key, memory_key) DO NOTHING",
            (owner_key, memory_key, nonce, ciphertext, now, now),
        )
        if cursor.rowcount:
            connection.executemany(
                "INSERT INTO lila_memory_terms (owner_key, memory_key, term_key) VALUES (?, ?, ?)",
                ((owner_key, memory_key, term) for term in (self._term_keys(owner_key, content) or ("",))),
            )

    async def process_model_memory_job(self, extractor: LocalModelMemoryExtractor, *, now_ms: int) -> None:
        row = await asyncio.to_thread(self._load_model_memory_job, now_ms)
        if row is None:
            return
        if row["source_excluded"]:
            await asyncio.to_thread(self._finish_model_memory_job, row, None, None)
            return
        owner_key, conversation_key, sequence = row["owner_key"], row["conversation_key"], row["sequence"]
        plaintext = self._decrypt(
            row["message_nonce"], row["message_ciphertext"],
            self._aad("message", owner_key, conversation_key, f"{sequence}:user"),
        )
        try:
            candidate = await extractor.extract(plaintext.decode("utf-8"))
        except Exception:
            await asyncio.to_thread(self._finish_model_memory_job, row, None, now_ms + 60_000)
            return
        await asyncio.to_thread(self._finish_model_memory_job, row, candidate, None)

    def _load_model_memory_job(self, now_ms: int) -> sqlite3.Row | None:
        with closing(self._connect()) as connection:
            return connection.execute(
                "SELECT candidate.*, EXISTS (SELECT 1 FROM lila_memory_source_exclusions AS x "
                "WHERE x.owner_key=candidate.owner_key AND x.conversation_key=candidate.conversation_key "
                "AND x.sequence=candidate.sequence) AS source_excluded FROM ("
                + _MEMORY_JOB_ROWS + "WHERE j.requires_model=1 AND j.retry_after_ms<=? AND m.role='user' "
                "ORDER BY j.retry_after_ms, j.owner_key, j.conversation_key, j.sequence LIMIT 1) AS candidate",
                (now_ms,),
            ).fetchone()

    def _finish_model_memory_job(
        self, row: sqlite3.Row, candidate: ExtractedMemory | None, retry_after_ms: int | None,
    ) -> None:
        keys = (row["owner_key"], row["conversation_key"], row["sequence"])
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                current = connection.execute(
                    "SELECT nonce, ciphertext FROM lila_memory_jobs "
                    "WHERE owner_key=? AND conversation_key=? AND sequence=? AND requires_model=1", keys,
                ).fetchone()
                if current is None or tuple(current) != (row["nonce"], row["ciphertext"]):
                    return
                if retry_after_ms is not None:
                    connection.execute(
                        "UPDATE lila_memory_jobs SET retry_after_ms=? "
                        "WHERE owner_key=? AND conversation_key=? AND sequence=?",
                        (retry_after_ms, *keys),
                    )
                    return
                if candidate is not None and connection.execute(
                    "SELECT 1 FROM lila_memory_source_exclusions "
                    "WHERE owner_key=? AND conversation_key=? AND sequence=?", keys,
                ).fetchone() is None:
                    self._capture_memory_job(connection, row["owner_key"], row, candidate)
                connection.execute(
                    "DELETE FROM lila_memory_jobs WHERE owner_key=? AND conversation_key=? AND sequence=?", keys,
                )

    def _captured_memory_id(
        self, owner_key: str, normalized: str, kind: MemoryKind = "preference"
    ) -> str:
        material = f"{kind}:{normalized}" if kind in ("fact", "hypothesis") else normalized
        return "recalled-" + hmac.digest(
            self._index_key, f"{owner_key}:capture:{material}".encode("utf-8"), "sha256"
        ).hex()

    def _resolve_matching_claim(
        self, connection: sqlite3.Connection, owner_key: str, memory_id: str,
        normalized: str, kind: MemoryKind,
    ) -> tuple[MemoryState | None, tuple[str, ...]]:
        if kind not in ("fact", "hypothesis"):
            return None, ()
        counterpart_kind = "hypothesis" if kind == "fact" else "fact"
        counterpart_id = self._captured_memory_id(owner_key, normalized, counterpart_kind)
        key = self._resource_key("memory", counterpart_id, 128)
        row = connection.execute(
            "SELECT nonce, ciphertext FROM lila_memories WHERE owner_key=? AND memory_key=?",
            (owner_key, key),
        ).fetchone()
        if row is None:
            return None, ()
        counterpart = self._decode_memory(owner_key, key, *row)
        if (
            counterpart.metadata is None or counterpart.metadata.kind != counterpart_kind
            or counterpart.state not in (None, "active")
            or normalize_memory_content(counterpart.content) != normalized
        ):
            return None, ()
        if kind == "hypothesis":
            return "superseded", (counterpart_id,)
        self._archive_memory_revision(connection, owner_key, key, counterpart)
        superseded = counterpart.model_copy(update={
            "state": "superseded", "related_memory_ids": (memory_id,),
        })
        self._update_memory_payload(connection, owner_key, key, superseded)
        return None, (counterpart_id,)

    def _mark_preference_conflicts(
        self, connection: sqlite3.Connection, owner_key: str, memory_id: str, normalized: str
    ) -> tuple[str, ...]:
        conflicts = []
        for opposite in opposite_preferences(normalized):
            opposite_id = self._captured_memory_id(owner_key, opposite)
            key = self._resource_key("memory", opposite_id, 128)
            row = connection.execute(
                "SELECT nonce, ciphertext FROM lila_memories WHERE owner_key=? AND memory_key=?",
                (owner_key, key),
            ).fetchone()
            if row is None:
                continue
            previous = self._decode_memory(owner_key, key, *row)
            if (
                previous.metadata is None or previous.metadata.kind != "preference"
                or previous.state in ("archived", "superseded")
                or normalize_memory_content(previous.content) != opposite
            ):
                continue
            self._archive_memory_revision(connection, owner_key, key, previous)
            links = (memory_id, *(previous.related_memory_ids or ())[:31])
            disputed = previous.model_copy(update={"state": "disputed", "related_memory_ids": links})
            self._update_memory_payload(connection, owner_key, key, disputed)
            conflicts.append(opposite_id)
        return tuple(conflicts)

    async def save_memory(self, *, principal_id: str, memory: MemorySnippet) -> None:
        validated = MemorySnippet.model_validate(memory)
        if validated.memory_id.startswith("agent-outcome-") or (
            validated.metadata is not None and validated.metadata.origin == "core_verified_task"
        ):
            raise ValueError("Verified task memories are written by the task store")
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        memory_key = self._resource_key("memory", validated.memory_id, 128)
        term_keys = self._term_keys(owner_key, validated.content)
        evidence_keys = tuple(
            (self._resource_key("conversation", source.conversation_id, 128), source.sequence)
            for source in (validated.metadata.evidence if validated.metadata else ())
        )
        await asyncio.to_thread(
            self._save_memory_sync, owner_key, memory_key, validated, term_keys, evidence_keys
        )

    def _save_memory_sync(
        self,
        owner_key: str,
        memory_key: str,
        memory: MemorySnippet,
        term_keys: tuple[str, ...],
        evidence_keys: tuple[tuple[str, int], ...],
    ) -> None:
        now = int(time.time() * 1000)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                links = memory.related_memory_ids or ()
                if len(set(links)) != len(links) or memory.memory_id in links:
                    raise ValueError("Related memory identifiers must be unique and distinct from this record")
                for related_id in links:
                    related_key = self._resource_key("memory", related_id, 128)
                    if connection.execute(
                        "SELECT 1 FROM lila_memories WHERE owner_key=? AND memory_key=?",
                        (owner_key, related_key),
                    ).fetchone() is None:
                        raise ValueError("A related memory must belong to this owner")
                for conversation_key, sequence in evidence_keys:
                    source = connection.execute(
                        "SELECT 1 FROM lila_messages WHERE owner_key=? AND conversation_key=? AND sequence=?",
                        (owner_key, conversation_key, sequence),
                    ).fetchone()
                    if source is None:
                        raise ValueError("Memory evidence must refer to a committed message of this owner")
                previous = connection.execute(
                    "SELECT nonce, ciphertext FROM lila_memories WHERE owner_key=? AND memory_key=?",
                    (owner_key, memory_key),
                ).fetchone()
                if previous is not None:
                    old_memory = self._decode_memory(owner_key, memory_key, *previous)
                    memory = memory.model_copy(update={
                        "related_memory_ids": (
                            old_memory.related_memory_ids if memory.related_memory_ids is None
                            else memory.related_memory_ids
                        ),
                        "state": old_memory.state if memory.state is None else memory.state,
                    })
                    if old_memory == memory:
                        connection.execute("COMMIT")
                        return
                    self._archive_memory_revision(connection, owner_key, memory_key, old_memory)
                self._put_indexed_memory(connection, owner_key, memory_key, memory, term_keys, now)
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    def _put_indexed_memory(
        self, connection: sqlite3.Connection, owner: str, key: str, memory: MemorySnippet,
        terms: tuple[str, ...], now: int,
    ) -> None:
        nonce, ciphertext = self._encrypt(
            memory.model_dump_json(exclude_none=True).encode("utf-8"), self._aad("memory", owner, key),
        )
        connection.execute(
            """INSERT INTO lila_memories(owner_key, memory_key, nonce, ciphertext, created_at_ms, updated_at_ms)
            VALUES(?, ?, ?, ?, ?, ?)
            ON CONFLICT(owner_key, memory_key) DO UPDATE SET
              nonce=excluded.nonce, ciphertext=excluded.ciphertext, updated_at_ms=excluded.updated_at_ms""",
            (owner, key, nonce, ciphertext, now, now),
        )
        connection.execute("DELETE FROM lila_memory_terms WHERE owner_key=? AND memory_key=?", (owner, key))
        connection.executemany(
            "INSERT INTO lila_memory_terms(owner_key, memory_key, term_key) VALUES(?, ?, ?)",
            ((owner, key, term) for term in (terms or ("",))),
        )

    def _update_memory_payload(
        self, connection: sqlite3.Connection, owner_key: str, memory_key: str, memory: MemorySnippet
    ) -> None:
        nonce, ciphertext = self._encrypt(
            memory.model_dump_json(exclude_none=True).encode("utf-8"),
            self._aad("memory", owner_key, memory_key),
        )
        connection.execute(
            "UPDATE lila_memories SET nonce=?, ciphertext=?, updated_at_ms=? WHERE owner_key=? AND memory_key=?",
            (nonce, ciphertext, int(time.time() * 1000), owner_key, memory_key),
        )

    async def set_memory_state(
        self, *, principal_id: str, memory_id: str, state: MemoryState
    ) -> MemorySnippet | None:
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        memory_key = self._resource_key("memory", memory_id, 128)
        return await asyncio.to_thread(self._set_memory_state_sync, owner_key, memory_key, state)

    def _set_memory_state_sync(
        self, owner_key: str, memory_key: str, state: MemoryState
    ) -> MemorySnippet | None:
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                row = connection.execute(
                    "SELECT nonce, ciphertext FROM lila_memories WHERE owner_key=? AND memory_key=?",
                    (owner_key, memory_key),
                ).fetchone()
                if row is None:
                    return None
                previous = self._decode_memory(owner_key, memory_key, *row)
                if previous.state == state:
                    return previous
                updated = MemorySnippet.model_validate({**previous.model_dump(), "state": state})
                self._archive_memory_revision(connection, owner_key, memory_key, previous)
                self._update_memory_payload(connection, owner_key, memory_key, updated)
                return updated

    def _archive_memory_revision(
        self, connection: sqlite3.Connection, owner_key: str, memory_key: str, memory: MemorySnippet
    ) -> None:
        revision = connection.execute(
            "SELECT COALESCE(MAX(revision), 0) + 1 FROM lila_memory_revisions "
            "WHERE owner_key=? AND memory_key=?",
            (owner_key, memory_key),
        ).fetchone()[0]
        nonce, ciphertext = self._encrypt(
            memory.model_dump_json(exclude_none=True).encode("utf-8"),
            self._aad("memory_revision", owner_key, memory_key, str(revision)),
        )
        connection.execute(
            "INSERT INTO lila_memory_revisions VALUES (?, ?, ?, ?, ?)",
            (owner_key, memory_key, revision, nonce, ciphertext),
        )

    def _decode_memory_revision(
        self, owner_key: str, memory_key: str, revision: int, nonce: bytes, ciphertext: bytes
    ) -> MemorySnippet:
        plaintext = self._decrypt(
            nonce, ciphertext, self._aad("memory_revision", owner_key, memory_key, str(revision))
        )
        return MemorySnippet.model_validate_json(plaintext)

    async def load_memory_revisions(
        self, *, principal_id: str, memory_id: str, limit: int = 20
    ) -> tuple[MemorySnippet, ...]:
        if not 1 <= limit <= 100:
            raise ValueError("revision limit must be between 1 and 100")
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        memory_key = self._resource_key("memory", memory_id, 128)
        return await asyncio.to_thread(self._load_memory_revisions_sync, owner_key, memory_key, limit)

    def _load_memory_revisions_sync(
        self, owner_key: str, memory_key: str, limit: int
    ) -> tuple[MemorySnippet, ...]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT revision, nonce, ciphertext FROM lila_memory_revisions "
                "WHERE owner_key=? AND memory_key=? ORDER BY revision DESC LIMIT ?",
                (owner_key, memory_key, limit),
            )
            return tuple(self._decode_memory_revision(owner_key, memory_key, *row) for row in rows)

    async def delete_memory(self, *, principal_id: str, memory_id: str) -> bool:
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        memory_key = self._resource_key("memory", memory_id, 128)
        return await asyncio.to_thread(self._delete_memory_sync, owner_key, memory_key)

    def _delete_memory_sync(self, owner_key: str, memory_key: str) -> bool:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                record = connection.execute(
                    "SELECT nonce, ciphertext FROM lila_memories WHERE owner_key=? AND memory_key=?",
                    (owner_key, memory_key),
                ).fetchone()
                if record is not None:
                    current = self._decode_memory(owner_key, memory_key, *record)
                    self._exclude_memory_sources(connection, owner_key, current)
                    revisions = connection.execute(
                        "SELECT revision, nonce, ciphertext FROM lila_memory_revisions "
                        "WHERE owner_key=? AND memory_key=?",
                        (owner_key, memory_key),
                    )
                    for row in revisions:
                        previous = self._decode_memory_revision(owner_key, memory_key, *row)
                        self._exclude_memory_sources(connection, owner_key, previous)
                cursor = connection.execute(
                    "DELETE FROM lila_memories WHERE owner_key=? AND memory_key=?",
                    (owner_key, memory_key),
                )
                if cursor.rowcount:
                    connection.execute(
                        "INSERT OR IGNORE INTO lila_memory_exclusions (owner_key, memory_key) VALUES (?, ?)",
                        (owner_key, memory_key),
                    )
                connection.execute("COMMIT")
                return cursor.rowcount > 0
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    def _exclude_memory_sources(
        self, connection: sqlite3.Connection, owner_key: str, memory: MemorySnippet
    ) -> None:
        for reference in memory.metadata.evidence if memory.metadata else ():
            conversation_key = self._resource_key("conversation", reference.conversation_id, 128)
            self._exclude_memory_source_turn(connection, owner_key, conversation_key, reference.sequence)

    @staticmethod
    def _exclude_memory_source_turn(
        connection: sqlite3.Connection, owner_key: str, conversation_key: str, sequence: int
    ) -> None:
        connection.execute(
            """INSERT OR IGNORE INTO lila_memory_source_exclusions (owner_key, conversation_key, sequence)
            SELECT candidate.owner_key, candidate.conversation_key, candidate.sequence
            FROM lila_messages AS source
            JOIN lila_messages AS candidate USING (owner_key, conversation_key)
            WHERE source.owner_key=? AND source.conversation_key=? AND source.sequence=?
            AND (candidate.sequence=source.sequence
                OR (source.role='user' AND candidate.role='assistant' AND candidate.sequence=source.sequence+1)
                OR (source.role='assistant' AND candidate.role='user' AND candidate.sequence=source.sequence-1))""",
            (owner_key, conversation_key, sequence),
        )

    async def search_relevant_memories(
        self, *, principal_id: str, query: str, limit: int,
        state: MemoryState = "active", valid_at_ms: int | None = None,
        kind: MemoryKind | None = None, layer: MemoryLayer | None = None,
    ) -> Sequence[MemorySnippet]:
        if not 0 <= limit <= 20:
            raise ValueError("memory limit must be between 0 and 20")
        if limit == 0:
            return ()
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        await self._process_owner_memory_queue(owner_key)
        epoch_ms = int(time.time() * 1000) if valid_at_ms is None else valid_at_ms
        return await asyncio.to_thread(
            self._search_memories_sync, owner_key, query, limit, state, epoch_ms, kind=kind, layer=layer,
        )

    async def _process_owner_memory_queue(self, owner_key: str) -> None:
        try:
            await asyncio.to_thread(self._process_memory_jobs, owner_key)
        except Exception:
            logger.warning("Lila memory integration deferred after processing failure")

    async def load_continuity_snapshot(self, *, principal_id: str) -> LilaContinuitySnapshot:
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        await self._process_owner_memory_queue(owner_key)
        return await asyncio.to_thread(self._load_continuity_snapshot_sync, owner_key)

    def _load_continuity_snapshot_sync(self, owner_key: str) -> LilaContinuitySnapshot:
        groups: dict[MemoryLayer, list[MemorySnippet]] = {
            "working": [], "autobiographical": [], "semantic": [], "procedural": [],
        }
        epoch_ms = time.time_ns() // 1_000_000
        with closing(self._connect()) as connection:
            connection.execute("BEGIN")
            profile_row = connection.execute(
                "SELECT nonce, ciphertext FROM lila_character_profiles WHERE owner_key=?", (owner_key,)
            ).fetchone()
            for memory_key, nonce, ciphertext in connection.execute(
                "SELECT memory_key, nonce, ciphertext FROM lila_memories WHERE owner_key=? "
                "ORDER BY updated_at_ms DESC, memory_key ASC LIMIT ?",
                (owner_key, self._MAX_MEMORY_CANDIDATES),
            ):
                memory = self._decode_memory(owner_key, memory_key, nonce, ciphertext)
                if memory.metadata is None or not memory.is_searchable_at("active", epoch_ms):
                    continue
                layer = memory.metadata.layer
                if layer is not None and layer in groups and len(groups[layer]) < 8:
                    groups[layer].append(memory)
                if all(len(group) == 8 for group in groups.values()):
                    break
        profile = (
            self._decode_character_profile(owner_key, *profile_row)
            if profile_row is not None else LilaCharacterProfile()
        )
        return LilaContinuitySnapshot(
            character_profile=profile,
            working_memory=tuple(groups["working"]),
            autobiographical_memory=tuple(groups["autobiographical"]),
            semantic_memory=tuple(groups["semantic"]),
            procedural_memory=tuple(groups["procedural"]),
        )

    async def load_semantic_candidates(self, *, principal_id: str) -> tuple[MemorySnippet, ...]:
        await self.initialize()
        return await asyncio.to_thread(
            self._search_memories_sync, self._owner_key(principal_id), "", 24, "active",
            time.time_ns() // 1_000_000,
        )

    async def load_cached_memory_vectors(
        self, *, principal_id: str, cache_namespace: str, memories: tuple[MemorySnippet, ...]
    ) -> dict[str, tuple[float, ...]]:
        if not memories:
            return {}
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        profile_key = self._resource_key("embedding-profile", cache_namespace, 4096)
        memory_ids = {self._resource_key("memory", record.memory_id, 128): record.memory_id for record in memories}
        return await asyncio.to_thread(self._load_cached_memory_vectors_sync, owner_key, profile_key, memory_ids)

    def _load_cached_memory_vectors_sync(
        self, owner_key: str, profile_key: str, memory_ids: dict[str, str]
    ) -> dict[str, tuple[float, ...]]:
        placeholders = ",".join("?" for _ in memory_ids)
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT memory_key, nonce, ciphertext FROM lila_memory_vectors "
                f"WHERE owner_key=? AND profile_key=? AND memory_key IN ({placeholders})",
                (owner_key, profile_key, *memory_ids),
            )
            return {
                memory_ids[key]: self._decode_memory_vector(owner_key, key, profile_key, nonce, ciphertext)
                for key, nonce, ciphertext in rows
            }

    async def save_cached_memory_vectors(
        self, *, principal_id: str, cache_namespace: str,
        populated: tuple[tuple[MemorySnippet, tuple[float, ...]], ...],
    ) -> None:
        if not populated:
            return
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        profile_key = self._resource_key("embedding-profile", cache_namespace, 4096)
        vectors = validate_embedding_vectors(tuple(vector for _, vector in populated), expected_count=len(populated))
        await asyncio.to_thread(
            self._save_cached_memory_vectors_sync, owner_key, profile_key,
            tuple((record, vector) for (record, _), vector in zip(populated, vectors, strict=True)),
        )

    def _save_cached_memory_vectors_sync(
        self, owner_key: str, profile_key: str,
        populated: tuple[tuple[MemorySnippet, tuple[float, ...]], ...],
    ) -> None:
        epoch_ms = time.time_ns() // 1_000_000
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                for record, vector in populated:
                    key = self._resource_key("memory", record.memory_id, 128)
                    row = connection.execute(
                        "SELECT nonce, ciphertext FROM lila_memories WHERE owner_key=? AND memory_key=?",
                        (owner_key, key),
                    ).fetchone()
                    if row is None:
                        continue
                    current = self._decode_memory(owner_key, key, *row)
                    if current != record or not current.is_searchable_at("active", epoch_ms):
                        continue
                    nonce, ciphertext = self._encrypt(
                        json.dumps(vector, separators=(",", ":"), allow_nan=False).encode("ascii"),
                        self._aad("memory_vector", owner_key, key, profile_key),
                    )
                    connection.execute(
                        "INSERT INTO lila_memory_vectors VALUES (?, ?, ?, ?, ?) "
                        "ON CONFLICT(owner_key, memory_key) DO UPDATE SET "
                        "profile_key=excluded.profile_key, nonce=excluded.nonce, ciphertext=excluded.ciphertext",
                        (owner_key, key, profile_key, nonce, ciphertext),
                    )

    def _decode_memory_vector(
        self, owner_key: str, memory_key: str, profile_key: str, nonce: bytes, ciphertext: bytes
    ) -> tuple[float, ...]:
        cleartext = self._decrypt(nonce, ciphertext, self._aad("memory_vector", owner_key, memory_key, profile_key))
        return validate_embedding_vectors((json.loads(cleartext),), expected_count=1)[0]

    async def load_vector_index_batch(self, cache_namespace: str) -> MemoryVectorIndexBatch:
        await self.initialize()
        profile_key = self._resource_key("embedding-profile", cache_namespace, 4096)
        return await asyncio.to_thread(self._load_vector_index_batch_sync, profile_key)

    def _load_vector_index_batch_sync(self, profile_key: str) -> MemoryVectorIndexBatch:
        with closing(self._connect()) as connection:
            connection.execute("BEGIN")
            checkpoint = connection.execute(
                "SELECT owner_key, memory_key FROM lila_memory_vector_checkpoint WHERE profile_key=?",
                (profile_key,),
            ).fetchone()
            previous = (checkpoint[0], checkpoint[1]) if checkpoint is not None else None
            start = connection.execute(
                "SELECT owner_key, memory_key FROM lila_memories WHERE (owner_key, memory_key)>(?, ?) "
                "ORDER BY owner_key, memory_key LIMIT 1", previous or ("", ""),
            ).fetchone()
            if start is None:
                return MemoryVectorIndexBatch(previous, None, ())
            owner_key = start[0]
            rows = connection.execute(
                "SELECT m.memory_key, m.nonce, m.ciphertext, v.memory_key AS indexed "
                "FROM lila_memories AS m LEFT JOIN lila_memory_vectors AS v "
                "ON v.owner_key=m.owner_key AND v.memory_key=m.memory_key AND v.profile_key=? "
                "WHERE m.owner_key=? AND m.memory_key>=? ORDER BY m.memory_key LIMIT 8",
                (profile_key, owner_key, start[1]),
            ).fetchall()
        epoch_ms = time.time_ns() // 1_000_000
        missing = tuple(
            memory for key, nonce, ciphertext, indexed in rows
            if indexed is None
            and (memory := self._decode_memory(owner_key, key, nonce, ciphertext)).is_searchable_at("active", epoch_ms)
            and memory.content.strip()
        )
        return MemoryVectorIndexBatch(previous, (owner_key, rows[-1][0]), missing)

    async def complete_vector_index_batch(
        self, cache_namespace: str, batch: MemoryVectorIndexBatch, vectors: tuple[tuple[float, ...], ...]
    ) -> None:
        profile_key = self._resource_key("embedding-profile", cache_namespace, 4096)
        if batch.memories:
            validated = validate_embedding_vectors(vectors, expected_count=len(batch.memories))
            await asyncio.to_thread(
                self._save_cached_memory_vectors_sync, batch.position[0], profile_key,
                tuple(zip(batch.memories, validated, strict=True)),
            )
        await asyncio.to_thread(self._advance_vector_index_checkpoint, profile_key, batch)

    def _advance_vector_index_checkpoint(self, profile_key: str, batch: MemoryVectorIndexBatch) -> None:
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                row = connection.execute(
                    "SELECT owner_key, memory_key FROM lila_memory_vector_checkpoint WHERE profile_key=?",
                    (profile_key,),
                ).fetchone()
                if (tuple(row) if row is not None else None) != batch.previous:
                    return
                if batch.position is None:
                    connection.execute("DELETE FROM lila_memory_vector_checkpoint WHERE profile_key=?", (profile_key,))
                else:
                    connection.execute(
                        "INSERT OR REPLACE INTO lila_memory_vector_checkpoint VALUES (1, ?, ?, ?)",
                        (profile_key, *batch.position),
                    )

    async def load_historical_memory_vectors(
        self, *, principal_id: str, cache_namespace: str, exclude: set[str]
    ) -> tuple[tuple[MemorySnippet, tuple[float, ...]], ...]:
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        profile_key = self._resource_key("embedding-profile", cache_namespace, 4096)
        keys = tuple(self._resource_key("memory", memory_id, 128) for memory_id in exclude)
        return await asyncio.to_thread(self._load_historical_memory_vectors_sync, owner_key, profile_key, keys)

    def _load_historical_memory_vectors_sync(
        self, owner_key: str, profile_key: str, excluded: tuple[str, ...],
    ) -> tuple[tuple[MemorySnippet, tuple[float, ...]], ...]:
        filter_clause = f"AND m.memory_key NOT IN ({','.join('?' for _ in excluded)})" if excluded else ""
        epoch_ms = time.time_ns() // 1_000_000
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT m.memory_key, m.nonce, m.ciphertext, v.nonce, v.ciphertext "
                "FROM lila_memory_vectors AS v JOIN lila_memories AS m USING (owner_key, memory_key) "
                f"WHERE v.owner_key=? AND v.profile_key=? {filter_clause} "
                "ORDER BY m.updated_at_ms DESC, m.memory_key ASC LIMIT 256",
                (owner_key, profile_key, *excluded),
            )
            return tuple(
                (memory, self._decode_memory_vector(owner_key, key, profile_key, vector_nonce, vector))
                for key, nonce, ciphertext, vector_nonce, vector in rows
                if (memory := self._decode_memory(owner_key, key, nonce, ciphertext)).is_searchable_at("active", epoch_ms)
            )

    def _search_memories_sync(
        self, owner_key: str, query: str, limit: int, state: MemoryState, epoch_ms: int, *,
        kind: MemoryKind | None = None, layer: MemoryLayer | None = None,
    ) -> tuple[MemorySnippet, ...]:
        query_term_keys = self._term_keys(
            owner_key, query, self._MAX_QUERY_TERMS
        )
        query_term_set = set(query_term_keys)
        normalized_query = normalize_memory_content(query)
        phrase = (
            re.compile(r"(?<!\w)" + re.escape(normalized_query) + r"(?!\w)")
            if len(query_term_set) > 1 and len(normalized_query) <= 4000 else None
        )
        connection = self._connect()
        try:
            if not query_term_keys:
                # Bound the scan and stop decrypting once enough usable recent
                # records have passed the authenticated state filter.
                rows = connection.execute(
                    "SELECT memory_key, nonce, ciphertext, updated_at_ms "
                    "FROM lila_memories WHERE owner_key=? "
                    "ORDER BY updated_at_ms DESC, memory_key ASC LIMIT ?",
                    (owner_key, self._MAX_MEMORY_CANDIDATES),
                ).fetchall()
            else:
                placeholders = ",".join("?" for _ in query_term_keys)
                rows = connection.execute(
                    f"""WITH matches AS (
                        SELECT owner_key, memory_key, COUNT(*) AS overlap_count
                        FROM lila_memory_terms
                        WHERE owner_key=? AND term_key IN ({placeholders})
                        GROUP BY owner_key, memory_key
                    ),
                    candidates AS (
                        SELECT
                            m.memory_key,
                            m.nonce,
                            m.ciphertext,
                            m.updated_at_ms,
                            matches.overlap_count,
                            (
                                SELECT COUNT(*)
                                FROM lila_memory_terms AS all_terms
                                WHERE all_terms.owner_key=m.owner_key
                                  AND all_terms.memory_key=m.memory_key
                                  AND all_terms.term_key <> ''
                            ) AS term_count
                        FROM matches
                        JOIN lila_memories AS m
                          ON m.owner_key=matches.owner_key
                         AND m.memory_key=matches.memory_key
                    )
                    SELECT memory_key, nonce, ciphertext, updated_at_ms,
                           overlap_count, term_count
                    FROM candidates
                    ORDER BY
                        (1.0 * overlap_count) /
                            (? + term_count - overlap_count) DESC,
                        updated_at_ms DESC,
                        memory_key ASC
                    LIMIT ?""",
                    (
                        owner_key,
                        *query_term_keys,
                        len(query_term_keys),
                        self._MAX_MEMORY_CANDIDATES,
                    ),
                ).fetchall()
        finally:
            connection.close()

        ranked: list[tuple[tuple[float, bool, float, float, int, str], MemorySnippet]] = []
        for row in rows:
            memory_key = str(row["memory_key"])
            memory = self._decode_memory(
                owner_key, memory_key, row["nonce"], row["ciphertext"]
            )
            if not memory.is_searchable_at(state, epoch_ms):
                continue
            metadata = memory.metadata
            if kind is not None and (metadata is None or metadata.kind != kind):
                continue
            if layer is not None and (metadata is None or metadata.layer != layer):
                continue
            if query_term_keys:
                # Recompute against authenticated plaintext so a stale or
                # modified auxiliary index cannot create false-positive matches.
                memory_term_set = set(
                    self._term_keys(owner_key, memory.content, self._MAX_MEMORY_TERMS)
                )
                overlap = len(query_term_set & memory_term_set)
                if overlap == 0:
                    continue
                score = overlap / len(query_term_set | memory_term_set)
                exact_phrase = phrase is not None and phrase.search(normalize_memory_content(memory.content)) is not None
                importance = memory.metadata.importance if memory.metadata is not None else 0.5
                confidence = memory.metadata.confidence if memory.metadata is not None else 0.5
            else:
                score = 0.0
                exact_phrase, importance, confidence = False, 0.0, 0.0
            sort_key = (
                -score, not exact_phrase, -importance, -confidence,
                -int(row["updated_at_ms"]), memory.memory_id,
            )
            ranked.append((sort_key, memory))
            if not query_term_keys and len(ranked) == limit:
                break

        ranked.sort(key=lambda item: item[0])
        selected = tuple(memory for _, memory in ranked[:limit])
        if not query_term_keys or state != "active" or len(selected) == limit or kind is not None or layer is not None:
            return selected
        return selected + self._expand_memory_links(owner_key, selected, epoch_ms, min(2, limit - len(selected)))

    def _expand_memory_links(
        self, owner_key: str, selected: tuple[MemorySnippet, ...], epoch_ms: int, limit: int
    ) -> tuple[MemorySnippet, ...]:
        existing_ids = {memory.memory_id for memory in selected}
        related_ids = list(dict.fromkeys(
            memory_id for memory in selected for memory_id in (memory.related_memory_ids or ())
            if memory_id not in existing_ids
        ))[:32]
        if not related_ids:
            return ()
        keys = [self._resource_key("memory", memory_id, 128) for memory_id in related_ids]
        placeholders = ",".join("?" for _ in keys)
        with closing(self._connect()) as connection:
            rows = {row["memory_key"]: row for row in connection.execute(
                "SELECT memory_key, nonce, ciphertext FROM lila_memories "
                f"WHERE owner_key=? AND memory_key IN ({placeholders})",
                (owner_key, *keys),
            )}
        linked = []
        for key in keys:
            if (row := rows.get(key)) is None:
                continue
            target = self._decode_memory(owner_key, key, row["nonce"], row["ciphertext"])
            if target.is_searchable_at("active", epoch_ms):
                linked.append(target)
                if len(linked) == limit:
                    break
        return tuple(linked)

    async def get_memory(self, *, principal_id: str, memory_id: str) -> MemorySnippet | None:
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        memory_key = self._resource_key("memory", memory_id, 128)
        return await asyncio.to_thread(self._get_memory_sync, owner_key, memory_key)

    def _get_memory_sync(self, owner_key: str, memory_key: str) -> MemorySnippet | None:
        row = self._get_memory_row(owner_key, memory_key)
        return self._decode_memory(owner_key, memory_key, row["nonce"], row["ciphertext"]) if row else None

    def _get_memory_row(self, owner_key: str, memory_key: str) -> sqlite3.Row | None:
        with closing(self._connect()) as connection:
            return connection.execute(
                "SELECT nonce, ciphertext, created_at_ms, updated_at_ms FROM lila_memories "
                "WHERE owner_key=? AND memory_key=?",
                (owner_key, memory_key),
            ).fetchone()

    async def get_stored_memory(self, *, principal_id: str, memory_id: str) -> StoredMemoryRecord | None:
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        memory_key = self._resource_key("memory", memory_id, 128)
        row = await asyncio.to_thread(self._get_memory_row, owner_key, memory_key)
        if row is None:
            return None
        memory = self._decode_memory(owner_key, memory_key, row["nonce"], row["ciphertext"])
        return StoredMemoryRecord(
            **memory.model_dump(), created_at_ms=row["created_at_ms"], updated_at_ms=row["updated_at_ms"],
        )

    async def load_memory_evidence(
        self, *, principal_id: str, memory_id: str
    ) -> tuple[ResolvedMemoryEvidence, ...] | None:
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        memory_key = self._resource_key("memory", memory_id, 128)
        return await asyncio.to_thread(self._load_memory_evidence_sync, owner_key, memory_key)

    def _load_memory_evidence_sync(
        self, owner_key: str, memory_key: str
    ) -> tuple[ResolvedMemoryEvidence, ...] | None:
        with closing(self._connect()) as connection:
            connection.execute("BEGIN")
            record = connection.execute(
                "SELECT nonce, ciphertext FROM lila_memories WHERE owner_key=? AND memory_key=?",
                (owner_key, memory_key),
            ).fetchone()
            if record is None:
                return None
            memory = self._decode_memory(owner_key, memory_key, *record)
            sources = []
            for reference in memory.metadata.evidence if memory.metadata else ():
                conversation_key = self._resource_key("conversation", reference.conversation_id, 128)
                row = connection.execute(
                    "SELECT m.sequence, m.role, m.nonce, m.ciphertext, m.created_at_ms, "
                    "t.provider_id, t.model_id FROM lila_messages AS m "
                    "LEFT JOIN lila_turn_metadata AS t ON "
                    "t.owner_key=m.owner_key AND t.conversation_key=m.conversation_key "
                    "AND t.assistant_sequence=m.sequence "
                    "WHERE m.owner_key=? AND m.conversation_key=? AND m.sequence=?",
                    (owner_key, conversation_key, reference.sequence),
                ).fetchone()
                if row is None:
                    raise LilaStoreIntegrityError("A memory source message is unavailable")
                sources.append(ResolvedMemoryEvidence(
                    conversation_id=reference.conversation_id,
                    message=self._decode_conversation_message(owner_key, conversation_key, row),
                ))
            return tuple(sources)

    _MAX_PROVIDERS_PER_OWNER = 20

    def _decode_provider(
        self,
        owner_key: str,
        provider_key: str,
        nonce: bytes,
        ciphertext: bytes,
    ) -> dict[str, object]:
        plaintext = bytearray(
            self._decrypt(
                nonce,
                ciphertext,
                self._aad("provider", owner_key, provider_key),
            )
        )
        try:
            payload = json.loads(plaintext.decode("utf-8"))
            if not isinstance(payload, dict):
                raise TypeError("provider payload must be an object")
            provider_id = payload.get("provider_id")
            if not isinstance(provider_id, str):
                raise TypeError("provider identifier is invalid")
            if self._resource_key("provider", provider_id, 64) != provider_key:
                raise TypeError("provider identifier does not match its authenticated index")
            required = {
                "provider_type", "base_url", "model_id", "api_key",
                "timeout_seconds", "capabilities", "enabled",
            }
            if not required.issubset(payload):
                raise TypeError("provider configuration is incomplete")
            if (
                not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", provider_id)
                or payload.get("provider_type") not in {"cloud", "local"}
                or not isinstance(payload.get("base_url"), str)
                or not 1 <= len(payload["base_url"]) <= 2048
                or not isinstance(payload.get("model_id"), str)
                or not 1 <= len(payload["model_id"]) <= 256
                or (
                    payload.get("api_key") is not None
                    and not isinstance(payload.get("api_key"), str)
                )
                or not isinstance(payload.get("timeout_seconds"), (int, float))
                or not 1 <= float(payload["timeout_seconds"]) <= 120
                or payload.get("capabilities") != ["chat"]
                or not isinstance(payload.get("enabled"), bool)
            ):
                raise TypeError("provider configuration fields are invalid")
            return payload
        except LilaStoreIntegrityError:
            raise
        except Exception:
            raise LilaStoreIntegrityError(
                "Stored Lila provider configuration failed validation"
            ) from None
        finally:
            plaintext[:] = bytes(len(plaintext))

    async def save_provider(
        self,
        *,
        principal_id: str,
        provider: dict[str, object],
        create_only: bool = False,
    ) -> bool:
        """Encrypt and save one provider. Return True when a new record was created."""
        if not isinstance(provider, dict):
            raise ValueError("provider configuration must be an object")
        await self.initialize()
        provider_id = provider.get("provider_id")
        provider_key = self._resource_key("provider", provider_id, 64)
        owner_key = self._owner_key(principal_id)
        payload = bytearray(
            json.dumps(provider, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        )
        try:
            nonce, ciphertext = self._encrypt(
                bytes(payload), self._aad("provider", owner_key, provider_key)
            )
        finally:
            payload[:] = bytes(len(payload))
        return await asyncio.to_thread(
            self._save_provider_sync,
            owner_key,
            provider_key,
            nonce,
            ciphertext,
            create_only,
        )

    def _save_provider_sync(
        self,
        owner_key: str,
        provider_key: str,
        nonce: bytes,
        ciphertext: bytes,
        create_only: bool,
    ) -> bool:
        now = int(time.time() * 1000)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute(
                    "SELECT 1 FROM lila_providers WHERE owner_key=? AND provider_key=?",
                    (owner_key, provider_key),
                ).fetchone()
                created = existing is None
                if create_only and not created:
                    raise ProviderAlreadyExists("Provider already exists")
                if created:
                    count = int(
                        connection.execute(
                            "SELECT COUNT(*) FROM lila_providers WHERE owner_key=?",
                            (owner_key,),
                        ).fetchone()[0]
                    )
                    if count >= self._MAX_PROVIDERS_PER_OWNER:
                        raise ProviderLimitExceeded("Provider catalog limit reached")
                    connection.execute(
                        "INSERT INTO lila_providers(owner_key, provider_key, nonce, ciphertext, created_at_ms, updated_at_ms) "
                        "VALUES(?, ?, ?, ?, ?, ?)",
                        (owner_key, provider_key, nonce, ciphertext, now, now),
                    )
                else:
                    connection.execute(
                        "UPDATE lila_providers SET nonce=?, ciphertext=?, updated_at_ms=? "
                        "WHERE owner_key=? AND provider_key=?",
                        (nonce, ciphertext, now, owner_key, provider_key),
                    )
                connection.execute("COMMIT")
                return created
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    async def get_provider(
        self, *, principal_id: str, provider_id: str
    ) -> dict[str, object] | None:
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        provider_key = self._resource_key("provider", provider_id, 64)
        return await asyncio.to_thread(
            self._get_provider_sync, owner_key, provider_key
        )

    def _get_provider_sync(
        self, owner_key: str, provider_key: str
    ) -> dict[str, object] | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT nonce, ciphertext FROM lila_providers WHERE owner_key=? AND provider_key=?",
                (owner_key, provider_key),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return None
        return self._decode_provider(
            owner_key, provider_key, row["nonce"], row["ciphertext"]
        )

    def _decode_character_profile(
        self, owner_key: str, nonce: bytes, ciphertext: bytes
    ) -> LilaCharacterProfile:
        plaintext = self._decrypt(nonce, ciphertext, self._aad("character_profile", owner_key, "default"))
        try:
            return LilaCharacterProfile.model_validate_json(plaintext)
        except ValueError:
            raise LilaStoreIntegrityError("Stored character profile is invalid") from None

    def _decode_identity(
        self, owner_key: str, revision: int, nonce: bytes, ciphertext: bytes,
    ) -> IdentityRevision:
        plaintext = self._decrypt(nonce, ciphertext, self._aad("identity", owner_key, str(revision)))
        try:
            record = IdentityRevision.model_validate_json(plaintext)
            if record.revision != revision or (revision == 1) != (record.source == "core_initialization"):
                raise ValueError("Invalid identity revision")
            return record
        except ValueError:
            raise LilaStoreIntegrityError("Stored identity revision is invalid") from None

    def _read_identity(
        self, connection: sqlite3.Connection, owner_key: str, revision: int | None = None,
    ) -> IdentityRevision | None:
        if revision is None:
            row = connection.execute(
                "SELECT revision, nonce, ciphertext FROM lila_identity_revisions WHERE owner_key=? "
                "ORDER BY revision DESC LIMIT 1", (owner_key,),
            ).fetchone()
        else:
            row = connection.execute(
                "SELECT revision, nonce, ciphertext FROM lila_identity_revisions WHERE owner_key=? AND revision=?",
                (owner_key, revision),
            ).fetchone()
        return self._decode_identity(owner_key, *row) if row is not None else None

    def _write_identity(
        self, connection: sqlite3.Connection, owner_key: str, record: IdentityRevision,
    ) -> None:
        nonce, ciphertext = self._encrypt(
            record.model_dump_json().encode("utf-8"), self._aad("identity", owner_key, str(record.revision)),
        )
        connection.execute(
            "INSERT INTO lila_identity_revisions (owner_key, revision, nonce, ciphertext) VALUES (?, ?, ?, ?)",
            (owner_key, record.revision, nonce, ciphertext),
        )

    def _decode_agent_task(
        self, owner: str, key: str, revision: int, request_key: str | None,
        nonce: bytes, ciphertext: bytes,
    ) -> TaskSnapshot:
        plaintext = self._decrypt(
            nonce, ciphertext, self._aad("agent_task", owner, key, f"{revision}:{request_key or ''}"),
        )
        try:
            record = TaskSnapshot.model_validate_json(plaintext)
            if record.revision != revision or self._resource_key("agent_task", str(record.task_id), 36) != key:
                raise ValueError
            return record
        except ValueError:
            raise LilaStoreIntegrityError("Lila task record failed validation") from None

    def _agent_task_rows(
        self, connection: sqlite3.Connection, owner: str, selector: str, params: tuple,
    ) -> tuple[TaskSnapshot, ...]:
        rows = connection.execute(
            "SELECT task_key, revision, request_key, nonce, ciphertext FROM lila_agent_task_revisions "
            "WHERE owner_key=? " + selector, (owner, *params),
        )
        return tuple(self._decode_agent_task(owner, *row) for row in rows)

    def _append_agent_task(
        self, connection: sqlite3.Connection, owner: str, record: TaskSnapshot,
        request_key: str | None = None,
    ) -> None:
        key = self._resource_key("agent_task", str(record.task_id), 36)
        nonce, ciphertext = self._encrypt(
            record.model_dump_json().encode("utf-8"),
            self._aad("agent_task", owner, key, f"{record.revision}:{request_key or ''}"),
        )
        connection.execute(
            "INSERT INTO lila_agent_task_revisions VALUES (?, ?, ?, ?, ?, ?)",
            (owner, key, record.revision, request_key, nonce, ciphertext),
        )

    def _create_agent_task_sync(
        self, owner: str, request_key: str, goal: AgentGoal,
    ) -> TaskSnapshot:
        baseline = self._get_identity_sync(owner, None)
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                existing = self._agent_task_rows(connection, owner, "AND request_key=?", (request_key,))
                if existing:
                    if existing[0].goal != goal:
                        raise TaskConflict("Idempotency key already belongs to a different goal")
                    return existing[0]
                identity = self._read_identity(connection, owner) or baseline
                record = TaskSnapshot(
                    task_id=uuid4(), identity_id=identity.identity_id, identity_revision=identity.revision,
                    goal=goal, state=TaskState.CREATED, revision=1, recorded_at_ms=time.time_ns() // 1_000_000,
                )
                self._append_agent_task(connection, owner, record, request_key)
                self._record_agent_continuity(connection, owner, record)
                return record

    async def create_agent_task(self, principal_id: str, idempotency_key: str, goal: AgentGoal) -> TaskSnapshot:
        owner = self._owner_key(principal_id)
        request_key = self._resource_key("agent_task_request", idempotency_key, 128)
        await self.initialize()
        return await asyncio.to_thread(self._create_agent_task_sync, owner, request_key, goal)

    def _read_agent_task(
        self, connection: sqlite3.Connection, owner: str, key: str,
    ) -> TaskSnapshot | None:
        rows = self._agent_task_rows(
            connection, owner, "AND task_key=? ORDER BY revision DESC LIMIT 1", (key,),
        )
        return rows[0] if rows else None

    async def get_agent_task(self, principal_id: str, task_id: UUID) -> TaskSnapshot | None:
        owner = self._owner_key(principal_id)
        key = self._resource_key("agent_task", str(task_id), 36)
        await self.initialize()

        def read() -> TaskSnapshot | None:
            with closing(self._connect()) as connection:
                return self._read_agent_task(connection, owner, key)

        return await asyncio.to_thread(read)

    async def list_agent_tasks(
        self, principal_id: str, *, limit: int = 50, cursor: UUID | None = None,
    ) -> tuple[TaskSnapshot, ...]:
        owner = self._owner_key(principal_id)
        start = self._resource_key("agent_task", str(cursor), 36) if cursor is not None else ""
        if not 1 <= limit <= 100:
            raise ValueError("Invalid task page size")
        await self.initialize()

        def read() -> tuple[TaskSnapshot, ...]:
            with closing(self._connect()) as connection:
                return self._agent_task_rows(
                    connection, owner, "AND task_key>? GROUP BY task_key HAVING revision=MAX(revision) "
                    "ORDER BY task_key LIMIT ?", (start, limit),
                )

        return await asyncio.to_thread(read)

    async def list_agent_task_events(
        self, principal_id: str, task_id: UUID, *, after: int = 0, limit: int = 50,
    ) -> tuple[TaskSnapshot, ...]:
        owner = self._owner_key(principal_id)
        key = self._resource_key("agent_task", str(task_id), 36)
        if after < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid task event page")
        await self.initialize()

        def read() -> tuple[TaskSnapshot, ...]:
            with closing(self._connect()) as connection:
                return self._agent_task_rows(
                    connection, owner, "AND task_key=? AND revision>? ORDER BY revision LIMIT ?",
                    (key, after, limit),
                )

        return await asyncio.to_thread(read)

    def _mutate_agent_task_sync(
        self, owner: str, key: str, expected_revision: int,
        change: Callable[[TaskSnapshot], dict[str, object]],
    ) -> TaskSnapshot:
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                record = self._read_agent_task(connection, owner, key)
                if record is None:
                    raise LookupError("Task not found")
                if expected_revision != record.revision:
                    raise TaskConflict("Task revision has changed")
                updated = TaskSnapshot.model_validate({
                    **{name: getattr(record, name) for name in TaskSnapshot.model_fields},
                    **change(record), "revision": record.revision + 1,
                    "recorded_at_ms": time.time_ns() // 1_000_000,
                })
                check_successor(record, updated)
                self._append_agent_task(connection, owner, updated)
                if updated.state != record.state:
                    self._record_agent_continuity(connection, owner, updated)
                return updated

    def _record_agent_continuity(
        self, connection: sqlite3.Connection, owner: str, task: TaskSnapshot,
    ) -> None:
        goal_id = f"agent-task-{task.task_id}"
        previous = self._read_continuity_record(connection, owner, goal_id)
        statuses = {
            TaskState.COMPLETED: "completed",
            TaskState.CANCELLED: "cancelled",
            TaskState.PAUSED: "paused",
            TaskState.FAILED: "blocked",
            TaskState.OUTCOME_UNKNOWN: "blocked",
        }
        goal = Goal(
            title=f"Owner task {task.task_id}", scope="Core agent task",
            status=statuses.get(task.state, "active"), priority=task.goal.priority,
            progress=f"Task state: {task.state.value}. Verified steps: {len(task.checkpoints)}.",
        )
        self._write_continuity_revision(connection, owner, ContinuityRevision(
            record_id=goal_id, revision=1 if previous is None else previous.revision + 1,
            value=goal, recorded_at_ms=task.recorded_at_ms, source="core_task",
        ))
        if task.state not in {TaskState.COMPLETED, TaskState.FAILED, TaskState.OUTCOME_UNKNOWN}:
            return
        decision_id = f"agent-decision-{task.task_id}"
        previous_decision = self._read_continuity_record(connection, owner, decision_id)
        self._write_continuity_revision(connection, owner, ContinuityRevision(
            record_id=decision_id, revision=1 if previous_decision is None else previous_decision.revision + 1,
            value=Decision(
                goal_id=goal_id, context=f"Agent task {task.task_id} revision {task.revision}",
                evaluation="Core recorded deterministic tool evidence in the task store.",
                intention="Evaluate the owner's evidence requirements.",
                choice=task.state.value,
                result=f"Verified steps: {len(task.checkpoints)}. Error code: {task.error_code or 'none'}.",
            ),
            recorded_at_ms=task.recorded_at_ms, source="core_task",
        ))
        if task.state is TaskState.COMPLETED and task.goal.remember_verified_outcome:
            assert task.plan is not None
            tools = ", ".join(sorted({step.tool_id for step in task.plan.steps}))
            outcome = MemorySnippet(
                memory_id=f"agent-outcome-{task.task_id}",
                content=f"Core verified {len(task.checkpoints)} steps of an owner task. Tools used: {tools}.",
                metadata=MemoryMetadata(
                    kind="observation", subject="verified agent task outcome", confidence=1.0,
                    observed_at_ms=task.recorded_at_ms, layer="episodic", origin="core_verified_task",
                    task_evidence=TaskMemoryEvidence(task_id=str(task.task_id), task_revision=task.revision),
                ),
            )
            key = self._resource_key("memory", outcome.memory_id, 128)
            self._put_indexed_memory(
                connection, owner, key, outcome, self._term_keys(owner, outcome.content), task.recorded_at_ms,
            )

    async def advance_agent_task(
        self, principal_id: str, task_id: UUID, expected_revision: int, state: TaskState,
    ) -> TaskSnapshot:
        return await self.mutate_agent_task(
            principal_id, task_id, expected_revision, lambda _: {"state": state},
        )

    async def mutate_agent_task(
        self, principal_id: str, task_id: UUID, expected_revision: int,
        change: Callable[[TaskSnapshot], dict[str, object]],
    ) -> TaskSnapshot:
        owner = self._owner_key(principal_id)
        key = self._resource_key("agent_task", str(task_id), 36)
        await self.initialize()
        return await asyncio.to_thread(self._mutate_agent_task_sync, owner, key, expected_revision, change)

    def agent_claim_is_current(self, principal_id: str, task_id: UUID, revision: int, lease_id: UUID) -> bool:
        """Check a live journal claim from the thread carrying out an authorized tool."""
        owner = self._owner_key(principal_id)
        key = self._resource_key("agent_task", str(task_id), 36)
        with closing(self._connect()) as connection:
            current = self._read_agent_task(connection, owner, key)
        return self._matches_agent_claim(current, revision, lease_id)

    @staticmethod
    def _matches_agent_claim(current: TaskSnapshot | None, revision: int, lease_id: UUID) -> bool:
        return (
            current is not None and current.revision == revision and current.lease_id == lease_id
            and current.state is TaskState.RUNNING
        )

    @contextmanager
    def guard_agent_effect(self, principal_id: str, task_id: UUID, revision: int, lease_id: UUID):
        """Order a short local effect against concurrent cancellation or revocation."""
        owner = self._owner_key(principal_id)
        key = self._resource_key("agent_task", str(task_id), 36)
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                current = self._read_agent_task(connection, owner, key)
                yield self._matches_agent_claim(current, revision, lease_id)

    async def cancel_agent_task(self, principal_id: str, task_id: UUID, expected_revision: int) -> TaskSnapshot:
        return await self.mutate_agent_task(
            principal_id, task_id, expected_revision,
            lambda record: record.interrupt_changes(TaskState.CANCELLED, grant=None),
        )

    async def get_identity(self, principal_id: str, *, revision: int | None = None) -> IdentityRevision:
        await self.initialize()
        return await asyncio.to_thread(self._get_identity_sync, self._owner_key(principal_id), revision)

    def _get_identity_sync(self, owner_key: str, revision: int | None) -> IdentityRevision:
        with closing(self._connect()) as connection:
            record = self._read_identity(connection, owner_key, revision)
            if record is not None:
                return record
            if revision is not None:
                raise IdentityRevisionNotFound("Identity revision not found")
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                record = self._read_identity(connection, owner_key)
                if record is None:
                    record = IdentityRevision(
                        identity_id=uuid4(), revision=1, recorded_at_ms=time.time_ns() // 1_000_000,
                        source="core_initialization", attributes=IdentityAttributes(),
                    )
                    self._write_identity(connection, owner_key, record)
                return record

    async def update_identity(
        self, *, principal_id: str, expected_revision: int, attributes: IdentityAttributes,
    ) -> IdentityRevision:
        await self.initialize()
        return await asyncio.to_thread(
            self._update_identity_sync, self._owner_key(principal_id), expected_revision, attributes,
        )

    def _update_identity_sync(
        self, owner_key: str, expected_revision: int, attributes: IdentityAttributes | None,
        restore_revision: int | None = None,
    ) -> IdentityRevision:
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                current = self._read_identity(connection, owner_key)
                if current is None or current.revision != expected_revision:
                    raise IdentityVersionConflict("Identity revision has changed")
                if restore_revision is not None:
                    prior = self._read_identity(connection, owner_key, restore_revision)
                    if prior is None:
                        raise IdentityRevisionNotFound("Identity revision not found")
                    if prior.identity_id != current.identity_id:
                        raise LilaStoreIntegrityError("Identity rollback crosses identity records")
                    attributes = prior.attributes
                if current.attributes == attributes:
                    return current
                record = IdentityRevision(
                    identity_id=current.identity_id, revision=current.revision + 1,
                    recorded_at_ms=time.time_ns() // 1_000_000, source="owner", attributes=attributes,
                    restored_from_revision=restore_revision,
                )
                self._write_identity(connection, owner_key, record)
                return record

    async def rollback_identity(
        self, *, principal_id: str, expected_revision: int, restore_revision: int,
    ) -> IdentityRevision:
        await self.initialize()
        return await asyncio.to_thread(
            self._update_identity_sync, self._owner_key(principal_id), expected_revision, None, restore_revision,
        )

    def _decode_continuity_revision(
        self, owner: str, key: str, revision: int, nonce: bytes, ciphertext: bytes,
    ) -> ContinuityRevision:
        plaintext = self._decrypt(nonce, ciphertext, self._aad("continuity", owner, key, str(revision)))
        try:
            record = ContinuityRevision.model_validate_json(plaintext)
            if record.revision != revision or self._resource_key("continuity", record.record_id, 80) != key:
                raise ValueError("Continuity record key mismatch")
            if isinstance(record.value, Checkpoint) != (record.record_id == "current"):
                raise ValueError("Invalid checkpoint identifier")
            return record
        except ValueError:
            raise LilaStoreIntegrityError("Stored continuity revision is invalid") from None

    def _read_continuity_record(
        self, connection: sqlite3.Connection, owner: str, record_id: str, revision: int | None = None,
    ) -> ContinuityRevision | None:
        key = self._resource_key("continuity", record_id, 80)
        row = connection.execute(
            "SELECT revision, nonce, ciphertext FROM lila_continuity_revisions "
            "WHERE owner_key=? AND record_key=? AND revision<=? ORDER BY revision DESC LIMIT 1",
            (owner, key, revision if revision is not None else 2**63 - 1),
        ).fetchone()
        if revision is not None and row is not None and row["revision"] != revision:
            return None
        return self._decode_continuity_revision(owner, key, *row) if row is not None else None

    def _continuity_context_key(self, owner: str, kind: str) -> str:
        return self._resource_key("continuity_context", f"{owner}:{kind}", 100)

    def _continuity_record_context_key(self, owner: str, record: ContinuityRevision) -> str | None:
        if isinstance(record.value, IdentityProposal) or (
            isinstance(record.value, Goal) and record.value.status != "active"
        ):
            return None
        return self._continuity_context_key(owner, record.value.kind)

    def _read_inference_records(
        self, connection: sqlite3.Connection, owner: str,
    ) -> tuple[ContinuityRevision, ...]:
        records = []
        for kind, limit in (("checkpoint", 1), ("goal", 16), ("decision", 16), ("self_model_fact", 16)):
            rows = connection.execute(
                """SELECT r.record_key, r.revision, r.nonce, r.ciphertext
                   FROM lila_continuity_revisions AS r
                   WHERE r.owner_key=? AND r.context_key=? AND NOT EXISTS (
                       SELECT 1 FROM lila_continuity_revisions AS newer
                       WHERE newer.owner_key=r.owner_key AND newer.record_key=r.record_key
                       AND newer.revision>r.revision
                   )
                   ORDER BY r.recorded_at_ms DESC, r.record_key LIMIT ?""",
                (owner, self._continuity_context_key(owner, kind), limit),
            )
            for row in rows:
                record = self._decode_continuity_revision(owner, *row)
                fact = record.value
                if isinstance(fact, SelfModelFact) and fact.status == "evidence_backed":
                    if not self._has_procedural_support(connection, owner, fact):
                        record = record.model_copy(update={"value": fact.model_copy(update={"status": "unknown"})})
                records.append(record)
        return tuple(records)

    async def load_self_model(self, principal_id: str, runtime: RuntimeSelfModel | None = None) -> SelfModelSnapshot:
        await self.initialize()
        return await asyncio.to_thread(
            self._load_self_model_sync, self._owner_key(principal_id), runtime or RuntimeSelfModel(),
        )

    def _load_self_model_sync(self, owner: str, runtime: RuntimeSelfModel) -> SelfModelSnapshot:
        self._get_identity_sync(owner, None)
        with closing(self._connect()) as connection:
            connection.execute("BEGIN")
            identity = self._read_identity(connection, owner)
            if identity is None:
                raise LilaStoreIntegrityError("Initialized identity is missing")
            self._verify_checkpoint(connection, owner)
            row = connection.execute(
                "SELECT nonce, ciphertext FROM lila_character_profiles WHERE owner_key=?", (owner,),
            ).fetchone()
            return SelfModelSnapshot(
                identity=identity,
                character_profile=self._decode_character_profile(owner, *row) if row else LilaCharacterProfile(),
                records=self._read_inference_records(connection, owner),
                runtime=runtime,
            )

    async def get_continuity_record(
        self, principal_id: str, record_id: str, *, revision: int | None = None,
    ) -> ContinuityRevision | None:
        await self.initialize()
        return await asyncio.to_thread(
            self._get_continuity_record_sync, self._owner_key(principal_id), record_id, revision,
        )

    def _get_continuity_record_sync(
        self, owner: str, record_id: str, revision: int | None,
    ) -> ContinuityRevision | None:
        with closing(self._connect()) as connection:
            return self._read_continuity_record(connection, owner, record_id, revision)

    async def load_continuity_records(
        self, principal_id: str, *, limit: int = 100, after: str | None = None,
    ) -> tuple[ContinuityRevision, ...]:
        if not 1 <= limit <= 100:
            raise ValueError("Continuity limit must be between 1 and 100")
        await self.initialize()
        after_key = self._resource_key("continuity", after, 80) if after is not None else ""
        return await asyncio.to_thread(
            self._load_continuity_records_sync, self._owner_key(principal_id), limit, after_key,
        )

    def _load_continuity_records_sync(
        self, owner: str, limit: int, after_key: str,
    ) -> tuple[ContinuityRevision, ...]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """SELECT r.record_key, r.revision, r.nonce, r.ciphertext
                   FROM lila_continuity_revisions AS r
                   JOIN (
                       SELECT record_key, MAX(revision) AS revision FROM lila_continuity_revisions
                       WHERE owner_key=? AND record_key>? GROUP BY record_key ORDER BY record_key LIMIT ?
                   ) AS latest USING (record_key, revision)
                   WHERE r.owner_key=? ORDER BY r.record_key""",
                (owner, after_key, limit, owner),
            )
            return tuple(self._decode_continuity_revision(owner, *row) for row in rows)

    async def update_continuity(
        self, principal_id: str, changes: Sequence[ContinuityChange],
    ) -> tuple[ContinuityRevision, ...]:
        changes = tuple(changes)
        if not 1 <= len(changes) <= 16 or len({change.record_id for change in changes}) != len(changes):
            raise ValueError("Continuity transitions require 1 to 16 distinct record identifiers")
        if any(isinstance(change.value, IdentityProposal) for change in changes):
            raise ContinuityConflict("Identity proposals use the protected review workflow")
        if any(change.record_id.startswith(("agent-task-", "agent-decision-")) for change in changes):
            raise ContinuityConflict("Agent continuity is derived from the protected task store")
        await self.initialize()
        return await asyncio.to_thread(self._update_continuity_sync, self._owner_key(principal_id), changes)

    def _update_continuity_sync(
        self, owner: str, changes: tuple[ContinuityChange, ...],
    ) -> tuple[ContinuityRevision, ...]:
        records = []
        recorded_at_ms = time.time_ns() // 1_000_000
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                previous = {
                    change.record_id: self._read_continuity_record(connection, owner, change.record_id)
                    for change in changes
                }
                # Retry a fully applied transition after a lost response. A mixed
                # stale/current batch must still satisfy every original precondition.
                replay = []
                for change in changes:
                    current = previous[change.record_id]
                    if (
                        current is None or current.value != change.value
                        or current.revision not in (change.expected_revision, change.expected_revision + 1)
                    ):
                        break
                    replay.append(current)
                if len(replay) == len(changes):
                    return tuple(replay)
                for change in changes:
                    current = previous[change.record_id]
                    if (current.revision if current is not None else 0) != change.expected_revision:
                        raise ContinuityConflict(f"Stale continuity record: {change.record_id}")
                    if current is not None and current.value.kind != change.value.kind:
                        raise ContinuityConflict("Continuity record kind cannot change")
                    if isinstance(change.value, Goal) and isinstance(current.value if current else None, Goal):
                        if current.value.origin != change.value.origin:
                            raise ContinuityConflict("Goal origin cannot change")
                    if isinstance(change.value, Checkpoint) != (change.record_id == "current"):
                        raise ContinuityConflict("The current checkpoint requires the reserved 'current' identifier")
                    if current is not None and current.value == change.value:
                        records.append(current)
                        continue
                    record = ContinuityRevision(
                        record_id=change.record_id, revision=change.expected_revision + 1,
                        value=change.value, recorded_at_ms=recorded_at_ms,
                    )
                    self._write_continuity_revision(connection, owner, record)
                    records.append(record)
                self._validate_continuity_links(connection, owner, records)
        return tuple(records)

    def _write_continuity_revision(
        self, connection: sqlite3.Connection, owner: str, record: ContinuityRevision,
    ) -> None:
        key = self._resource_key("continuity", record.record_id, 80)
        nonce, ciphertext = self._encrypt(
            record.model_dump_json().encode("utf-8"), self._aad("continuity", owner, key, str(record.revision)),
        )
        connection.execute(
            "INSERT INTO lila_continuity_revisions "
            "(owner_key, record_key, revision, context_key, recorded_at_ms, nonce, ciphertext) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (owner, key, record.revision, self._continuity_record_context_key(owner, record),
             record.recorded_at_ms, nonce, ciphertext),
        )

    async def propose_identity(self, principal_id: str, proposal: IdentityProposalRequest) -> ContinuityRevision:
        await self.get_identity(principal_id)
        return await asyncio.to_thread(self._propose_identity_sync, self._owner_key(principal_id), proposal)

    def _propose_identity_sync(self, owner: str, proposal: IdentityProposalRequest) -> ContinuityRevision:
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                identity = self._read_identity(connection, owner)
                if identity is None or identity.revision != proposal.expected_identity_revision:
                    raise IdentityVersionConflict("Identity revision has changed")
                if identity.attributes == proposal.attributes:
                    raise ContinuityConflict("Proposal does not change the identity")
                self._validate_continuity_evidence(connection, owner, proposal.evidence)
                record = ContinuityRevision(
                    record_id=f"proposal-{uuid4().hex}", revision=1,
                    recorded_at_ms=time.time_ns() // 1_000_000,
                    value=IdentityProposal(**proposal.model_dump()),
                )
                self._write_continuity_revision(connection, owner, record)
                return record

    async def review_identity_proposal(
        self, principal_id: str, record_id: str, *, accept: bool,
    ) -> ContinuityRevision:
        await self.initialize()
        return await asyncio.to_thread(
            self._review_identity_proposal_sync, self._owner_key(principal_id), record_id, accept,
        )

    def _review_identity_proposal_sync(
        self, owner: str, record_id: str, accept: bool,
    ) -> ContinuityRevision:
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                record = self._read_continuity_record(connection, owner, record_id)
                if record is None or not isinstance(record.value, IdentityProposal):
                    raise LookupError("Identity proposal not found")
                proposal = record.value
                reviewed_status = "accepted" if accept else "rejected"
                if proposal.status == reviewed_status:
                    return record
                if proposal.status != "pending":
                    raise ContinuityConflict("Identity proposal has already been reviewed")
                now = time.time_ns() // 1_000_000
                if accept:
                    if proposal.lifetime != "persistent":
                        raise ContinuityConflict("Temporary proposals cannot update stable identity")
                    identity = self._read_identity(connection, owner)
                    if identity is None or identity.revision != proposal.expected_identity_revision:
                        raise IdentityVersionConflict("Identity revision has changed")
                    self._validate_continuity_evidence(connection, owner, proposal.evidence)
                    self._write_identity(connection, owner, IdentityRevision(
                        identity_id=identity.identity_id, revision=identity.revision + 1,
                        recorded_at_ms=now, source="owner", applied_proposal_id=record.record_id,
                        attributes=proposal.attributes,
                    ))
                revision = ContinuityRevision(
                    record_id=record_id, revision=record.revision + 1, recorded_at_ms=now,
                    value=proposal.model_copy(update={"status": reviewed_status}),
                )
                self._write_continuity_revision(connection, owner, revision)
                return revision

    def _validate_continuity_evidence(
        self, connection: sqlite3.Connection, owner: str, evidence: Sequence[MemoryEvidence],
    ) -> None:
        for reference in evidence:
            key = self._resource_key("conversation", reference.conversation_id, 128)
            if reference.sequence > 2**63 - 1 or connection.execute(
                "SELECT 1 FROM lila_messages WHERE owner_key=? AND conversation_key=? AND sequence=?",
                (owner, key, reference.sequence),
            ).fetchone() is None:
                raise ContinuityConflict("Continuity evidence must reference this owner's committed history")

    def _has_procedural_support(
        self, connection: sqlite3.Connection, owner: str, fact: SelfModelFact,
    ) -> bool:
        # A low-risk promotion corroborates a procedural statement already present
        # in active long-term memory. It grants no permissions or runtime abilities.
        if fact.domain not in ("procedure", "skill") or not fact.evidence:
            return False
        now = time.time_ns() // 1_000_000
        for memory_id in fact.memory_ids:
            key = self._resource_key("memory", memory_id, 128)
            row = connection.execute(
                "SELECT nonce, ciphertext FROM lila_memories WHERE owner_key=? AND memory_key=?",
                (owner, key),
            ).fetchone()
            if row is None:
                continue
            memory = self._decode_memory(owner, key, *row)
            if (
                memory.is_searchable_at("active", now) and memory.content == fact.statement
                and memory.metadata is not None and memory.metadata.kind == "fact"
                and memory.metadata.layer == "procedural"
                and all(reference in memory.metadata.evidence for reference in fact.evidence)
            ):
                return True
        return False

    def _validate_continuity_links(
        self, connection: sqlite3.Connection, owner: str, records: Sequence[ContinuityRevision],
    ) -> None:
        if not self._checkpoint_links_are_active(connection, owner):
            raise ContinuityConflict("Checkpoint refers to a goal that is not active")
        for record in records:
            if isinstance(record.value, (Decision, SelfModelFact)):
                self._validate_continuity_evidence(connection, owner, record.value.evidence)
            if isinstance(record.value, SelfModelFact) and record.value.status == "evidence_backed":
                if not self._has_procedural_support(connection, owner, record.value):
                    raise ContinuityConflict("Self-model procedure requires matching active evidence")
            if isinstance(record.value, Goal):
                references = record.value.dependencies
            elif isinstance(record.value, Decision) and record.value.goal_id is not None:
                references = (record.value.goal_id,)
            else:
                continue
            for record_id in references:
                target = self._read_continuity_record(connection, owner, record_id)
                if record_id == record.record_id or target is None or not isinstance(target.value, Goal):
                    raise ContinuityConflict("Continuity reference requires an existing linked goal")

    def _checkpoint_links_are_active(self, connection: sqlite3.Connection, owner: str) -> bool:
        checkpoint = self._read_continuity_record(connection, owner, "current")
        if checkpoint is not None and isinstance(checkpoint.value, Checkpoint):
            for record_id in checkpoint.value.active_goal_ids:
                goal = self._read_continuity_record(connection, owner, record_id)
                if goal is None or not isinstance(goal.value, Goal) or goal.value.status != "active":
                    return False
        return True

    def _verify_checkpoint(self, connection: sqlite3.Connection, owner: str) -> None:
        if not self._checkpoint_links_are_active(connection, owner):
            raise LilaStoreIntegrityError("Checkpoint refers to a goal that is not active")

    async def get_character_profile(self, principal_id: str) -> LilaCharacterProfile:
        await self.initialize()
        return await asyncio.to_thread(self._get_character_profile_sync, self._owner_key(principal_id))

    def _get_character_profile_sync(self, owner_key: str) -> LilaCharacterProfile:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT nonce, ciphertext FROM lila_character_profiles WHERE owner_key=?", (owner_key,)
            ).fetchone()
        if row is None:
            return LilaCharacterProfile()
        return self._decode_character_profile(owner_key, row["nonce"], row["ciphertext"])

    async def save_character_profile(
        self, *, principal_id: str, profile: LilaCharacterProfile
    ) -> None:
        await self.initialize()
        await asyncio.to_thread(self._save_character_profile_sync, self._owner_key(principal_id), profile)

    def _save_character_profile_sync(self, owner_key: str, profile: LilaCharacterProfile) -> None:
        nonce, ciphertext = self._encrypt(
            profile.model_dump_json().encode("utf-8"), self._aad("character_profile", owner_key, "default"),
        )
        with closing(self._connect()) as connection:
            connection.execute(
                "INSERT INTO lila_character_profiles VALUES (?, ?, ?) "
                "ON CONFLICT(owner_key) DO UPDATE SET nonce=excluded.nonce, ciphertext=excluded.ciphertext",
                (owner_key, nonce, ciphertext),
            )

    async def list_providers(
        self, *, principal_id: str
    ) -> tuple[dict[str, object], ...]:
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        return await asyncio.to_thread(self._list_providers_sync, owner_key)

    def _list_providers_sync(
        self, owner_key: str
    ) -> tuple[dict[str, object], ...]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT provider_key, nonce, ciphertext FROM lila_providers "
                "WHERE owner_key=? ORDER BY updated_at_ms DESC, provider_key ASC",
                (owner_key,),
            ).fetchall()
        finally:
            connection.close()
        providers = [
            self._decode_provider(
                owner_key, str(row["provider_key"]), row["nonce"], row["ciphertext"]
            )
            for row in rows
        ]
        providers.sort(key=lambda item: str(item.get("provider_id", "")))
        return tuple(providers)

    async def delete_provider(
        self, *, principal_id: str, provider_id: str
    ) -> bool:
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        provider_key = self._resource_key("provider", provider_id, 64)
        return await asyncio.to_thread(
            self._delete_provider_sync, owner_key, provider_key
        )

    def _delete_provider_sync(self, owner_key: str, provider_key: str) -> bool:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = connection.execute(
                    "DELETE FROM lila_providers WHERE owner_key=? AND provider_key=?",
                    (owner_key, provider_key),
                )
                connection.execute("COMMIT")
                return cursor.rowcount == 1
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    @staticmethod
    def _validate_model_selection(provider_id: str, model_id: str) -> None:
        if (
            not isinstance(provider_id, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", provider_id)
        ):
            raise ValueError("provider_id is invalid")
        if (
            not isinstance(model_id, str)
            or not 1 <= len(model_id) <= 256
            or not model_id.strip()
            or any(ord(character) < 32 or ord(character) == 127 for character in model_id)
        ):
            raise ValueError("model_id is invalid")

    def _decode_conversation_model(
        self,
        owner_key: str,
        conversation_key: str,
        provider_key: str,
        nonce: bytes,
        ciphertext: bytes,
    ) -> dict[str, str]:
        plaintext = bytearray(
            self._decrypt(
                nonce,
                ciphertext,
                self._aad("conversation_model", owner_key, conversation_key, provider_key),
            )
        )
        try:
            payload = json.loads(plaintext.decode("utf-8"))
            if not isinstance(payload, dict):
                raise TypeError("conversation model payload must be an object")
            provider_id = payload.get("provider_id")
            model_id = payload.get("model_id")
            self._validate_model_selection(provider_id, model_id)
            if self._resource_key("provider", provider_id, 64) != provider_key:
                raise TypeError("provider identifier does not match its authenticated index")
            return {"provider_id": provider_id, "model_id": model_id}
        except LilaStoreIntegrityError:
            raise
        except Exception:
            raise LilaStoreIntegrityError(
                "Stored Lila conversation model selection failed validation"
            ) from None
        finally:
            plaintext[:] = bytes(len(plaintext))

    async def set_conversation_model(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        provider_id: str,
        model_id: str,
    ) -> None:
        """Persist an explicit owner-scoped provider/model selection for one conversation."""
        self._validate_model_selection(provider_id, model_id)
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        conversation_key = self._resource_key("conversation", conversation_id, 128)
        provider_key = self._resource_key("provider", provider_id, 64)
        payload = bytearray(
            json.dumps(
                {"provider_id": provider_id, "model_id": model_id},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        try:
            nonce, ciphertext = self._encrypt(
                bytes(payload),
                self._aad("conversation_model", owner_key, conversation_key, provider_key),
            )
        finally:
            payload[:] = bytes(len(payload))
        await asyncio.to_thread(
            self._set_conversation_model_sync,
            owner_key,
            conversation_key,
            provider_key,
            nonce,
            ciphertext,
        )

    def _set_conversation_model_sync(
        self,
        owner_key: str,
        conversation_key: str,
        provider_key: str,
        nonce: bytes,
        ciphertext: bytes,
    ) -> None:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                provider_row = connection.execute(
                    "SELECT nonce, ciphertext FROM lila_providers WHERE owner_key=? AND provider_key=?",
                    (owner_key, provider_key),
                ).fetchone()
                if provider_row is None:
                    raise ProviderNotFound("Provider not found for owner")
                provider = self._decode_provider(
                    owner_key, provider_key, provider_row["nonce"], provider_row["ciphertext"]
                )
                if not provider["enabled"]:
                    raise ProviderDisabled("Provider is disabled")
                now = int(time.time() * 1000)
                connection.execute(
                    """INSERT INTO lila_conversation_models(
                        owner_key, conversation_key, provider_key, nonce, ciphertext,
                        created_at_ms, updated_at_ms
                    ) VALUES(?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(owner_key, conversation_key) DO UPDATE SET
                        provider_key=excluded.provider_key,
                        nonce=excluded.nonce,
                        ciphertext=excluded.ciphertext,
                        updated_at_ms=excluded.updated_at_ms""",
                    (owner_key, conversation_key, provider_key, nonce, ciphertext, now, now),
                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    async def get_conversation_model(
        self,
        *,
        principal_id: str,
        conversation_id: str,
    ) -> dict[str, str] | None:
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        conversation_key = self._resource_key("conversation", conversation_id, 128)
        return await asyncio.to_thread(
            self._get_conversation_model_sync, owner_key, conversation_key
        )

    def _get_conversation_model_sync(
        self, owner_key: str, conversation_key: str
    ) -> dict[str, str] | None:
        connection = self._connect()
        try:
            row = connection.execute(
                """SELECT provider_key, nonce, ciphertext
                FROM lila_conversation_models
                WHERE owner_key=? AND conversation_key=?""",
                (owner_key, conversation_key),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return None
        return self._decode_conversation_model(
            owner_key,
            conversation_key,
            str(row["provider_key"]),
            row["nonce"],
            row["ciphertext"],
        )

