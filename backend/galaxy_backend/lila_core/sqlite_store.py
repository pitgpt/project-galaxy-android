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
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import stat
import time
from pathlib import Path
from threading import Lock
from typing import Sequence

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .contracts import CoreTurnResponse
from .memory import (
    ConversationMessage,
    IdempotencyKeyConflict,
    IdempotentTurnInProgress,
    IndexedMemoryCandidatePage,
    MemoryCorrectionConflict,
    MemoryLinkTargetNotFound,
    MemorySnippet,
    MemoryVectorCursor,
    MemoryVectorBackfillBatch,
    MemoryVectorBackfillLeaseLost,
    MemoryVectorBackfillResult,
    MemoryVectorBackfillStatus,
    StoredConversationMessage,
    StoredMemoryRecord,
)


# The provider HTTP timeout is capped at 120 seconds. Five minutes leaves room
# for request scheduling and durable completion while making abandoned
# reservations visible. This is observational only: it never unlocks a retry.
IDEMPOTENT_TURN_UNKNOWN_AFTER_MS = 5 * 60 * 1000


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


class LilaStorePublicationUncertainError(RuntimeError):
    """A destination may be visible, but directory durability is uncertain."""


class SqliteLilaStore:
    """One-file encrypted store implementing history and memory reader/writers.

    SQLite WAL plus FULL synchronous commits provide local durability for one
    backend instance on a local persistent volume. Do not share this WAL database
    across replicas or network filesystems. Production must supply an absolute
    database path on a persistent volume and a stable key from a secret manager.
    This adapter does not make an ephemeral container filesystem durable.
    """

    _SCHEMA_VERSION = 12
    _BACKUP_FORMAT = "lila-core-sqlite"
    _BACKUP_MANIFEST_VERSION = 1
    _MAX_BACKUP_MANIFEST_BYTES = 4_096
    _NONCE_BYTES = 12
    _MAX_MEMORY_VECTOR_DIMENSIONS = 4_096
    _MAX_MEMORY_VECTOR_PROFILES = 4
    _MEMORY_BACKFILL_BATCH = 128
    _MEMORY_VECTOR_BACKFILL_BATCH = 16
    _MEMORY_VECTOR_BACKFILL_LEASE_MS = 5 * 60 * 1000
    _MAX_MEMORY_CANDIDATES = 256
    _MAX_MEMORY_TERMS = 256
    _MAX_QUERY_TERMS = 64
    _MAX_SEMANTIC_CANDIDATES = 31
    _MAX_INDEXED_SEMANTIC_CANDIDATES = 128
    # Lexical relevance stays dominant; metadata provides a deterministic rerank.
    _MEMORY_STATUS_RELEVANCE = {
        "confirmed": 1.0,
        "preference": 0.9,
        "hypothesis": 0.65,
        "unreviewed": 0.55,
        "stale": 0.25,
        "superseded": 0.10,
    }
    _MEMORY_LEXICAL_WEIGHT = 0.85
    _MEMORY_METADATA_WEIGHT = 0.15
    _MEMORY_EXPIRED_VALIDITY_WEIGHT = 0.60

    def __init__(self, database_path: str | Path, encryption_key: bytes) -> None:
        path = Path(database_path)
        if not path.is_absolute():
            raise ValueError("Lila database path must be absolute")
        if path.name in {"", ".", ".."}:
            raise ValueError("Lila database path must identify a file")
        if not isinstance(encryption_key, (bytes, bytearray)) or len(encryption_key) != 32:
            raise ValueError("Lila storage encryption key must contain exactly 32 bytes")

        master = bytes(encryption_key)
        encryption_subkey = hmac.new(master, b"lila-storage-encryption-v1", hashlib.sha256).digest()
        self._index_key = hmac.new(master, b"lila-storage-index-v1", hashlib.sha256).digest()
        self._cipher = AESGCM(encryption_subkey)
        self._backup_manifest_key = hmac.new(
            master, b"lila-backup-manifest-v1", hashlib.sha256
        ).digest()
        self._path = path
        self._initialized = False
        self._init_lock = Lock()

    def __repr__(self) -> str:
        return f"{type(self).__name__}(database_path={str(self._path)!r})"

    async def initialize(self) -> None:
        await asyncio.to_thread(self._ensure_initialized_sync)

    async def create_backup(self, destination: str | Path) -> dict[str, int | str]:
        """Create an authenticated, single-file SQLite snapshot and signed manifest.

        SQLite's online backup API includes committed WAL data. The destination
        is never overwritten; both files are published atomically within a
        private directory. The manifest key is derived from, but never stores,
        the caller-supplied storage key.
        """
        await self.initialize()
        return await asyncio.to_thread(self._create_backup_sync, Path(destination))

    @classmethod
    async def restore_backup(
        cls,
        backup_path: str | Path,
        destination_path: str | Path,
        encryption_key: bytes,
        minimum_backup_created_at_ms: int | None = None,
    ) -> dict[str, int | str]:
        """Restore a verified backup, optionally enforcing a trusted external age floor.

        The minimum timestamp must come from a monotonic trust source outside
        this backup artifact (for example, an operator-controlled recovery
        checkpoint). A timestamp stored only in the SQLite database or its
        manifest cannot independently prevent whole-store rollback.
        """
        return await asyncio.to_thread(
            cls._restore_backup_sync,
            Path(backup_path),
            Path(destination_path),
            encryption_key,
            minimum_backup_created_at_ms,
        )

    def _create_backup_sync(self, destination: Path) -> dict[str, int | str]:
        if not destination.is_absolute():
            raise ValueError("Lila backup destination must be an absolute path")
        destination = Path(os.path.abspath(destination))
        if destination == self._path:
            raise ValueError("Lila backup must not replace the live database")
        manifest_path = Path(f"{destination}.manifest.json")
        if manifest_path == self._path:
            raise ValueError("Lila backup manifest conflicts with the live database")

        parent = destination.parent
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._validate_private_directory(parent)
        if os.path.lexists(destination) or os.path.lexists(manifest_path):
            raise FileExistsError("Lila backup destination already exists")
        self._validate_private_regular_file(self._path)

        token = secrets.token_hex(12)
        temporary_database = parent / f".{destination.name}.{token}.tmp"
        temporary_manifest = parent / f".{destination.name}.{token}.manifest.tmp"
        try:
            descriptor = os.open(
                temporary_database,
                os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            os.fchmod(descriptor, 0o600)
            os.close(descriptor)

            source = self._connect()
            target: sqlite3.Connection | None = None
            try:
                target = sqlite3.connect(
                    str(temporary_database), timeout=5.0, isolation_level=None
                )
                source.backup(target, pages=128, sleep=0.05)
                journal_mode = str(
                    target.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
                ).lower()
                if journal_mode != "delete":
                    raise LilaStoreIntegrityError("Lila backup journal mode is invalid")
                version = int(target.execute("PRAGMA user_version").fetchone()[0])
                if version != self._SCHEMA_VERSION:
                    raise LilaStoreIntegrityError("Lila backup schema version is unsupported")
                integrity = tuple(
                    str(row[0]).lower()
                    for row in target.execute("PRAGMA integrity_check").fetchall()
                )
                if integrity != ("ok",):
                    raise LilaStoreIntegrityError("Lila backup database failed integrity validation")
                if target.execute("PRAGMA foreign_key_check").fetchall():
                    raise LilaStoreIntegrityError("Lila backup database has foreign-key violations")
                key_row = target.execute(
                    "SELECT key_check FROM lila_meta WHERE singleton=1"
                ).fetchone()
                if key_row is None or not hmac.compare_digest(
                    bytes(key_row[0]), self._key_check()
                ):
                    raise LilaStoreIntegrityError("Lila backup storage key does not match")
            finally:
                if target is not None:
                    target.close()
                source.close()

            for suffix in ("-wal", "-shm"):
                if os.path.lexists(Path(f"{temporary_database}{suffix}")):
                    raise LilaStoreIntegrityError("Lila backup is not a self-contained snapshot")
            self._validate_private_regular_file(temporary_database)
            self._verify_backup_database(temporary_database, self._key_check())
            self._verify_encrypted_records_sync(temporary_database)
            self._fsync_file(temporary_database)
            digest, size = self._sha256_file(temporary_database)

            fields: dict[str, int | str] = {
                "format": self._BACKUP_FORMAT,
                "version": self._BACKUP_MANIFEST_VERSION,
                "schema_version": self._SCHEMA_VERSION,
                "created_at_ms": int(time.time() * 1000),
                "database_size": size,
                "database_sha256": digest,
            }
            canonical = json.dumps(
                fields, sort_keys=True, separators=(",", ":"), ensure_ascii=True
            ).encode("ascii")
            signature = hmac.new(
                self._backup_manifest_key,
                b"lila-backup-manifest-v1\0" + canonical,
                hashlib.sha256,
            ).hexdigest()
            manifest = json.dumps(
                {**fields, "signature": signature},
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
            ).encode("ascii")
            descriptor = os.open(
                temporary_manifest,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            try:
                os.fchmod(descriptor, 0o600)
                self._write_all(descriptor, manifest)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)

            # Hard-link publication is atomic and never replaces an existing
            # target. The manifest remains the commit marker for restore.
            self._publish_file_no_replace(temporary_database, destination)
            self._publish_file_no_replace(temporary_manifest, manifest_path)
            try:
                temporary_database.unlink()
                temporary_manifest.unlink()
                self._fsync_directory(parent)
            except OSError as exc:
                raise LilaStorePublicationUncertainError(
                    "Lila backup may be published; inspect the database and manifest before retrying"
                ) from exc
            return {
                **fields,
                "backup_path": str(destination),
                "manifest_path": str(manifest_path),
            }
        except BaseException:
            # Published paths are never rolled back by pathname. A lstat/unlink
            # sequence can delete a different file if the destination is swapped
            # between the check and unlink. The manifest is the backup commit
            # marker; an incomplete database-only artifact is not restorable.
            try:
                self._fsync_directory(parent)
            except OSError:
                pass
            raise
        finally:
            for path in (temporary_database, temporary_manifest):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass

    @classmethod
    def _restore_backup_sync(
        cls,
        backup_path: Path,
        destination_path: Path,
        encryption_key: bytes,
        minimum_backup_created_at_ms: int | None = None,
    ) -> dict[str, int | str]:
        if minimum_backup_created_at_ms is not None and (
            isinstance(minimum_backup_created_at_ms, bool)
            or not isinstance(minimum_backup_created_at_ms, int)
            or minimum_backup_created_at_ms < 0
        ):
            raise ValueError("Lila trusted backup timestamp must be a non-negative integer")
        if not isinstance(encryption_key, (bytes, bytearray)) or len(encryption_key) != 32:
            raise ValueError("Lila storage encryption key must contain exactly 32 bytes")
        master = bytes(encryption_key)
        if not backup_path.is_absolute() or not destination_path.is_absolute():
            raise ValueError("Lila backup and restore paths must be absolute")
        backup_path = Path(os.path.abspath(backup_path))
        destination_path = Path(os.path.abspath(destination_path))
        manifest_path = Path(f"{backup_path}.manifest.json")
        if destination_path in {backup_path, manifest_path}:
            raise ValueError("Lila restore destination conflicts with its backup source")

        cls._validate_private_regular_file(backup_path)
        for suffix in ("-wal", "-shm"):
            if os.path.lexists(Path(f"{backup_path}{suffix}")):
                raise LilaStoreIntegrityError("Lila backup is not a self-contained snapshot")
        manifest = cls._read_backup_manifest(manifest_path, master)
        if minimum_backup_created_at_ms is not None and int(
            manifest["created_at_ms"]
        ) < minimum_backup_created_at_ms:
            raise LilaStoreIntegrityError(
                "Lila backup predates the trusted restore checkpoint"
            )
        digest, size = cls._sha256_file(backup_path)
        if size != manifest["database_size"] or not hmac.compare_digest(
            digest, str(manifest["database_sha256"])
        ):
            raise LilaStoreIntegrityError("Lila backup digest does not match its manifest")

        index_key = hmac.new(master, b"lila-storage-index-v1", hashlib.sha256).digest()
        expected_key_check = hmac.new(
            index_key, b"lila-store-key-check-v1", hashlib.sha256
        ).digest()
        source_schema = int(manifest["schema_version"])
        cls._verify_backup_database(backup_path, expected_key_check, schema_version=source_schema)
        verifier = cls(backup_path, master)
        if source_schema == cls._SCHEMA_VERSION:
            verifier._verify_encrypted_records_sync(backup_path)

        # Authenticate the original v11 artifact first, then migrate only an
        # isolated private copy. The signed backup remains immutable.
        migration_copy: Path | None = None
        restore_source = backup_path
        if source_schema == 11:
            migration_copy = backup_path.parent / f".{backup_path.name}.{secrets.token_hex(12)}.v12-migrate.tmp"
            descriptor = os.open(migration_copy, os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
            try:
                os.fchmod(descriptor, 0o600)
                cls._copy_file_to_descriptor(restore_source, descriptor)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            try:
                migrated = cls(migration_copy, master)
                # Restore already runs in a worker thread. Use the synchronous
                # initializer here; the async wrapper would create an un-awaited
                # coroutine and leave the legacy schema unmigrated.
                migrated._ensure_initialized_sync()
                # Initialization uses WAL for live stores. A restored artifact
                # must remain a self-contained single-file database, so checkpoint
                # the isolated migration copy and switch it back to DELETE mode
                # before validating or publishing it.
                migration_connection = sqlite3.connect(
                    str(migration_copy), timeout=5.0, isolation_level=None
                )
                try:
                    checkpoint = migration_connection.execute(
                        "PRAGMA wal_checkpoint(TRUNCATE)"
                    ).fetchone()
                    if checkpoint is not None and int(checkpoint[0]) != 0:
                        raise LilaStoreIntegrityError(
                            "Lila restore migration could not checkpoint its database"
                        )
                    journal_mode = str(
                        migration_connection.execute(
                            "PRAGMA journal_mode=DELETE"
                        ).fetchone()[0]
                    ).lower()
                    if journal_mode != "delete":
                        raise LilaStoreIntegrityError(
                            "Lila restore migration is not a single-file database"
                        )
                finally:
                    migration_connection.close()
                # Reassert DELETE mode from a fresh connection after the migration
                # connection has fully closed. SQLite may leave a WAL sidecar
                # after schema writes; the restore artifact must be self-contained.
                finalization_connection = sqlite3.connect(
                    str(migration_copy), timeout=5.0, isolation_level=None
                )
                try:
                    final_checkpoint = finalization_connection.execute(
                        "PRAGMA wal_checkpoint(TRUNCATE)"
                    ).fetchone()
                    if final_checkpoint is not None and int(final_checkpoint[0]) != 0:
                        raise LilaStoreIntegrityError(
                            "Lila restore migration could not finalize its WAL"
                        )
                    final_mode = str(
                        finalization_connection.execute(
                            "PRAGMA journal_mode=DELETE"
                        ).fetchone()[0]
                    ).lower()
                    if final_mode != "delete":
                        raise LilaStoreIntegrityError(
                            "Lila restore migration could not finalize single-file mode"
                        )
                finally:
                    finalization_connection.close()
                for suffix in ("-wal", "-shm"):
                    sidecar = Path(f"{migration_copy}{suffix}")
                    if os.path.lexists(sidecar):
                        sidecar.unlink()
                cls._verify_backup_database(migration_copy, expected_key_check)
                migrated._verify_encrypted_records_sync(migration_copy)
                verifier = migrated
                restore_source = migration_copy
            except BaseException:
                try:
                    migration_copy.unlink()
                except FileNotFoundError:
                    pass
                raise

        restore_digest, restore_size = cls._sha256_file(restore_source)
        parent = destination_path.parent
        try:
            parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            cls._validate_private_directory(parent)
            if os.path.lexists(destination_path):
                raise FileExistsError("Lila restore destination already exists")
            temporary_restore = parent / (
                f".{destination_path.name}.{secrets.token_hex(12)}.restore.tmp"
            )
            descriptor = os.open(
                temporary_restore,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
        except BaseException:
            if migration_copy is not None:
                try:
                    migration_copy.unlink()
                except FileNotFoundError:
                    pass
            raise
        try:
            cls._copy_file_to_descriptor(restore_source, descriptor)
            os.fchmod(descriptor, 0o600)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

        try:
            cls._validate_private_regular_file(temporary_restore)
            restored_digest, restored_size = cls._sha256_file(temporary_restore)
            if restored_size != restore_size or not hmac.compare_digest(restored_digest, restore_digest):
                raise LilaStoreIntegrityError("Restored Lila database failed digest validation")
            cls._verify_backup_database(temporary_restore, expected_key_check)
            verifier._verify_encrypted_records_sync(temporary_restore)
            cls._publish_file_no_replace(temporary_restore, destination_path)
            try:
                temporary_restore.unlink()
                cls._fsync_directory(parent)
            except OSError as exc:
                raise LilaStorePublicationUncertainError(
                    "Lila restore may be published; inspect the destination before retrying"
                ) from exc
        finally:
            try:
                temporary_restore.unlink()
            except FileNotFoundError:
                pass
            if migration_copy is not None:
                try:
                    migration_copy.unlink()
                except FileNotFoundError:
                    pass

        return {
            "format": str(manifest["format"]),
            "version": int(manifest["version"]),
            "schema_version": int(manifest["schema_version"]),
            "created_at_ms": int(manifest["created_at_ms"]),
            "database_size": size,
            "database_sha256": digest,
            "restored_path": str(destination_path),
        }

    @classmethod
    def _read_backup_manifest(
        cls, manifest_path: Path, encryption_key: bytes
    ) -> dict[str, int | str]:
        raw = cls._read_private_bytes(
            manifest_path, maximum_bytes=cls._MAX_BACKUP_MANIFEST_BYTES
        )

        def reject_duplicate_keys(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate manifest key")
                result[key] = value
            return result

        try:
            manifest = json.loads(
                raw.decode("ascii"), object_pairs_hook=reject_duplicate_keys
            )
        except (UnicodeDecodeError, ValueError, TypeError):
            raise LilaStoreIntegrityError("Lila backup manifest is invalid") from None
        required = {
            "format",
            "version",
            "schema_version",
            "created_at_ms",
            "database_size",
            "database_sha256",
            "signature",
        }
        if not isinstance(manifest, dict) or set(manifest) != required:
            raise LilaStoreIntegrityError("Lila backup manifest is invalid")
        if (
            manifest["format"] != cls._BACKUP_FORMAT
            or type(manifest["version"]) is not int
            or manifest["version"] != cls._BACKUP_MANIFEST_VERSION
            or type(manifest["schema_version"]) is not int
            or manifest["schema_version"] not in {11, cls._SCHEMA_VERSION}
            or type(manifest["created_at_ms"]) is not int
            or manifest["created_at_ms"] <= 0
            or type(manifest["database_size"]) is not int
            or manifest["database_size"] <= 0
            or not isinstance(manifest["database_sha256"], str)
            or re.fullmatch(r"[0-9a-f]{64}", manifest["database_sha256"]) is None
            or not isinstance(manifest["signature"], str)
            or re.fullmatch(r"[0-9a-f]{64}", manifest["signature"]) is None
        ):
            raise LilaStoreIntegrityError("Lila backup manifest is invalid")

        fields = {key: manifest[key] for key in required if key != "signature"}
        canonical = json.dumps(
            fields, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("ascii")
        manifest_key = hmac.new(
            encryption_key, b"lila-backup-manifest-v1", hashlib.sha256
        ).digest()
        expected = hmac.new(
            manifest_key,
            b"lila-backup-manifest-v1\0" + canonical,
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected, manifest["signature"]):
            raise LilaStoreIntegrityError("Lila backup manifest authentication failed")
        return fields

    @classmethod
    def _verify_backup_database(
        cls, path: Path, expected_key_check: bytes, *, schema_version: int | None = None
    ) -> None:
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                path.as_uri() + "?mode=ro", uri=True, timeout=5.0
            )
            integrity = tuple(
                str(row[0]).lower()
                for row in connection.execute("PRAGMA integrity_check").fetchall()
            )
            if integrity != ("ok",):
                raise LilaStoreIntegrityError("Lila backup database failed integrity validation")
            actual_schema = int(connection.execute("PRAGMA user_version").fetchone()[0])
            accepted_schema = cls._SCHEMA_VERSION if schema_version is None else schema_version
            if actual_schema != accepted_schema or accepted_schema not in {11, cls._SCHEMA_VERSION}:
                raise LilaStoreIntegrityError("Lila backup schema version is unsupported")
            if str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "delete":
                raise LilaStoreIntegrityError("Lila backup is not a single-file database")
            if connection.execute("PRAGMA foreign_key_check").fetchall():
                raise LilaStoreIntegrityError("Lila backup database has foreign-key violations")
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            required_tables = {"lila_messages", "lila_memories", "lila_meta"}
            if accepted_schema == cls._SCHEMA_VERSION:
                required_tables.add("lila_conversation_seals")
            if not required_tables.issubset(tables):
                raise LilaStoreIntegrityError("Lila backup database schema is incomplete")
            message_columns = {
                str(row[1]) for row in connection.execute("PRAGMA table_info(lila_messages)")
            }
            if accepted_schema == cls._SCHEMA_VERSION and "integrity_mac" not in message_columns:
                raise LilaStoreIntegrityError("Lila backup transcript integrity schema is incomplete")
            if accepted_schema == 11 and "turn_metadata_mac" not in message_columns:
                raise LilaStoreIntegrityError("Lila backup provenance integrity schema is incomplete")
            row = connection.execute(
                "SELECT key_check FROM lila_meta WHERE singleton=1"
            ).fetchone()
            if row is None or not hmac.compare_digest(
                bytes(row[0]), expected_key_check
            ):
                raise LilaStoreIntegrityError("Lila backup storage key does not match")
        except sqlite3.Error:
            raise LilaStoreIntegrityError(
                "Lila backup database failed integrity validation"
            ) from None
        finally:
            if connection is not None:
                connection.close()


    def _verify_encrypted_records_sync(self, path: Path) -> dict[str, int]:
        """Authenticate every encrypted record before a backup is published or restored.

        The explicit column registry is intentional: adding a new nonce/ciphertext
        column without extending this verifier makes backup and restore fail closed.
        """
        expected_encrypted_columns = {
            "lila_messages": {"nonce", "ciphertext"},
            "lila_memories": {"nonce", "ciphertext"},
            "lila_memory_vectors": {"nonce", "ciphertext"},
            "lila_turn_requests": {"response_nonce", "response_ciphertext"},
            "lila_providers": {"nonce", "ciphertext"},
            "lila_conversation_models": {"nonce", "ciphertext"},
        }
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                path.as_uri() + "?mode=ro", uri=True, timeout=5.0
            )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")

            tables = {
                str(row["name"])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }
            actual_encrypted_columns: dict[str, set[str]] = {}
            for table in sorted(tables):
                escaped_table = table.replace('"', '""')
                columns = {
                    str(row["name"])
                    for row in connection.execute(
                        'PRAGMA table_info("' + escaped_table + '")'
                    ).fetchall()
                }
                protected = {
                    column
                    for column in columns
                    if column in {"nonce", "ciphertext"}
                    or column.endswith("_nonce")
                    or column.endswith("_ciphertext")
                }
                if protected:
                    actual_encrypted_columns[table] = protected

            if actual_encrypted_columns != expected_encrypted_columns:
                raise LilaStoreIntegrityError(
                    "Lila encrypted record schema is not fully covered by integrity verification"
                )
            if "lila_conversation_seals" not in tables:
                raise LilaStoreIntegrityError("Lila conversation integrity schema is incomplete")
            message_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(lila_messages)").fetchall()
            }
            if "integrity_mac" not in message_columns:
                raise LilaStoreIntegrityError("Lila transcript integrity column is missing")
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) != self._SCHEMA_VERSION:
                raise LilaStoreIntegrityError(
                    "Lila encrypted record schema version is unsupported"
                )
            if connection.execute("PRAGMA foreign_key_check").fetchall():
                raise LilaStoreIntegrityError(
                    "Lila encrypted record database has foreign-key violations"
                )
            key_row = connection.execute(
                "SELECT key_check FROM lila_meta WHERE singleton=1"
            ).fetchone()
            if key_row is None or not hmac.compare_digest(
                bytes(key_row["key_check"]), self._key_check()
            ):
                raise LilaStoreIntegrityError(
                    "Lila encrypted record storage key does not match"
                )

            def require_index(value: object) -> str:
                if (
                    not isinstance(value, str)
                    or re.fullmatch(r"[0-9a-f]{64}", value) is None
                ):
                    raise LilaStoreIntegrityError(
                        "Stored Lila authenticated index is invalid"
                    )
                return value

            counts = {
                "messages": 0,
                "turn_metadata": 0,
                "memories": 0,
                "memory_vectors": 0,
                "idempotent_responses": 0,
                "providers": 0,
                "conversation_models": 0,
                "conversation_seals": 0,
            }
            conversation_states: dict[tuple[str, str], tuple[int, int, bytes]] = {}

            for row in connection.execute(
                "SELECT m.owner_key, m.conversation_key, m.sequence, m.role, "
                "m.nonce, m.ciphertext, m.created_at_ms, m.integrity_mac, "
                "m.turn_metadata_mac AS message_metadata_mac, "
                "t.assistant_sequence AS metadata_sequence, t.provider_id, t.model_id, "
                "t.fallback_from_provider_id, t.fallback_from_model_id, "
                "t.fallback_reason, t.identity_revision "
                "FROM lila_messages AS m LEFT JOIN lila_turn_metadata AS t ON "
                "t.owner_key=m.owner_key AND t.conversation_key=m.conversation_key "
                "AND t.assistant_sequence=m.sequence "
                "ORDER BY m.owner_key, m.conversation_key, m.sequence"
            ):
                owner_key = require_index(row["owner_key"])
                conversation_key = require_index(row["conversation_key"])
                sequence = row["sequence"]
                role = row["role"]
                if (
                    type(sequence) is not int
                    or sequence < 1
                    or role not in {"user", "assistant"}
                    or type(row["created_at_ms"]) is not int
                    or row["created_at_ms"] < 0
                ):
                    raise LilaStoreIntegrityError(
                        "Stored Lila message metadata is invalid"
                    )
                chain_key = (owner_key, conversation_key)
                previous_state = conversation_states.get(chain_key)
                previous_count, previous_sequence, previous_mac = (
                    previous_state if previous_state is not None else (0, 0, bytes(32))
                )
                if sequence <= previous_sequence:
                    raise LilaStoreIntegrityError(
                        "Stored Lila conversation history is incomplete or out of order"
                    )
                expected_integrity_mac = self._conversation_message_mac(
                    owner_key=owner_key,
                    conversation_key=conversation_key,
                    sequence=sequence,
                    role=role,
                    nonce=row["nonce"],
                    ciphertext=row["ciphertext"],
                    created_at_ms=row["created_at_ms"],
                    previous_mac=previous_mac,
                )
                stored_integrity_mac = row["integrity_mac"]
                if (
                    not isinstance(stored_integrity_mac, (bytes, bytearray, memoryview))
                    or len(stored_integrity_mac) != hashlib.sha256().digest_size
                    or not hmac.compare_digest(bytes(stored_integrity_mac), expected_integrity_mac)
                ):
                    raise LilaStoreIntegrityError(
                        "Stored Lila conversation history failed completeness authentication"
                    )
                conversation_states[chain_key] = (
                    previous_count + 1, sequence, expected_integrity_mac
                )
                plaintext = self._decrypt(
                    row["nonce"],
                    row["ciphertext"],
                    self._aad(
                        "message",
                        owner_key,
                        conversation_key,
                        str(sequence) + ":" + str(role),
                    ),
                )
                try:
                    ConversationMessage(
                        role=role,
                        content=plaintext.decode("utf-8"),
                    )
                except Exception:
                    raise LilaStoreIntegrityError(
                        "Stored Lila message failed validation"
                    ) from None
                if self._verify_turn_metadata_row(
                    owner_key=owner_key,
                    conversation_key=conversation_key,
                    assistant_sequence=sequence,
                    message_role=role,
                    metadata_present=row["metadata_sequence"] is not None,
                    message_metadata_mac=row["message_metadata_mac"],
                    provider_id=row["provider_id"],
                    model_id=row["model_id"],
                    fallback_from_provider_id=row["fallback_from_provider_id"],
                    fallback_from_model_id=row["fallback_from_model_id"],
                    fallback_reason=row["fallback_reason"],
                    identity_revision=row["identity_revision"],
                ):
                    counts["turn_metadata"] += 1
                counts["messages"] += 1

            seal_rows = connection.execute(
                "SELECT owner_key, conversation_key, message_count, last_sequence, "
                "last_mac, seal_mac FROM lila_conversation_seals"
            ).fetchall()
            if len(seal_rows) != len(conversation_states):
                raise LilaStoreIntegrityError(
                    "Stored Lila conversation seal inventory does not match history"
                )
            for seal in seal_rows:
                seal_owner = require_index(seal["owner_key"])
                seal_conversation = require_index(seal["conversation_key"])
                state = conversation_states.get((seal_owner, seal_conversation))
                if state is None:
                    raise LilaStoreIntegrityError(
                        "Stored Lila conversation seal has no matching history"
                    )
                message_count, last_sequence, last_mac = state
                if (
                    type(seal["message_count"]) is not int
                    or type(seal["last_sequence"]) is not int
                    or seal["message_count"] != message_count
                    or seal["last_sequence"] != last_sequence
                    or not isinstance(seal["last_mac"], (bytes, bytearray, memoryview))
                    or len(seal["last_mac"]) != hashlib.sha256().digest_size
                    or not hmac.compare_digest(bytes(seal["last_mac"]), last_mac)
                ):
                    raise LilaStoreIntegrityError(
                        "Stored Lila conversation seal does not match its history"
                    )
                expected_seal_mac = self._conversation_seal_mac(
                    owner_key=seal_owner,
                    conversation_key=seal_conversation,
                    message_count=message_count,
                    last_sequence=last_sequence,
                    last_mac=last_mac,
                )
                if (
                    not isinstance(seal["seal_mac"], (bytes, bytearray, memoryview))
                    or len(seal["seal_mac"]) != hashlib.sha256().digest_size
                    or not hmac.compare_digest(bytes(seal["seal_mac"]), expected_seal_mac)
                ):
                    raise LilaStoreIntegrityError(
                        "Stored Lila conversation seal failed authentication"
                    )
                counts["conversation_seals"] += 1

            for row in connection.execute(
                "SELECT owner_key, memory_key, nonce, ciphertext "
                "FROM lila_memories"
            ):
                owner_key = require_index(row["owner_key"])
                memory_key = require_index(row["memory_key"])
                memory = self._decode_memory(
                    owner_key,
                    memory_key,
                    row["nonce"],
                    row["ciphertext"],
                )
                if self._resource_key("memory", memory.memory_id, 128) != memory_key:
                    raise LilaStoreIntegrityError(
                        "Stored Lila memory identifier does not match its authenticated index"
                    )
                expected_term_keys = set(self._term_keys(owner_key, memory.content)) or {""}
                stored_term_keys = {
                    str(term_row["term_key"])
                    for term_row in connection.execute(
                        "SELECT term_key FROM lila_memory_terms "
                        "WHERE owner_key=? AND memory_key=?",
                        (owner_key, memory_key),
                    )
                }
                if stored_term_keys != expected_term_keys:
                    raise LilaStoreIntegrityError(
                        "Stored Lila memory term index failed integrity validation"
                    )
                counts["memories"] += 1

            vector_query = (
                "SELECT v.owner_key, v.memory_key, v.profile_key, v.source_digest, "
                "v.nonce, v.ciphertext, m.nonce AS memory_nonce, "
                "m.ciphertext AS memory_ciphertext "
                "FROM lila_memory_vectors AS v "
                "JOIN lila_memories AS m "
                "ON m.owner_key=v.owner_key AND m.memory_key=v.memory_key"
            )
            for row in connection.execute(vector_query):
                owner_key = require_index(row["owner_key"])
                memory_key = require_index(row["memory_key"])
                profile_key = require_index(row["profile_key"])
                source_digest = require_index(row["source_digest"])
                memory = self._decode_memory(
                    owner_key,
                    memory_key,
                    row["memory_nonce"],
                    row["memory_ciphertext"],
                )
                if self._resource_key("memory", memory.memory_id, 128) != memory_key:
                    raise LilaStoreIntegrityError(
                        "Stored Lila vector memory identifier does not match its authenticated index"
                    )
                expected_source_digest = self._memory_vector_source_digest(
                    owner_key, memory.content
                )
                if not hmac.compare_digest(source_digest, expected_source_digest):
                    raise LilaStoreIntegrityError(
                        "Stored Lila memory vector source does not match its memory"
                    )
                plaintext = self._decrypt(
                    row["nonce"],
                    row["ciphertext"],
                    self._aad(
                        "memory_embedding", owner_key, memory_key, profile_key
                    ),
                )
                try:
                    payload = json.loads(plaintext.decode("utf-8"))
                    if (
                        not isinstance(payload, dict)
                        or type(payload.get("schema_version")) is not int
                        or payload["schema_version"] != 1
                        or type(payload.get("dimensions")) is not int
                        or not 1 <= payload["dimensions"] <= self._MAX_MEMORY_VECTOR_DIMENSIONS
                    ):
                        raise ValueError("invalid vector payload metadata")
                    vector = self._validate_memory_vector(payload.get("vector"))
                    if len(vector) != payload["dimensions"]:
                        raise ValueError("vector dimensions do not match payload metadata")
                except Exception:
                    raise LilaStoreIntegrityError(
                        "Stored Lila memory vector failed validation"
                    ) from None
                counts["memory_vectors"] += 1

            for row in connection.execute(
                "SELECT owner_key, request_key, conversation_key, request_digest, state, "
                "response_nonce, response_ciphertext FROM lila_turn_requests"
            ):
                owner_key = require_index(row["owner_key"])
                request_key = require_index(row["request_key"])
                conversation_key = require_index(row["conversation_key"])
                require_index(row["request_digest"])
                state = row["state"]
                nonce = row["response_nonce"]
                ciphertext = row["response_ciphertext"]
                if state == "pending":
                    if nonce is not None or ciphertext is not None:
                        raise LilaStoreIntegrityError(
                            "Stored Lila pending idempotency record is invalid"
                        )
                    continue
                if (
                    state != "completed"
                    or nonce is None
                    or ciphertext is None
                    or len(bytes(nonce)) != self._NONCE_BYTES
                ):
                    raise LilaStoreIntegrityError(
                        "Stored Lila idempotency result is invalid"
                    )
                plaintext = self._decrypt(
                    nonce,
                    ciphertext,
                    self._aad("turn_response", owner_key, request_key),
                )
                try:
                    response = CoreTurnResponse.model_validate_json(plaintext)
                except Exception:
                    raise LilaStoreIntegrityError(
                        "Stored Lila idempotency result failed validation"
                    ) from None
                if (
                    self._resource_key("conversation", response.conversation_id, 128)
                    != conversation_key
                ):
                    raise LilaStoreIntegrityError(
                        "Stored Lila idempotency result belongs to another conversation"
                    )
                counts["idempotent_responses"] += 1

            for row in connection.execute(
                "SELECT owner_key, provider_key, nonce, ciphertext FROM lila_providers"
            ):
                owner_key = require_index(row["owner_key"])
                provider_key = require_index(row["provider_key"])
                self._decode_provider(
                    owner_key, provider_key, row["nonce"], row["ciphertext"]
                )
                counts["providers"] += 1

            for row in connection.execute(
                "SELECT owner_key, conversation_key, provider_key, nonce, ciphertext "
                "FROM lila_conversation_models"
            ):
                owner_key = require_index(row["owner_key"])
                conversation_key = require_index(row["conversation_key"])
                provider_key = require_index(row["provider_key"])
                self._decode_conversation_model(
                    owner_key,
                    conversation_key,
                    provider_key,
                    row["nonce"],
                    row["ciphertext"],
                )
                counts["conversation_models"] += 1

            return counts
        except LilaStoreIntegrityError:
            raise
        except sqlite3.Error:
            raise LilaStoreIntegrityError(
                "Stored Lila database failed integrity validation"
            ) from None
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def _validate_private_directory(path: Path) -> None:
        if path.is_symlink():
            raise RuntimeError("Lila backup directory must not be a symbolic link")
        try:
            directory_stat = path.stat()
        except OSError:
            raise RuntimeError("Lila backup directory is unavailable") from None
        if (
            not stat.S_ISDIR(directory_stat.st_mode)
            or stat.S_IMODE(directory_stat.st_mode) & 0o077
            or (
                hasattr(os, "geteuid")
                and directory_stat.st_uid != os.geteuid()
            )
        ):
            raise RuntimeError("Lila backup directory must be private to the service account")

    @staticmethod
    def _validate_private_regular_file(path: Path) -> None:
        try:
            file_stat = path.lstat()
        except OSError:
            raise LilaStoreIntegrityError("Lila backup file is unavailable") from None
        if (
            not stat.S_ISREG(file_stat.st_mode)
            or file_stat.st_nlink != 1
            or stat.S_IMODE(file_stat.st_mode) & 0o077
            or (hasattr(os, "geteuid") and file_stat.st_uid != os.geteuid())
        ):
            raise LilaStoreIntegrityError("Lila backup file must be private and regular")

    @classmethod
    def _read_private_bytes(cls, path: Path, *, maximum_bytes: int) -> bytes:
        try:
            descriptor = os.open(
                path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            )
        except OSError:
            raise LilaStoreIntegrityError("Lila backup manifest is unavailable") from None
        try:
            file_stat = os.fstat(descriptor)
            if (
                not stat.S_ISREG(file_stat.st_mode)
                or file_stat.st_nlink != 1
                or stat.S_IMODE(file_stat.st_mode) & 0o077
                or (hasattr(os, "geteuid") and file_stat.st_uid != os.geteuid())
                or file_stat.st_size > maximum_bytes
            ):
                raise LilaStoreIntegrityError("Lila backup manifest is not a private bounded file")
            data = bytearray()
            while len(data) <= maximum_bytes:
                chunk = os.read(descriptor, min(1024, maximum_bytes + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            if len(data) > maximum_bytes:
                raise LilaStoreIntegrityError("Lila backup manifest exceeds its size limit")
            return bytes(data)
        finally:
            os.close(descriptor)

    @staticmethod
    def _write_all(descriptor: int, data: bytes) -> None:
        remaining = memoryview(data)
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise OSError("Unable to write Lila backup file")
            remaining = remaining[written:]

    @classmethod
    def _copy_file_to_descriptor(cls, source: Path, destination_descriptor: int) -> None:
        source_descriptor = os.open(
            source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        )
        try:
            file_stat = os.fstat(source_descriptor)
            if (
                not stat.S_ISREG(file_stat.st_mode)
                or file_stat.st_nlink != 1
                or stat.S_IMODE(file_stat.st_mode) & 0o077
                or (hasattr(os, "geteuid") and file_stat.st_uid != os.geteuid())
            ):
                raise LilaStoreIntegrityError("Lila backup source is not a private regular file")
            while True:
                chunk = os.read(source_descriptor, 1024 * 1024)
                if not chunk:
                    break
                cls._write_all(destination_descriptor, chunk)
        finally:
            os.close(source_descriptor)

    @classmethod
    def _sha256_file(cls, path: Path) -> tuple[str, int]:
        descriptor = os.open(
            path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        )
        digest = hashlib.sha256()
        size = 0
        try:
            file_stat = os.fstat(descriptor)
            if (
                not stat.S_ISREG(file_stat.st_mode)
                or file_stat.st_nlink != 1
                or stat.S_IMODE(file_stat.st_mode) & 0o077
                or (hasattr(os, "geteuid") and file_stat.st_uid != os.geteuid())
            ):
                raise LilaStoreIntegrityError("Lila backup file must be private and regular")
            while True:
                chunk = os.read(descriptor, 1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                size += len(chunk)
        finally:
            os.close(descriptor)
        return digest.hexdigest(), size

    @classmethod
    def _publish_file_no_replace(
        cls, source: Path, destination: Path
    ) -> None:
        """Atomically publish a private regular file without replacing a target.

        Source and destination are deliberately kept in the same directory so
        the hard link is on one filesystem. Unlike os.replace(), os.link()
        fails with FileExistsError if any writer creates the destination after
        an earlier preflight check. Unsupported hard-link filesystems fail
        closed rather than falling back to a clobbering rename.

        Once a destination may have been published, this method never tries to
        remove it by pathname. A separate lstat/unlink cleanup would introduce
        a TOCTOU window and could delete a competing file. Verification failure
        therefore leaves the path for explicit operator inspection.
        """
        source_stat = source.lstat()
        if not stat.S_ISREG(source_stat.st_mode) or source_stat.st_nlink != 1:
            raise LilaStoreIntegrityError(
                "Lila publication source must be a private regular file"
            )
        identity = (source_stat.st_dev, source_stat.st_ino)
        os.link(source, destination, follow_symlinks=False)
        try:
            published_stat = destination.lstat()
        except OSError as exc:
            raise LilaStorePublicationUncertainError(
                "Lila publication may have created the destination; inspect it before retrying"
            ) from exc
        if (
            not stat.S_ISREG(published_stat.st_mode)
            or (published_stat.st_dev, published_stat.st_ino) != identity
        ):
            raise LilaStorePublicationUncertainError(
                "Lila publication destination changed during verification; inspect it before retrying"
            )

    @staticmethod
    def _fsync_file(path: Path) -> None:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        descriptor = os.open(
            path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        )
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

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

    def _initialize_sync(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory_mode = stat.S_IMODE(self._path.parent.stat().st_mode)
        if directory_mode & 0o077:
            raise RuntimeError("Lila database directory must be private to the service account")
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        if self._path.is_symlink():
            raise RuntimeError("Lila database path must not be a symbolic link")
        descriptor = os.open(self._path, flags, 0o600)
        try:
            file_stat = os.fstat(descriptor)
            if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_nlink != 1:
                raise RuntimeError("Lila database path must be a private regular file")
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
                source_schema_version = version
                if version == 0:
                    connection.execute(
                        """CREATE TABLE lila_messages (
                            owner_key TEXT NOT NULL,
                            conversation_key TEXT NOT NULL,
                            sequence INTEGER NOT NULL CHECK(sequence > 0),
                            role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                            nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                            ciphertext BLOB NOT NULL,
                            turn_metadata_mac BLOB CHECK(turn_metadata_mac IS NULL OR length(turn_metadata_mac) = 32),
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
                elif version not in {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, self._SCHEMA_VERSION}:
                    raise RuntimeError("Unsupported Lila database schema version")
                else:
                    row = connection.execute(
                        "SELECT key_check FROM lila_meta WHERE singleton=1"
                    ).fetchone()
                    if row is None or not hmac.compare_digest(bytes(row[0]), self._key_check()):
                        raise LilaStoreIntegrityError("Lila storage key does not match the database")

                message_columns = {
                    str(row["name"])
                    for row in connection.execute("PRAGMA table_info(lila_messages)").fetchall()
                }
                if "turn_metadata_mac" not in message_columns:
                    connection.execute(
                        "ALTER TABLE lila_messages ADD COLUMN turn_metadata_mac BLOB "
                        "CHECK(turn_metadata_mac IS NULL OR length(turn_metadata_mac) = 32)"
                    )
                message_columns = {
                    str(row["name"])
                    for row in connection.execute("PRAGMA table_info(lila_messages)").fetchall()
                }
                if "integrity_mac" not in message_columns:
                    connection.execute(
                        "ALTER TABLE lila_messages ADD COLUMN integrity_mac BLOB "
                        "CHECK(integrity_mac IS NULL OR length(integrity_mac) = 32)"
                    )
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_conversation_seals (
                        owner_key TEXT NOT NULL CHECK(
                            length(owner_key)=64 AND owner_key NOT GLOB '*[^0-9a-f]*'
                        ),
                        conversation_key TEXT NOT NULL CHECK(
                            length(conversation_key)=64 AND conversation_key NOT GLOB '*[^0-9a-f]*'
                        ),
                        message_count INTEGER NOT NULL CHECK(message_count > 0),
                        last_sequence INTEGER NOT NULL CHECK(last_sequence > 0),
                        last_mac BLOB NOT NULL CHECK(length(last_mac)=32),
                        seal_mac BLOB NOT NULL CHECK(length(seal_mac)=32),
                        PRIMARY KEY(owner_key, conversation_key)
                    ) WITHOUT ROWID"""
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
                # Version 9 adds a persistent semantic index. Profile and source
                # identifiers are owner-bound HMACs; vector values remain encrypted.
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_memory_vectors (
                        owner_key TEXT NOT NULL,
                        memory_key TEXT NOT NULL,
                        profile_key TEXT NOT NULL CHECK(
                            length(profile_key)=64 AND profile_key NOT GLOB '*[^0-9a-f]*'
                        ),
                        source_digest TEXT NOT NULL CHECK(
                            length(source_digest)=64 AND source_digest NOT GLOB '*[^0-9a-f]*'
                        ),
                        nonce BLOB NOT NULL CHECK(length(nonce)=12),
                        ciphertext BLOB NOT NULL,
                        updated_at_ms INTEGER NOT NULL,
                        PRIMARY KEY(owner_key, memory_key, profile_key),
                        FOREIGN KEY(owner_key, memory_key)
                            REFERENCES lila_memories(owner_key, memory_key)
                            ON DELETE CASCADE
                    ) WITHOUT ROWID"""
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_lila_memory_vectors_owner_profile "
                    "ON lila_memory_vectors(owner_key, profile_key, memory_key)"
                )
                # Version 10 stores only HMAC checkpoint/lease keys. The cursor is
                # restartable and profile-scoped; no memory text or vector is copied here.
                connection.execute(
                    """CREATE TABLE IF NOT EXISTS lila_memory_vector_backfills (
                        owner_key TEXT NOT NULL,
                        profile_key TEXT NOT NULL CHECK(
                            length(profile_key)=64 AND profile_key NOT GLOB '*[^0-9a-f]*'
                        ),
                        cursor_memory_key TEXT CHECK(
                            cursor_memory_key IS NULL OR (
                                length(cursor_memory_key)=64
                                AND cursor_memory_key NOT GLOB '*[^0-9a-f]*'
                            )
                        ),
                        lease_digest TEXT CHECK(
                            lease_digest IS NULL OR (
                                length(lease_digest)=64
                                AND lease_digest NOT GLOB '*[^0-9a-f]*'
                            )
                        ),
                        lease_until_ms INTEGER,
                        completed INTEGER NOT NULL CHECK(completed IN (0, 1)),
                        scanned_count INTEGER NOT NULL CHECK(scanned_count >= 0),
                        updated_at_ms INTEGER NOT NULL,
                        PRIMARY KEY(owner_key, profile_key),
                        CHECK(
                            (lease_digest IS NULL AND lease_until_ms IS NULL)
                            OR (lease_digest IS NOT NULL AND lease_until_ms IS NOT NULL)
                        )
                    ) WITHOUT ROWID"""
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
                        identity_revision TEXT CHECK(
                            identity_revision IS NULL OR (
                                length(identity_revision)=64
                                AND identity_revision NOT GLOB '*[^0-9a-f]*'
                            )
                        ),
                        PRIMARY KEY(owner_key, conversation_key, assistant_sequence),
                        FOREIGN KEY(owner_key, conversation_key, assistant_sequence)
                            REFERENCES lila_messages(owner_key, conversation_key, sequence)
                            ON DELETE CASCADE,
                        CHECK(provider_id IS NOT NULL OR model_id IS NOT NULL)
                    ) WITHOUT ROWID"""
                )
                # Version 7 adds non-secret fallback identity/reason to assistant history metadata.
                # Existing rows remain valid with NULL fallback columns.
                metadata_columns = {
                    str(row["name"])
                    for row in connection.execute("PRAGMA table_info(lila_turn_metadata)").fetchall()
                }
                fallback_columns = (
                    (
                        "fallback_from_provider_id",
                        "TEXT CHECK(fallback_from_provider_id IS NULL OR length(fallback_from_provider_id) BETWEEN 1 AND 64)",
                    ),
                    (
                        "fallback_from_model_id",
                        "TEXT CHECK(fallback_from_model_id IS NULL OR length(fallback_from_model_id) BETWEEN 1 AND 256)",
                    ),
                    (
                        "fallback_reason",
                        "TEXT CHECK(fallback_reason IS NULL OR fallback_reason IN ('primary_connection_unavailable', 'primary_provider_unavailable'))",
                    ),
                )
                for column_name, declaration in fallback_columns:
                    if column_name not in metadata_columns:
                        connection.execute(
                            f"ALTER TABLE lila_turn_metadata ADD COLUMN {column_name} {declaration}"
                        )

                # Version 8 adds a non-secret SHA-256 identity revision to each
                # assistant turn. ALTER TABLE is additive; legacy history remains intact.
                metadata_columns = {
                    str(row["name"])
                    for row in connection.execute("PRAGMA table_info(lila_turn_metadata)").fetchall()
                }
                if "identity_revision" not in metadata_columns:
                    connection.execute(
                        """ALTER TABLE lila_turn_metadata ADD COLUMN identity_revision TEXT
                        CHECK(
                            identity_revision IS NULL OR (
                                length(identity_revision)=64
                                AND identity_revision NOT GLOB '*[^0-9a-f]*'
                            )
                        )"""
                    )

                metadata_rows = connection.execute(
                    "SELECT t.owner_key, t.conversation_key, t.assistant_sequence, "
                    "t.provider_id, t.model_id, t.fallback_from_provider_id, "
                    "t.fallback_from_model_id, t.fallback_reason, t.identity_revision, "
                    "m.role AS message_role, m.turn_metadata_mac "
                    "FROM lila_turn_metadata AS t "
                    "JOIN lila_messages AS m ON m.owner_key=t.owner_key "
                    "AND m.conversation_key=t.conversation_key "
                    "AND m.sequence=t.assistant_sequence"
                ).fetchall()
                for metadata_row in metadata_rows:
                    owner_key = str(metadata_row["owner_key"])
                    conversation_key = str(metadata_row["conversation_key"])
                    assistant_sequence = metadata_row["assistant_sequence"]
                    fields = {
                        "provider_id": metadata_row["provider_id"],
                        "model_id": metadata_row["model_id"],
                        "fallback_from_provider_id": metadata_row["fallback_from_provider_id"],
                        "fallback_from_model_id": metadata_row["fallback_from_model_id"],
                        "fallback_reason": metadata_row["fallback_reason"],
                        "identity_revision": metadata_row["identity_revision"],
                    }
                    stored_mac = metadata_row["turn_metadata_mac"]
                    if stored_mac is None:
                        if source_schema_version >= 11:
                            raise LilaStoreIntegrityError(
                                "Stored Lila turn metadata authentication is missing"
                            )
                        stored_mac = self._turn_metadata_mac(
                            owner_key=owner_key,
                            conversation_key=conversation_key,
                            assistant_sequence=assistant_sequence,
                            **fields,
                        )
                        connection.execute(
                            "UPDATE lila_messages SET turn_metadata_mac=? "
                            "WHERE owner_key=? AND conversation_key=? AND sequence=? "
                            "AND turn_metadata_mac IS NULL",
                            (stored_mac, owner_key, conversation_key, assistant_sequence),
                        )
                    self._verify_turn_metadata_row(
                        owner_key=owner_key,
                        conversation_key=conversation_key,
                        assistant_sequence=assistant_sequence,
                        message_role=metadata_row["message_role"],
                        metadata_present=True,
                        message_metadata_mac=stored_mac,
                        **fields,
                    )

                orphaned_metadata_mac = connection.execute(
                    "SELECT 1 FROM lila_messages AS m "
                    "LEFT JOIN lila_turn_metadata AS t ON t.owner_key=m.owner_key "
                    "AND t.conversation_key=m.conversation_key "
                    "AND t.assistant_sequence=m.sequence "
                    "WHERE m.turn_metadata_mac IS NOT NULL "
                    "AND t.assistant_sequence IS NULL LIMIT 1"
                ).fetchone()
                if orphaned_metadata_mac is not None:
                    raise LilaStoreIntegrityError(
                        "Stored Lila turn metadata authentication has no matching record"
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
                if source_schema_version < self._SCHEMA_VERSION:
                    self._backfill_conversation_integrity_sync(connection)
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

    def _conversation_message_mac(
        self,
        *,
        owner_key: str,
        conversation_key: str,
        sequence: int,
        role: str,
        nonce: bytes,
        ciphertext: bytes,
        created_at_ms: int,
        previous_mac: bytes,
    ) -> bytes:
        fields = {
            "owner_key": owner_key,
            "conversation_key": conversation_key,
            "sequence": sequence,
            "role": role,
            "created_at_ms": created_at_ms,
            "nonce_sha256": hashlib.sha256(bytes(nonce)).hexdigest(),
            "ciphertext_sha256": hashlib.sha256(bytes(ciphertext)).hexdigest(),
            "previous_mac": bytes(previous_mac).hex(),
        }
        canonical = json.dumps(
            fields, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("ascii")
        return hmac.new(
            self._index_key,
            b"lila-conversation-message-v1\0" + canonical,
            hashlib.sha256,
        ).digest()

    def _conversation_seal_mac(
        self,
        *,
        owner_key: str,
        conversation_key: str,
        message_count: int,
        last_sequence: int,
        last_mac: bytes,
    ) -> bytes:
        fields = {
            "owner_key": owner_key,
            "conversation_key": conversation_key,
            "message_count": message_count,
            "last_sequence": last_sequence,
            "last_mac": bytes(last_mac).hex(),
        }
        canonical = json.dumps(
            fields, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("ascii")
        return hmac.new(
            self._index_key,
            b"lila-conversation-seal-v1\0" + canonical,
            hashlib.sha256,
        ).digest()

    def _write_conversation_seal(
        self,
        connection: sqlite3.Connection,
        owner_key: str,
        conversation_key: str,
        message_count: int,
        last_sequence: int,
        last_mac: bytes,
    ) -> None:
        seal_mac = self._conversation_seal_mac(
            owner_key=owner_key,
            conversation_key=conversation_key,
            message_count=message_count,
            last_sequence=last_sequence,
            last_mac=last_mac,
        )
        connection.execute(
            "INSERT INTO lila_conversation_seals(owner_key, conversation_key, "
            "message_count, last_sequence, last_mac, seal_mac) VALUES(?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(owner_key, conversation_key) DO UPDATE SET "
            "message_count=excluded.message_count, last_sequence=excluded.last_sequence, "
            "last_mac=excluded.last_mac, seal_mac=excluded.seal_mac",
            (owner_key, conversation_key, message_count, last_sequence, last_mac, seal_mac),
        )

    def _verify_conversation_chain_connection(
        self,
        connection: sqlite3.Connection,
        owner_key: str,
        conversation_key: str,
    ) -> tuple[int, int, bytes]:
        rows = connection.execute(
            "SELECT sequence, role, nonce, ciphertext, created_at_ms, integrity_mac "
            "FROM lila_messages WHERE owner_key=? AND conversation_key=? ORDER BY sequence",
            (owner_key, conversation_key),
        ).fetchall()
        seal = connection.execute(
            "SELECT message_count, last_sequence, last_mac, seal_mac "
            "FROM lila_conversation_seals WHERE owner_key=? AND conversation_key=?",
            (owner_key, conversation_key),
        ).fetchone()
        if not rows:
            if seal is not None:
                raise LilaStoreIntegrityError(
                    "Stored Lila conversation seal has no matching history"
                )
            return 0, 0, bytes(32)
        if seal is None:
            raise LilaStoreIntegrityError(
                "Stored Lila conversation history has no authenticated seal"
            )

        previous_mac = bytes(32)
        count = 0
        last_sequence = 0
        for row in rows:
            sequence = row["sequence"]
            role = row["role"]
            created_at_ms = row["created_at_ms"]
            if (
                type(sequence) is not int
                or sequence <= last_sequence
                or role not in {"user", "assistant"}
                or type(created_at_ms) is not int
                or created_at_ms < 0
            ):
                raise LilaStoreIntegrityError(
                    "Stored Lila conversation history is incomplete or out of order"
                )
            expected_mac = self._conversation_message_mac(
                owner_key=owner_key,
                conversation_key=conversation_key,
                sequence=sequence,
                role=role,
                nonce=row["nonce"],
                ciphertext=row["ciphertext"],
                created_at_ms=created_at_ms,
                previous_mac=previous_mac,
            )
            stored_mac = row["integrity_mac"]
            if (
                not isinstance(stored_mac, (bytes, bytearray, memoryview))
                or len(stored_mac) != hashlib.sha256().digest_size
                or not hmac.compare_digest(bytes(stored_mac), expected_mac)
            ):
                raise LilaStoreIntegrityError(
                    "Stored Lila conversation history failed completeness authentication"
                )
            previous_mac = expected_mac
            count += 1
            last_sequence = sequence

        if (
            type(seal["message_count"]) is not int
            or type(seal["last_sequence"]) is not int
            or seal["message_count"] != count
            or seal["last_sequence"] != last_sequence
            or not isinstance(seal["last_mac"], (bytes, bytearray, memoryview))
            or len(seal["last_mac"]) != hashlib.sha256().digest_size
            or not hmac.compare_digest(bytes(seal["last_mac"]), previous_mac)
        ):
            raise LilaStoreIntegrityError(
                "Stored Lila conversation seal does not match its history"
            )
        expected_seal_mac = self._conversation_seal_mac(
            owner_key=owner_key,
            conversation_key=conversation_key,
            message_count=count,
            last_sequence=last_sequence,
            last_mac=previous_mac,
        )
        if (
            not isinstance(seal["seal_mac"], (bytes, bytearray, memoryview))
            or len(seal["seal_mac"]) != hashlib.sha256().digest_size
            or not hmac.compare_digest(bytes(seal["seal_mac"]), expected_seal_mac)
        ):
            raise LilaStoreIntegrityError("Stored Lila conversation seal failed authentication")
        return last_sequence, count, previous_mac

    def _backfill_conversation_integrity_sync(
        self, connection: sqlite3.Connection
    ) -> None:
        connection.execute("DELETE FROM lila_conversation_seals")
        states: dict[tuple[str, str], tuple[int, int, bytes]] = {}
        rows = connection.execute(
            "SELECT owner_key, conversation_key, sequence, role, nonce, ciphertext, created_at_ms "
            "FROM lila_messages ORDER BY owner_key, conversation_key, sequence"
        ).fetchall()
        for row in rows:
            owner_key = str(row["owner_key"])
            conversation_key = str(row["conversation_key"])
            sequence = row["sequence"]
            role = row["role"]
            created_at_ms = row["created_at_ms"]
            if (
                re.fullmatch(r"[0-9a-f]{64}", owner_key) is None
                or re.fullmatch(r"[0-9a-f]{64}", conversation_key) is None
                or type(sequence) is not int
                or role not in {"user", "assistant"}
                or type(created_at_ms) is not int
                or created_at_ms < 0
            ):
                raise LilaStoreIntegrityError(
                    "Legacy Lila conversation history cannot be authenticated"
                )
            key = (owner_key, conversation_key)
            previous_count, previous_sequence, previous_mac = states.get(
                key, (0, 0, bytes(32))
            )
            if sequence <= previous_sequence:
                raise LilaStoreIntegrityError(
                    "Legacy Lila conversation history is incomplete or out of order"
                )
            integrity_mac = self._conversation_message_mac(
                owner_key=owner_key,
                conversation_key=conversation_key,
                sequence=sequence,
                role=role,
                nonce=row["nonce"],
                ciphertext=row["ciphertext"],
                created_at_ms=created_at_ms,
                previous_mac=previous_mac,
            )
            connection.execute(
                "UPDATE lila_messages SET integrity_mac=? "
                "WHERE owner_key=? AND conversation_key=? AND sequence=?",
                (integrity_mac, owner_key, conversation_key, sequence),
            )
            states[key] = (previous_count + 1, sequence, integrity_mac)

        for (owner_key, conversation_key), (count, last_sequence, last_mac) in states.items():
            self._write_conversation_seal(
                connection, owner_key, conversation_key, count, last_sequence, last_mac
            )

    def _turn_metadata_mac(
        self,
        *,
        owner_key: str,
        conversation_key: str,
        assistant_sequence: int,
        provider_id: str | None,
        model_id: str | None,
        fallback_from_provider_id: str | None,
        fallback_from_model_id: str | None,
        fallback_reason: str | None,
        identity_revision: str | None,
    ) -> bytes:
        fields = {
            "owner_key": owner_key,
            "conversation_key": conversation_key,
            "assistant_sequence": assistant_sequence,
            "provider_id": provider_id,
            "model_id": model_id,
            "fallback_from_provider_id": fallback_from_provider_id,
            "fallback_from_model_id": fallback_from_model_id,
            "fallback_reason": fallback_reason,
            "identity_revision": identity_revision,
        }
        canonical = json.dumps(
            fields, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("ascii")
        return hmac.new(
            self._index_key,
            b"lila-turn-metadata-v1\0" + canonical,
            hashlib.sha256,
        ).digest()

    def _verify_turn_metadata_row(
        self,
        *,
        owner_key: str,
        conversation_key: str,
        assistant_sequence: object,
        message_role: object,
        metadata_present: bool,
        message_metadata_mac: object,
        provider_id: object,
        model_id: object,
        fallback_from_provider_id: object,
        fallback_from_model_id: object,
        fallback_reason: object,
        identity_revision: object,
    ) -> bool:
        if not metadata_present:
            if message_metadata_mac is not None:
                raise LilaStoreIntegrityError(
                    "Stored Lila turn metadata authentication has no matching record"
                )
            return False

        if (
            message_role != "assistant"
            or type(assistant_sequence) is not int
            or assistant_sequence < 1
            or re.fullmatch(r"[0-9a-f]{64}", owner_key) is None
            or re.fullmatch(r"[0-9a-f]{64}", conversation_key) is None
        ):
            raise LilaStoreIntegrityError("Stored Lila turn metadata is invalid")

        for value, maximum in ((provider_id, 64), (model_id, 256)):
            if value is not None and (
                not isinstance(value, str) or not value.strip() or len(value) > maximum
            ):
                raise LilaStoreIntegrityError("Stored Lila turn metadata is invalid")
        if provider_id is None and model_id is None:
            raise LilaStoreIntegrityError("Stored Lila turn metadata is invalid")

        fallback_values = (
            fallback_from_provider_id,
            fallback_from_model_id,
            fallback_reason,
        )
        if any(value is not None for value in fallback_values) and not all(
            value is not None for value in fallback_values
        ):
            raise LilaStoreIntegrityError("Stored Lila turn metadata is invalid")
        if fallback_from_provider_id is not None:
            if (
                provider_id is None
                or model_id is None
                or not isinstance(fallback_from_provider_id, str)
                or not fallback_from_provider_id.strip()
                or len(fallback_from_provider_id) > 64
                or not isinstance(fallback_from_model_id, str)
                or not fallback_from_model_id.strip()
                or len(fallback_from_model_id) > 256
                or fallback_from_provider_id == provider_id
                or fallback_reason not in {
                    "primary_connection_unavailable",
                    "primary_provider_unavailable",
                }
            ):
                raise LilaStoreIntegrityError("Stored Lila turn metadata is invalid")
        if identity_revision is not None and (
            not isinstance(identity_revision, str)
            or re.fullmatch(r"[a-f0-9]{64}", identity_revision) is None
        ):
            raise LilaStoreIntegrityError("Stored Lila turn metadata is invalid")

        expected = self._turn_metadata_mac(
            owner_key=owner_key,
            conversation_key=conversation_key,
            assistant_sequence=assistant_sequence,
            provider_id=provider_id,
            model_id=model_id,
            fallback_from_provider_id=fallback_from_provider_id,
            fallback_from_model_id=fallback_from_model_id,
            fallback_reason=fallback_reason,
            identity_revision=identity_revision,
        )
        if (
            not isinstance(message_metadata_mac, (bytes, bytearray, memoryview))
            or len(message_metadata_mac) != hashlib.sha256().digest_size
            or not hmac.compare_digest(bytes(message_metadata_mac), expected)
        ):
            raise LilaStoreIntegrityError(
                "Stored Lila turn metadata failed authentication"
            )
        return True

    @staticmethod
    def _aad(kind: str, owner_key: str, resource_key: str, suffix: str = "") -> bytes:
        return f"lila:v1:{kind}:{owner_key}:{resource_key}:{suffix}".encode("ascii")

    def _encrypt(self, plaintext: bytes, aad: bytes) -> tuple[bytes, bytes]:
        nonce = os.urandom(self._NONCE_BYTES)
        return nonce, self._cipher.encrypt(nonce, plaintext, aad)

    def _decrypt(self, nonce: bytes, ciphertext: bytes, aad: bytes) -> bytes:
        try:
            return self._cipher.decrypt(bytes(nonce), bytes(ciphertext), aad)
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
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            self._verify_conversation_chain_connection(
                connection, owner_key, conversation_key
            )
            rows = connection.execute(
                "SELECT m.sequence, m.role, m.nonce, m.ciphertext, "
                "m.turn_metadata_mac AS message_metadata_mac, "
                "t.assistant_sequence AS metadata_sequence, t.provider_id, t.model_id, "
                "t.fallback_from_provider_id, t.fallback_from_model_id, "
                "t.fallback_reason, t.identity_revision FROM lila_messages AS m "
                "LEFT JOIN lila_turn_metadata AS t ON "
                "t.owner_key=m.owner_key AND t.conversation_key=m.conversation_key "
                "AND t.assistant_sequence=m.sequence "
                "WHERE m.owner_key=? AND m.conversation_key=? "
                "ORDER BY m.sequence DESC LIMIT ?",
                (owner_key, conversation_key, limit),
            ).fetchall()
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        messages = []
        for row in reversed(rows):
            sequence = int(row["sequence"])
            role = str(row["role"])
            self._verify_turn_metadata_row(
                owner_key=owner_key,
                conversation_key=conversation_key,
                assistant_sequence=sequence,
                message_role=role,
                metadata_present=row["metadata_sequence"] is not None,
                message_metadata_mac=row["message_metadata_mac"],
                provider_id=row["provider_id"],
                model_id=row["model_id"],
                fallback_from_provider_id=row["fallback_from_provider_id"],
                fallback_from_model_id=row["fallback_from_model_id"],
                fallback_reason=row["fallback_reason"],
                identity_revision=row["identity_revision"],
            )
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
            connection.execute("BEGIN")
            self._verify_conversation_chain_connection(
                connection, owner_key, conversation_key
            )
            if before_sequence is None:
                rows = connection.execute(
                    "SELECT m.sequence, m.role, m.nonce, m.ciphertext, m.created_at_ms, "
                    "m.turn_metadata_mac AS message_metadata_mac, "
                    "t.assistant_sequence AS metadata_sequence, t.provider_id, t.model_id, "
                    "t.fallback_from_provider_id, t.fallback_from_model_id, "
                    "t.fallback_reason, t.identity_revision FROM lila_messages AS m "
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
                    "m.turn_metadata_mac AS message_metadata_mac, "
                    "t.assistant_sequence AS metadata_sequence, t.provider_id, t.model_id, "
                    "t.fallback_from_provider_id, t.fallback_from_model_id, "
                    "t.fallback_reason, t.identity_revision FROM lila_messages AS m "
                    "LEFT JOIN lila_turn_metadata AS t ON "
                    "t.owner_key=m.owner_key AND t.conversation_key=m.conversation_key "
                    "AND t.assistant_sequence=m.sequence "
                    "WHERE m.owner_key=? AND m.conversation_key=? AND m.sequence < ? "
                    "ORDER BY m.sequence DESC LIMIT ?",
                    (owner_key, conversation_key, before_sequence, limit + 1),
                ).fetchall()
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

        has_more = len(rows) > limit
        page_rows = rows[:limit]
        messages: list[StoredConversationMessage] = []
        for row in reversed(page_rows):
            sequence = int(row["sequence"])
            role = str(row["role"])
            self._verify_turn_metadata_row(
                owner_key=owner_key,
                conversation_key=conversation_key,
                assistant_sequence=sequence,
                message_role=role,
                metadata_present=row["metadata_sequence"] is not None,
                message_metadata_mac=row["message_metadata_mac"],
                provider_id=row["provider_id"],
                model_id=row["model_id"],
                fallback_from_provider_id=row["fallback_from_provider_id"],
                fallback_from_model_id=row["fallback_from_model_id"],
                fallback_reason=row["fallback_reason"],
                identity_revision=row["identity_revision"],
            )
            plaintext = self._decrypt(
                row["nonce"],
                row["ciphertext"],
                self._aad("message", owner_key, conversation_key, f"{sequence}:{role}"),
            )
            try:
                messages.append(
                    StoredConversationMessage(
                        sequence=sequence,
                        role=role,
                        content=plaintext.decode("utf-8"),
                        created_at_epoch_millis=int(row["created_at_ms"]),
                        provider_id=row["provider_id"],
                        model_id=row["model_id"],
                        fallback_used=row["fallback_from_provider_id"] is not None,
                        fallback_from_provider_id=row["fallback_from_provider_id"],
                        fallback_from_model_id=row["fallback_from_model_id"],
                        fallback_reason=row["fallback_reason"],
                        identity_revision=row["identity_revision"],
                    )
                )
            except Exception:
                raise LilaStoreIntegrityError("Stored Lila data failed validation") from None

        next_cursor = int(page_rows[-1]["sequence"]) if has_more and page_rows else None
        return tuple(messages), next_cursor

    def _idempotency_material(
        self,
        principal_id: str,
        conversation_id: str,
        idempotency_key: str,
        user_message: str,
    ) -> tuple[str, str, str, str]:
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValueError("idempotency_key must be a non-empty string")
        owner_key = self._owner_key(principal_id)
        conversation_key = self._resource_key("conversation", conversation_id, 128)
        request_key = self._resource_key("turn", idempotency_key, 128)
        digest = hmac.new(
            self._index_key,
            b"lila-idempotency-request-v1"
            + bytes((0,))
            + owner_key.encode("ascii")
            + bytes((0,))
            + conversation_key.encode("ascii")
            + bytes((0,))
            + user_message.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return owner_key, conversation_key, request_key, digest

    @staticmethod
    def _annotate_cached_identity_provenance(
        response: CoreTurnResponse,
    ) -> CoreTurnResponse:
        """Classify pre-provenance encrypted replays without inventing identity."""
        if response.identity_provenance is not None:
            return response
        provenance = (
            "canonical"
            if response.agent_id is not None and response.identity_revision is not None
            else "legacy_unattributed"
        )
        return response.model_copy(update={"identity_provenance": provenance})

    async def reserve_idempotent_turn(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        idempotency_key: str,
        user_message: str,
    ) -> CoreTurnResponse | None:
        ConversationMessage(role="user", content=user_message)
        await self.initialize()
        owner_key, conversation_key, request_key, digest = self._idempotency_material(
            principal_id, conversation_id, idempotency_key, user_message
        )
        return await asyncio.to_thread(
            self._reserve_idempotent_turn_sync,
            owner_key,
            conversation_key,
            request_key,
            digest,
            conversation_id,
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
                "SELECT conversation_key, state, response_nonce, response_ciphertext, updated_at_ms "
                "FROM lila_turn_requests WHERE owner_key=? AND request_key=?",
                (owner_key, request_key),
            ).fetchone()
            if row is None or row["conversation_key"] != conversation_key:
                return "not_found", None
            if row["state"] == "pending":
                pending_age_ms = max(
                    0,
                    int(time.time() * 1000) - int(row["updated_at_ms"]),
                )
                if pending_age_ms >= IDEMPOTENT_TURN_UNKNOWN_AFTER_MS:
                    # The upstream outcome may be unknown after process death.
                    # Keep the durable reservation pending so no retry can
                    # trigger a second potentially billable generation.
                    return "outcome_unknown", None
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
        return "completed", self._annotate_cached_identity_provenance(response)

    def _reserve_idempotent_turn_sync(
        self,
        owner_key: str,
        conversation_key: str,
        request_key: str,
        request_digest: str,
        conversation_id: str,
    ) -> CoreTurnResponse | None:
        cached: tuple[bytes, bytes] | None = None
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT conversation_key, request_digest, state, response_nonce, response_ciphertext "
                    "FROM lila_turn_requests WHERE owner_key=? AND request_key=?",
                    (owner_key, request_key),
                ).fetchone()
                if row is None:
                    now = int(time.time() * 1000)
                    connection.execute(
                        "INSERT INTO lila_turn_requests(owner_key, request_key, conversation_key, "
                        "request_digest, state, response_nonce, response_ciphertext, created_at_ms, updated_at_ms) "
                        "VALUES(?, ?, ?, ?, 'pending', NULL, NULL, ?, ?)",
                        (owner_key, request_key, conversation_key, request_digest, now, now),
                    )
                    connection.execute("COMMIT")
                    return None

                if (
                    row["conversation_key"] != conversation_key
                    or not hmac.compare_digest(str(row["request_digest"]), request_digest)
                ):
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
        return self._annotate_cached_identity_provenance(response)

    async def complete_idempotent_turn(
        self,
        *,
        principal_id: str,
        conversation_id: str,
        idempotency_key: str,
        user_message: str,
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
            principal_id, conversation_id, idempotency_key, user_message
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
            request_key,
            digest,
            user,
            assistant,
            nonce,
            ciphertext,
            validated_response.provider_id,
            validated_response.model_id,
            validated_response.identity_revision,
            validated_response.fallback_from_provider_id,
            validated_response.fallback_from_model_id,
            validated_response.fallback_reason,
        )

    def _complete_idempotent_turn_sync(
        self,
        owner_key: str,
        conversation_key: str,
        request_key: str,
        request_digest: str,
        user: ConversationMessage,
        assistant: ConversationMessage,
        response_nonce: bytes,
        response_ciphertext: bytes,
        provider_id: str | None,
        model_id: str | None,
        identity_revision: str | None,
        fallback_from_provider_id: str | None,
        fallback_from_model_id: str | None,
        fallback_reason: str | None,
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

                current, message_count, previous_mac = self._verify_conversation_chain_connection(
                    connection, owner_key, conversation_key
                )
                now = int(time.time() * 1000)
                for offset, message in enumerate((user, assistant), start=1):
                    sequence = current + offset
                    role = message.role
                    message_nonce, message_ciphertext = self._encrypt(
                        message.content.encode("utf-8"),
                        self._aad("message", owner_key, conversation_key, f"{sequence}:{role}"),
                    )
                    integrity_mac = self._conversation_message_mac(
                        owner_key=owner_key,
                        conversation_key=conversation_key,
                        sequence=sequence,
                        role=role,
                        nonce=message_nonce,
                        ciphertext=message_ciphertext,
                        created_at_ms=now,
                        previous_mac=previous_mac,
                    )
                    connection.execute(
                        "INSERT INTO lila_messages(owner_key, conversation_key, sequence, role, nonce, ciphertext, created_at_ms, integrity_mac) "
                        "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                        (owner_key, conversation_key, sequence, role, message_nonce, message_ciphertext, now, integrity_mac),
                    )
                    previous_mac = integrity_mac
                self._insert_turn_metadata(
                    connection,
                    owner_key,
                    conversation_key,
                    current + 2,
                    provider_id,
                    model_id,
                    identity_revision,
                    fallback_from_provider_id,
                    fallback_from_model_id,
                    fallback_reason,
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
                self._write_conversation_seal(
                    connection,
                    owner_key,
                    conversation_key,
                    message_count + 2,
                    current + 2,
                    previous_mac,
                )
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

    def _insert_turn_metadata(
        self,
        connection: sqlite3.Connection,
        owner_key: str,
        conversation_key: str,
        assistant_sequence: int,
        provider_id: str | None,
        model_id: str | None,
        identity_revision: str | None = None,
        fallback_from_provider_id: str | None = None,
        fallback_from_model_id: str | None = None,
        fallback_reason: str | None = None,
    ) -> None:
        fallback_values = (
            fallback_from_provider_id,
            fallback_from_model_id,
            fallback_reason,
        )
        if any(value is not None for value in fallback_values) and not all(
            value is not None for value in fallback_values
        ):
            raise ValueError("fallback history metadata must be stored together")
        if identity_revision is not None and (
            not isinstance(identity_revision, str)
            or not re.fullmatch(r"[a-f0-9]{64}", identity_revision)
        ):
            raise ValueError("identity_revision must be a lowercase SHA-256 digest")
        if identity_revision is not None and provider_id is None and model_id is None:
            raise ValueError("identity_revision requires persisted provider/model metadata")
        if fallback_from_provider_id is not None:
            if provider_id is None or model_id is None:
                raise ValueError("fallback history requires the actual provider and model")
            if fallback_from_provider_id == provider_id:
                raise ValueError("fallback history must identify a different primary provider")
            if fallback_reason not in {
                "primary_connection_unavailable",
                "primary_provider_unavailable",
            }:
                raise ValueError("fallback history reason is invalid")
        if provider_id is None and model_id is None and fallback_from_provider_id is None:
            return
        if provider_id is not None and (
            not isinstance(provider_id, str) or not provider_id.strip() or len(provider_id) > 64
        ):
            raise ValueError("provider_id must be a non-empty identifier within 64 characters")
        if model_id is not None and (
            not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 256
        ):
            raise ValueError("model_id must be a non-empty identifier within 256 characters")
        if fallback_from_provider_id is not None and (
            not isinstance(fallback_from_provider_id, str)
            or not fallback_from_provider_id.strip()
            or len(fallback_from_provider_id) > 64
        ):
            raise ValueError("fallback_from_provider_id is invalid")
        if fallback_from_model_id is not None and (
            not isinstance(fallback_from_model_id, str)
            or not fallback_from_model_id.strip()
            or len(fallback_from_model_id) > 256
        ):
            raise ValueError("fallback_from_model_id is invalid")
        metadata_mac = self._turn_metadata_mac(
            owner_key=owner_key,
            conversation_key=conversation_key,
            assistant_sequence=assistant_sequence,
            provider_id=provider_id,
            model_id=model_id,
            fallback_from_provider_id=fallback_from_provider_id,
            fallback_from_model_id=fallback_from_model_id,
            fallback_reason=fallback_reason,
            identity_revision=identity_revision,
        )
        updated = connection.execute(
            "UPDATE lila_messages SET turn_metadata_mac=? "
            "WHERE owner_key=? AND conversation_key=? AND sequence=? AND role='assistant'",
            (metadata_mac, owner_key, conversation_key, assistant_sequence),
        )
        if updated.rowcount != 1:
            raise LilaStoreIntegrityError(
                "Stored Lila assistant turn is unavailable for metadata authentication"
            )
        connection.execute(
            "INSERT INTO lila_turn_metadata(owner_key, conversation_key, assistant_sequence, "
            "provider_id, model_id, fallback_from_provider_id, fallback_from_model_id, fallback_reason, "
            "identity_revision) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                owner_key,
                conversation_key,
                assistant_sequence,
                provider_id,
                model_id,
                fallback_from_provider_id,
                fallback_from_model_id,
                fallback_reason,
                identity_revision,
            ),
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
        identity_revision: str | None = None,
        fallback_from_provider_id: str | None = None,
        fallback_from_model_id: str | None = None,
        fallback_reason: str | None = None,
    ) -> None:
        user = ConversationMessage(role="user", content=user_message)
        assistant = ConversationMessage(role="assistant", content=assistant_message)
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        conversation_key = self._resource_key("conversation", conversation_id, 128)
        await asyncio.to_thread(
            self._append_turn_sync,
            owner_key,
            conversation_key,
            user,
            assistant,
            provider_id,
            model_id,
            identity_revision,
            fallback_from_provider_id,
            fallback_from_model_id,
            fallback_reason,
        )

    def _append_turn_sync(
        self,
        owner_key: str,
        conversation_key: str,
        user: ConversationMessage,
        assistant: ConversationMessage,
        provider_id: str | None,
        model_id: str | None,
        identity_revision: str | None,
        fallback_from_provider_id: str | None,
        fallback_from_model_id: str | None,
        fallback_reason: str | None,
    ) -> None:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                current, message_count, previous_mac = self._verify_conversation_chain_connection(
                    connection, owner_key, conversation_key
                )
                now = int(time.time() * 1000)
                for offset, message in enumerate((user, assistant), start=1):
                    sequence = current + offset
                    role = message.role
                    nonce, ciphertext = self._encrypt(
                        message.content.encode("utf-8"),
                        self._aad("message", owner_key, conversation_key, f"{sequence}:{role}"),
                    )
                    integrity_mac = self._conversation_message_mac(
                        owner_key=owner_key,
                        conversation_key=conversation_key,
                        sequence=sequence,
                        role=role,
                        nonce=nonce,
                        ciphertext=ciphertext,
                        created_at_ms=now,
                        previous_mac=previous_mac,
                    )
                    connection.execute(
                        "INSERT INTO lila_messages(owner_key, conversation_key, sequence, role, nonce, ciphertext, created_at_ms, integrity_mac) "
                        "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                        (owner_key, conversation_key, sequence, role, nonce, ciphertext, now, integrity_mac),
                    )
                    previous_mac = integrity_mac
                self._insert_turn_metadata(
                    connection,
                    owner_key,
                    conversation_key,
                    current + 2,
                    provider_id,
                    model_id,
                    identity_revision,
                    fallback_from_provider_id,
                    fallback_from_model_id,
                    fallback_reason,
                )
                self._write_conversation_seal(
                    connection,
                    owner_key,
                    conversation_key,
                    message_count + 2,
                    current + 2,
                    previous_mac,
                )
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    @staticmethod
    def _reset_memory_vector_backfills(
        connection: sqlite3.Connection,
        owner_key: str,
        now_epoch_millis: int,
    ) -> None:
        connection.execute(
            """UPDATE lila_memory_vector_backfills
            SET cursor_memory_key=NULL,
                lease_digest=NULL,
                lease_until_ms=NULL,
                completed=0,
                scanned_count=0,
                updated_at_ms=?
            WHERE owner_key=?""",
            (now_epoch_millis, owner_key),
        )

    async def save_memory(self, *, principal_id: str, memory: MemorySnippet) -> None:
        validated = MemorySnippet.model_validate(memory)
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        memory_key = self._resource_key("memory", validated.memory_id, 128)
        # The complete typed record remains inside authenticated ciphertext.
        # The auxiliary HMAC term index contains no plaintext memory metadata.
        payload = validated.model_dump_json().encode("utf-8")
        nonce, ciphertext = self._encrypt(
            payload, self._aad("memory", owner_key, memory_key)
        )
        term_keys = self._term_keys(owner_key, validated.content)
        link_keys = tuple(
            self._resource_key("memory", link.target_memory_id, 128)
            for link in validated.links
        )
        await asyncio.to_thread(
            self._save_memory_sync,
            owner_key,
            memory_key,
            nonce,
            ciphertext,
            term_keys,
            link_keys,
        )

    def _save_memory_sync(
        self,
        owner_key: str,
        memory_key: str,
        nonce: bytes,
        ciphertext: bytes,
        term_keys: tuple[str, ...],
        link_keys: tuple[str, ...] = (),
    ) -> None:
        now = int(time.time() * 1000)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                for target_key in link_keys:
                    target = connection.execute(
                        "SELECT 1 FROM lila_memories WHERE owner_key=? AND memory_key=?",
                        (owner_key, target_key),
                    ).fetchone()
                    if target is None:
                        raise MemoryLinkTargetNotFound(
                            "Memory link target is not available to this owner"
                        )
                connection.execute(
                    """INSERT INTO lila_memories(owner_key, memory_key, nonce, ciphertext, created_at_ms, updated_at_ms)
                    VALUES(?, ?, ?, ?, ?, ?)
                    ON CONFLICT(owner_key, memory_key) DO UPDATE SET
                      nonce=excluded.nonce, ciphertext=excluded.ciphertext, updated_at_ms=excluded.updated_at_ms""",
                    (owner_key, memory_key, nonce, ciphertext, now, now),
                )
                # Content updates invalidate every cached embedding for this memory.
                connection.execute(
                    "DELETE FROM lila_memory_vectors WHERE owner_key=? AND memory_key=?",
                    (owner_key, memory_key),
                )
                connection.execute(
                    "DELETE FROM lila_memory_terms WHERE owner_key=? AND memory_key=?",
                    (owner_key, memory_key),
                )
                indexed_terms = term_keys or ("",)
                connection.executemany(
                    "INSERT INTO lila_memory_terms(owner_key, memory_key, term_key) VALUES(?, ?, ?)",
                    ((owner_key, memory_key, term_key) for term_key in indexed_terms),
                )
                self._reset_memory_vector_backfills(connection, owner_key, now)
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    async def correct_memory(
        self,
        *,
        principal_id: str,
        previous_memory_id: str,
        replacement: MemorySnippet,
    ) -> bool:
        validated = MemorySnippet.model_validate(replacement)
        if validated.status == "superseded":
            raise ValueError("a correction cannot itself be marked superseded")
        if validated.memory_id == previous_memory_id:
            raise ValueError("a correction must use a new memory identifier")
        if not any(
            link.target_memory_id == previous_memory_id
            and link.relation == "supersedes"
            for link in validated.links
        ):
            raise ValueError("a correction must link to the previous memory as superseded")

        await self.initialize()
        owner_key = self._owner_key(principal_id)
        previous_key = self._resource_key("memory", previous_memory_id, 128)
        replacement_key = self._resource_key("memory", validated.memory_id, 128)
        payload = validated.model_dump_json().encode("utf-8")
        replacement_nonce, replacement_ciphertext = self._encrypt(
            payload, self._aad("memory", owner_key, replacement_key)
        )
        term_keys = self._term_keys(owner_key, validated.content)
        link_keys = tuple(
            self._resource_key("memory", link.target_memory_id, 128)
            for link in validated.links
        )
        return await asyncio.to_thread(
            self._correct_memory_sync,
            owner_key,
            previous_key,
            replacement_key,
            replacement_nonce,
            replacement_ciphertext,
            term_keys,
            link_keys,
        )

    def _correct_memory_sync(
        self,
        owner_key: str,
        previous_key: str,
        replacement_key: str,
        replacement_nonce: bytes,
        replacement_ciphertext: bytes,
        term_keys: tuple[str, ...],
        link_keys: tuple[str, ...],
    ) -> bool:
        now = int(time.time() * 1000)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                previous_row = connection.execute(
                    "SELECT nonce, ciphertext FROM lila_memories "
                    "WHERE owner_key=? AND memory_key=?",
                    (owner_key, previous_key),
                ).fetchone()
                if previous_row is None:
                    connection.execute("COMMIT")
                    return False

                previous = self._decode_memory(
                    owner_key,
                    previous_key,
                    previous_row["nonce"],
                    previous_row["ciphertext"],
                )
                if previous.status == "superseded":
                    raise MemoryCorrectionConflict(
                        "The selected memory already has a correction"
                    )

                replacement_row = connection.execute(
                    "SELECT 1 FROM lila_memories WHERE owner_key=? AND memory_key=?",
                    (owner_key, replacement_key),
                ).fetchone()
                if replacement_row is not None:
                    raise MemoryCorrectionConflict(
                        "The replacement memory identifier is already in use"
                    )

                for target_key in link_keys:
                    if target_key == previous_key:
                        continue
                    target = connection.execute(
                        "SELECT 1 FROM lila_memories WHERE owner_key=? AND memory_key=?",
                        (owner_key, target_key),
                    ).fetchone()
                    if target is None:
                        raise MemoryLinkTargetNotFound(
                            "Memory link target is not available to this owner"
                        )

                superseded = previous.model_copy(update={"status": "superseded"})
                previous_payload = superseded.model_dump_json().encode("utf-8")
                previous_nonce, previous_ciphertext = self._encrypt(
                    previous_payload,
                    self._aad("memory", owner_key, previous_key),
                )
                updated = connection.execute(
                    "UPDATE lila_memories SET nonce=?, ciphertext=?, updated_at_ms=? "
                    "WHERE owner_key=? AND memory_key=?",
                    (
                        previous_nonce,
                        previous_ciphertext,
                        now,
                        owner_key,
                        previous_key,
                    ),
                )
                if updated.rowcount != 1:
                    raise RuntimeError("The previous memory changed during correction")

                connection.execute(
                    "DELETE FROM lila_memory_vectors WHERE owner_key=? AND memory_key=?",
                    (owner_key, previous_key),
                )
                connection.execute(
                    """INSERT INTO lila_memories(
                        owner_key, memory_key, nonce, ciphertext, created_at_ms, updated_at_ms
                    ) VALUES(?, ?, ?, ?, ?, ?)""",
                    (
                        owner_key,
                        replacement_key,
                        replacement_nonce,
                        replacement_ciphertext,
                        now,
                        now,
                    ),
                )
                indexed_terms = term_keys or ("",)
                connection.executemany(
                    "INSERT INTO lila_memory_terms(owner_key, memory_key, term_key) VALUES(?, ?, ?)",
                    (
                        (owner_key, replacement_key, term_key)
                        for term_key in indexed_terms
                    ),
                )
                self._reset_memory_vector_backfills(connection, owner_key, now)
                connection.execute("COMMIT")
                return True
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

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
                cursor = connection.execute(
                    "DELETE FROM lila_memories WHERE owner_key=? AND memory_key=?",
                    (owner_key, memory_key),
                )
                if cursor.rowcount > 0:
                    self._reset_memory_vector_backfills(
                        connection, owner_key, time.time_ns() // 1_000_000
                    )
                connection.execute("COMMIT")
                return cursor.rowcount > 0
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    async def get_memory(
        self, *, principal_id: str, memory_id: str
    ) -> StoredMemoryRecord | None:
        """Read one full typed memory record inside the authenticated owner scope."""
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        memory_key = self._resource_key("memory", memory_id, 128)
        return await asyncio.to_thread(
            self._get_memory_sync, owner_key, memory_key
        )

    def _get_memory_sync(
        self, owner_key: str, memory_key: str
    ) -> StoredMemoryRecord | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT nonce, ciphertext, created_at_ms, updated_at_ms "
                "FROM lila_memories WHERE owner_key=? AND memory_key=?",
                (owner_key, memory_key),
            ).fetchone()
        finally:
            connection.close()

        if row is None:
            return None

        memory = self._decode_memory(
            owner_key, memory_key, row["nonce"], row["ciphertext"]
        )
        if self._resource_key("memory", memory.memory_id, 128) != memory_key:
            raise LilaStoreIntegrityError(
                "Stored Lila memory identifier does not match its authenticated index"
            )
        return StoredMemoryRecord(
            memory=memory,
            created_at_epoch_millis=int(row["created_at_ms"]),
            updated_at_epoch_millis=int(row["updated_at_ms"]),
        )

    async def search_relevant_memories(
        self, *, principal_id: str, query: str, limit: int
    ) -> Sequence[MemorySnippet]:
        if not 0 <= limit <= 20:
            raise ValueError("memory limit must be between 0 and 20")
        if limit == 0:
            return ()
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        return await asyncio.to_thread(self._search_memories_sync, owner_key, query, limit)

    async def load_recent_memories(
        self, *, principal_id: str, limit: int
    ) -> Sequence[MemorySnippet]:
        """Load a bounded, decrypted candidate window for semantic ranking.

        The query is always scoped by the authenticated owner's HMAC key. No
        plaintext terms, vectors, or cross-owner rows are read into the window.
        """
        if not 0 <= limit <= self._MAX_SEMANTIC_CANDIDATES:
            raise ValueError("semantic candidate limit is outside the supported bound")
        if limit == 0:
            return ()
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        return await asyncio.to_thread(
            self._load_recent_memories_sync,
            owner_key,
            limit,
        )

    def _load_recent_memories_sync(
        self, owner_key: str, limit: int
    ) -> tuple[MemorySnippet, ...]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT memory_key, nonce, ciphertext FROM lila_memories "
                "WHERE owner_key=? ORDER BY updated_at_ms DESC, memory_key ASC LIMIT ?",
                (owner_key, limit),
            ).fetchall()
        finally:
            connection.close()

        now_epoch_millis = int(time.time() * 1000)
        memories: list[MemorySnippet] = []
        for row in rows:
            memory_key = str(row["memory_key"])
            memory = self._decode_memory(
                owner_key,
                memory_key,
                row["nonce"],
                row["ciphertext"],
            )
            if self._resource_key("memory", memory.memory_id, 128) != memory_key:
                raise LilaStoreIntegrityError(
                    "Stored Lila memory identifier does not match its authenticated index"
                )
            if self._memory_metadata_relevance(
                memory,
                now_epoch_millis=now_epoch_millis,
            ) is None:
                continue
            memories.append(memory)
        return tuple(memories)

    def _embedding_profile_key(
        self,
        owner_key: str,
        provider_id: str,
        model_id: str,
        dimensions: int,
    ) -> str:
        if (
            not isinstance(provider_id, str)
            or not provider_id.strip()
            or len(provider_id) > 128
            or not isinstance(model_id, str)
            or not model_id.strip()
            or len(model_id) > 256
            or isinstance(dimensions, bool)
            or not isinstance(dimensions, int)
            or not 1 <= dimensions <= self._MAX_MEMORY_VECTOR_DIMENSIONS
        ):
            raise ValueError("memory embedding profile is invalid")
        material = (
            provider_id.encode("utf-8")
            + b"\0"
            + model_id.encode("utf-8")
            + b"\0"
            + str(dimensions).encode("ascii")
        )
        return hmac.new(
            self._index_key,
            b"memory-embedding-profile-v1\0"
            + owner_key.encode("ascii")
            + b"\0"
            + material,
            hashlib.sha256,
        ).hexdigest()

    def _memory_vector_source_digest(self, owner_key: str, content: str) -> str:
        return hmac.new(
            self._index_key,
            b"memory-embedding-source-v1\0"
            + owner_key.encode("ascii")
            + b"\0"
            + content.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    @staticmethod
    def _validate_memory_vector(vector: Sequence[float]) -> tuple[float, ...]:
        if (
            isinstance(vector, (str, bytes))
            or not isinstance(vector, Sequence)
            or not 1 <= len(vector) <= SqliteLilaStore._MAX_MEMORY_VECTOR_DIMENSIONS
        ):
            raise ValueError("memory embedding vector dimensions are invalid")
        values: list[float] = []
        for component in vector:
            if isinstance(component, bool) or not isinstance(component, (int, float)):
                raise ValueError("memory embedding vector contains a non-numeric value")
            value = float(component)
            if not math.isfinite(value):
                raise ValueError("memory embedding vector contains a non-finite value")
            values.append(value)
        return tuple(values)

    async def load_memory_vectors(
        self,
        *,
        principal_id: str,
        memories: Sequence[MemorySnippet],
        provider_id: str,
        model_id: str,
        dimensions: int,
    ) -> dict[str, tuple[float, ...]]:
        """Load encrypted vectors matching one owner's exact embedding profile."""
        if isinstance(memories, (str, bytes)) or not isinstance(memories, Sequence):
            raise ValueError("memory vector candidates must be a sequence")
        validated = tuple(MemorySnippet.model_validate(memory) for memory in memories)
        if len(validated) > self._MAX_SEMANTIC_CANDIDATES:
            raise ValueError("memory vector candidate count exceeds the supported bound")
        memory_ids = tuple(memory.memory_id for memory in validated)
        if len(set(memory_ids)) != len(memory_ids):
            raise ValueError("memory vector candidates must have unique identifiers")
        if not validated:
            return {}

        await self.initialize()
        owner_key = self._owner_key(principal_id)
        profile_key = self._embedding_profile_key(
            owner_key, provider_id, model_id, dimensions
        )
        candidates = tuple(
            (
                memory.memory_id,
                self._resource_key("memory", memory.memory_id, 128),
                self._memory_vector_source_digest(owner_key, memory.content),
            )
            for memory in validated
        )
        return await asyncio.to_thread(
            self._load_memory_vectors_sync,
            owner_key,
            profile_key,
            dimensions,
            candidates,
        )

    def _load_memory_vectors_sync(
        self,
        owner_key: str,
        profile_key: str,
        dimensions: int,
        candidates: tuple[tuple[str, str, str], ...],
    ) -> dict[str, tuple[float, ...]]:
        connection = self._connect()
        try:
            vectors: dict[str, tuple[float, ...]] = {}
            for memory_id, memory_key, source_digest in candidates:
                row = connection.execute(
                    "SELECT source_digest, nonce, ciphertext FROM lila_memory_vectors "
                    "WHERE owner_key=? AND memory_key=? AND profile_key=?",
                    (owner_key, memory_key, profile_key),
                ).fetchone()
                if row is None or not hmac.compare_digest(
                    str(row["source_digest"]), source_digest
                ):
                    continue
                plaintext = self._decrypt(
                    row["nonce"],
                    row["ciphertext"],
                    self._aad(
                        "memory_embedding", owner_key, memory_key, profile_key
                    ),
                )
                try:
                    payload = json.loads(plaintext.decode("utf-8"))
                    if (
                        not isinstance(payload, dict)
                        or type(payload.get("schema_version")) is not int
                        or payload["schema_version"] != 1
                        or type(payload.get("dimensions")) is not int
                        or payload["dimensions"] != dimensions
                    ):
                        raise ValueError("invalid vector payload metadata")
                    vector = self._validate_memory_vector(payload.get("vector"))
                    if len(vector) != dimensions:
                        raise ValueError("vector dimension does not match its profile")
                except Exception:
                    raise LilaStoreIntegrityError(
                        "Stored Lila memory vector failed validation"
                    ) from None
                vectors[memory_id] = vector
            return vectors
        finally:
            connection.close()

    async def load_indexed_memory_candidates(
        self,
        *,
        principal_id: str,
        provider_id: str,
        model_id: str,
        dimensions: int,
        limit: int,
        cursor: MemoryVectorCursor | None = None,
    ) -> IndexedMemoryCandidatePage:
        """Load one bounded page of already-indexed memories for this owner/profile.

        This deliberately does not backfill old records. It reads only vectors
        that already exist for the exact provider/model/dimension profile.
        """
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 0 <= limit <= self._MAX_INDEXED_SEMANTIC_CANDIDATES
        ):
            raise ValueError(
                "indexed semantic candidate limit is outside the supported bound"
            )
        if limit == 0:
            return IndexedMemoryCandidatePage(entries=(), next_cursor=None)
        if cursor is not None and not isinstance(cursor, MemoryVectorCursor):
            raise ValueError("indexed semantic cursor is invalid")

        await self.initialize()
        owner_key = self._owner_key(principal_id)
        profile_key = self._embedding_profile_key(
            owner_key, provider_id, model_id, dimensions
        )
        if cursor is not None and not hmac.compare_digest(
            cursor.scope_key, profile_key
        ):
            raise ValueError("indexed semantic cursor does not match owner/profile")
        return await asyncio.to_thread(
            self._load_indexed_memory_candidates_sync,
            owner_key,
            profile_key,
            dimensions,
            limit,
            cursor,
        )

    def _load_indexed_memory_candidates_sync(
        self,
        owner_key: str,
        profile_key: str,
        dimensions: int,
        limit: int,
        cursor: MemoryVectorCursor | None,
    ) -> IndexedMemoryCandidatePage:
        connection = self._connect()
        try:
            select = """SELECT
                    v.memory_key,
                    v.updated_at_ms,
                    v.source_digest,
                    v.nonce AS vector_nonce,
                    v.ciphertext AS vector_ciphertext,
                    m.nonce AS memory_nonce,
                    m.ciphertext AS memory_ciphertext
                FROM lila_memory_vectors AS v
                JOIN lila_memories AS m
                  ON m.owner_key=v.owner_key
                 AND m.memory_key=v.memory_key
                WHERE v.owner_key=? AND v.profile_key=?"""
            parameters: tuple[object, ...] = (owner_key, profile_key)
            if cursor is not None:
                select += (
                    " AND (v.updated_at_ms < ? OR "
                    "(v.updated_at_ms = ? AND v.memory_key > ?))"
                )
                parameters += (
                    cursor.updated_at_epoch_millis,
                    cursor.updated_at_epoch_millis,
                    cursor.resource_key,
                )
            select += " ORDER BY v.updated_at_ms DESC, v.memory_key ASC LIMIT ?"
            parameters += (limit + 1,)
            rows = connection.execute(select, parameters).fetchall()
        finally:
            connection.close()

        has_more = len(rows) > limit
        page_rows = rows[:limit]
        next_cursor = None
        if has_more and page_rows:
            last = page_rows[-1]
            next_cursor = MemoryVectorCursor(
                updated_at_epoch_millis=int(last["updated_at_ms"]),
                resource_key=str(last["memory_key"]),
                scope_key=profile_key,
            )

        now_epoch_millis = time.time_ns() // 1_000_000
        indexed: list[tuple[MemorySnippet, tuple[float, ...]]] = []
        for row in page_rows:
            memory_key = str(row["memory_key"])
            memory = self._decode_memory(
                owner_key,
                memory_key,
                row["memory_nonce"],
                row["memory_ciphertext"],
            )
            if self._resource_key("memory", memory.memory_id, 128) != memory_key:
                raise LilaStoreIntegrityError(
                    "Stored Lila memory identifier does not match its authenticated index"
                )
            if (
                memory.status == "superseded"
                or self._memory_metadata_relevance(
                    memory,
                    now_epoch_millis=now_epoch_millis,
                ) is None
            ):
                continue

            expected_source_digest = self._memory_vector_source_digest(
                owner_key, memory.content
            )
            if not hmac.compare_digest(
                str(row["source_digest"]),
                expected_source_digest,
            ):
                # A stale auxiliary vector must never rank a corrected record.
                continue

            plaintext = self._decrypt(
                row["vector_nonce"],
                row["vector_ciphertext"],
                self._aad(
                    "memory_embedding", owner_key, memory_key, profile_key
                ),
            )
            try:
                payload = json.loads(plaintext.decode("utf-8"))
                if (
                    not isinstance(payload, dict)
                    or type(payload.get("schema_version")) is not int
                    or payload["schema_version"] != 1
                    or type(payload.get("dimensions")) is not int
                    or payload["dimensions"] != dimensions
                ):
                    raise ValueError("invalid vector payload metadata")
                vector = self._validate_memory_vector(payload.get("vector"))
                if len(vector) != dimensions:
                    raise ValueError("vector dimension does not match its profile")
            except Exception:
                raise LilaStoreIntegrityError(
                    "Stored Lila memory vector failed validation"
                ) from None
            indexed.append((memory, vector))
        return IndexedMemoryCandidatePage(
            entries=tuple(indexed),
            next_cursor=next_cursor,
        )

    async def get_memory_vector_backfill_status(
        self,
        *,
        principal_id: str,
        provider_id: str,
        model_id: str,
        dimensions: int,
    ) -> MemoryVectorBackfillStatus:
        """Read only non-sensitive progress for the authenticated owner/profile."""
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        profile_key = self._embedding_profile_key(
            owner_key, provider_id, model_id, dimensions
        )
        return await asyncio.to_thread(
            self._get_memory_vector_backfill_status_sync,
            owner_key,
            profile_key,
        )

    def _get_memory_vector_backfill_status_sync(
        self,
        owner_key: str,
        profile_key: str,
    ) -> MemoryVectorBackfillStatus:
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            checkpoint = connection.execute(
                """SELECT lease_until_ms, completed, scanned_count, updated_at_ms
                FROM lila_memory_vector_backfills
                WHERE owner_key=? AND profile_key=?""",
                (owner_key, profile_key),
            ).fetchone()
            pending_row = connection.execute(
                """SELECT COUNT(*) AS remaining_count
                FROM lila_memories AS m
                WHERE m.owner_key=?
                  AND NOT EXISTS (
                      SELECT 1 FROM lila_memory_vectors AS v
                      WHERE v.owner_key=m.owner_key
                        AND v.memory_key=m.memory_key
                        AND v.profile_key=?
                  )""",
                (owner_key, profile_key),
            ).fetchone()
            remaining = int(pending_row["remaining_count"])
            if checkpoint is None:
                result = MemoryVectorBackfillStatus(
                    state="not_started",
                    remaining_count=remaining,
                )
            else:
                now = time.time_ns() // 1_000_000
                completed = bool(checkpoint["completed"])
                lease_until = checkpoint["lease_until_ms"]
                state = (
                    "complete"
                    if completed
                    else "busy"
                    if lease_until is not None and int(lease_until) > now
                    else "running"
                )
                result = MemoryVectorBackfillStatus(
                    state=state,
                    scanned_count=int(checkpoint["scanned_count"]),
                    remaining_count=0 if completed else remaining,
                    updated_at_epoch_millis=int(checkpoint["updated_at_ms"]),
                )
            connection.execute("COMMIT")
            return result
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    async def claim_memory_vector_backfill_batch(
        self,
        *,
        principal_id: str,
        provider_id: str,
        model_id: str,
        dimensions: int,
        limit: int = 16,
    ) -> MemoryVectorBackfillBatch:
        """Claim one restartable batch of unindexed memories for one owner/profile."""
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= self._MEMORY_VECTOR_BACKFILL_BATCH
        ):
            raise ValueError("memory vector backfill batch is outside the supported bound")
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        profile_key = self._embedding_profile_key(
            owner_key, provider_id, model_id, dimensions
        )
        lease_token = secrets.token_hex(32)
        lease_digest = hmac.new(
            self._index_key,
            b"memory-vector-backfill-lease-v1\0"
            + owner_key.encode("ascii")
            + b"\0"
            + profile_key.encode("ascii")
            + b"\0"
            + lease_token.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        return await asyncio.to_thread(
            self._claim_memory_vector_backfill_batch_sync,
            owner_key,
            profile_key,
            lease_token,
            lease_digest,
            limit,
        )

    def _claim_memory_vector_backfill_batch_sync(
        self,
        owner_key: str,
        profile_key: str,
        lease_token: str,
        lease_digest: str,
        limit: int,
    ) -> MemoryVectorBackfillBatch:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                now = time.time_ns() // 1_000_000
                checkpoint = connection.execute(
                    """SELECT cursor_memory_key, lease_digest,
                              lease_until_ms, completed
                    FROM lila_memory_vector_backfills
                    WHERE owner_key=? AND profile_key=?""",
                    (owner_key, profile_key),
                ).fetchone()
                if checkpoint is None:
                    connection.execute(
                        """INSERT INTO lila_memory_vector_backfills(
                            owner_key, profile_key, cursor_memory_key,
                            lease_digest, lease_until_ms, completed,
                            scanned_count, updated_at_ms
                        ) VALUES(?, ?, NULL, NULL, NULL, 0, 0, ?)""",
                        (owner_key, profile_key, now),
                    )
                    cursor_key = None
                    completed = 0
                    lease_until = None
                    active_lease = None
                else:
                    cursor_key = checkpoint["cursor_memory_key"]
                    completed = int(checkpoint["completed"])
                    lease_until = checkpoint["lease_until_ms"]
                    active_lease = checkpoint["lease_digest"]

                if completed:
                    connection.execute("COMMIT")
                    return MemoryVectorBackfillBatch(state="complete")
                if (
                    active_lease is not None
                    and lease_until is not None
                    and int(lease_until) > now
                ):
                    connection.execute("COMMIT")
                    return MemoryVectorBackfillBatch(state="busy")

                rows = connection.execute(
                    """SELECT m.memory_key, m.nonce, m.ciphertext
                    FROM lila_memories AS m
                    WHERE m.owner_key=?
                      AND (? IS NULL OR m.memory_key > ?)
                      AND NOT EXISTS (
                          SELECT 1 FROM lila_memory_vectors AS v
                          WHERE v.owner_key=m.owner_key
                            AND v.memory_key=m.memory_key
                            AND v.profile_key=?
                      )
                    ORDER BY m.memory_key ASC
                    LIMIT ?""",
                    (owner_key, cursor_key, cursor_key, profile_key, limit + 1),
                ).fetchall()
                if not rows:
                    connection.execute(
                        """UPDATE lila_memory_vector_backfills
                        SET lease_digest=NULL, lease_until_ms=NULL,
                            completed=1, updated_at_ms=?
                        WHERE owner_key=? AND profile_key=?""",
                        (now, owner_key, profile_key),
                    )
                    connection.execute("COMMIT")
                    return MemoryVectorBackfillBatch(state="complete")

                selected = rows[:limit]
                memories: list[MemorySnippet] = []
                for row in selected:
                    memory_key = str(row["memory_key"])
                    memory = self._decode_memory(
                        owner_key, memory_key, row["nonce"], row["ciphertext"]
                    )
                    if self._resource_key("memory", memory.memory_id, 128) != memory_key:
                        raise LilaStoreIntegrityError(
                            "Stored Lila memory identifier does not match its authenticated index"
                        )
                    memories.append(memory)

                next_key = str(selected[-1]["memory_key"])
                has_more = len(rows) > limit
                connection.execute(
                    """UPDATE lila_memory_vector_backfills
                    SET lease_digest=?, lease_until_ms=?, updated_at_ms=?
                    WHERE owner_key=? AND profile_key=?""",
                    (
                        lease_digest,
                        now + self._MEMORY_VECTOR_BACKFILL_LEASE_MS,
                        now,
                        owner_key,
                        profile_key,
                    ),
                )
                connection.execute("COMMIT")
                return MemoryVectorBackfillBatch(
                    state="claimed",
                    lease_token=lease_token,
                    memories=tuple(memories),
                    cursor_memory_key=next_key,
                    has_more=has_more,
                    scanned_count=len(memories),
                )
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    async def complete_memory_vector_backfill_batch(
        self,
        *,
        principal_id: str,
        provider_id: str,
        model_id: str,
        dimensions: int,
        batch: MemoryVectorBackfillBatch,
        embeddings: Sequence[tuple[MemorySnippet, Sequence[float]]],
    ) -> MemoryVectorBackfillResult:
        """Persist one claimed batch, then advance its checkpoint with a lease CAS."""
        if not isinstance(batch, MemoryVectorBackfillBatch) or batch.state != "claimed":
            raise ValueError("memory vector backfill batch is not claimed")
        if isinstance(embeddings, (str, bytes)) or not isinstance(embeddings, Sequence):
            raise ValueError("memory backfill embeddings must be a sequence")
        values = tuple(embeddings)
        if len(values) > batch.scanned_count:
            raise ValueError("memory backfill embeddings exceed the claimed batch")

        claimed_by_id = {memory.memory_id: memory for memory in batch.memories}
        expected_cursor = self._resource_key(
            "memory", batch.memories[-1].memory_id, 128
        )
        if not hmac.compare_digest(expected_cursor, batch.cursor_memory_key):
            raise ValueError("memory backfill cursor does not match the claimed batch")
        normalized: list[tuple[MemorySnippet, tuple[float, ...]]] = []
        seen_ids: set[str] = set()
        for item in values:
            try:
                raw_memory, raw_vector = item
            except (TypeError, ValueError):
                raise ValueError("memory backfill entries must contain a memory and vector") from None
            memory = MemorySnippet.model_validate(raw_memory)
            if memory.memory_id in seen_ids or claimed_by_id.get(memory.memory_id) != memory:
                raise ValueError("memory backfill entry does not match its claimed snapshot")
            seen_ids.add(memory.memory_id)
            vector = self._validate_memory_vector(raw_vector)
            if len(vector) != dimensions:
                raise ValueError("memory backfill vector dimensions do not match its profile")
            normalized.append((memory, vector))

        owner_key = self._owner_key(principal_id)
        profile_key = self._embedding_profile_key(
            owner_key, provider_id, model_id, dimensions
        )
        lease_digest = hmac.new(
            self._index_key,
            b"memory-vector-backfill-lease-v1\0"
            + owner_key.encode("ascii")
            + b"\0"
            + profile_key.encode("ascii")
            + b"\0"
            + batch.lease_token.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        saved_ids: tuple[str, ...] = ()
        if normalized:
            saved_ids = await self.save_memory_vectors(
                principal_id=principal_id,
                embeddings=tuple(normalized),
                provider_id=provider_id,
                model_id=model_id,
            )
        await asyncio.to_thread(
            self._advance_memory_vector_backfill_checkpoint_sync,
            owner_key,
            profile_key,
            lease_digest,
            batch.cursor_memory_key,
            batch.has_more,
            batch.scanned_count,
        )
        return MemoryVectorBackfillResult(
            state="progressed",
            scanned_count=batch.scanned_count,
            embedded_count=len(saved_ids),
            skipped_count=batch.scanned_count - len(saved_ids),
            complete=not batch.has_more,
        )

    def _advance_memory_vector_backfill_checkpoint_sync(
        self,
        owner_key: str,
        profile_key: str,
        lease_digest: str,
        cursor_memory_key: str,
        has_more: bool,
        scanned_count: int,
    ) -> None:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                checkpoint = connection.execute(
                    """SELECT lease_digest FROM lila_memory_vector_backfills
                    WHERE owner_key=? AND profile_key=?""",
                    (owner_key, profile_key),
                ).fetchone()
                if (
                    checkpoint is None
                    or checkpoint["lease_digest"] is None
                    or not hmac.compare_digest(
                        str(checkpoint["lease_digest"]), lease_digest
                    )
                ):
                    raise MemoryVectorBackfillLeaseLost(
                        "Memory vector backfill lease is no longer current"
                    )
                now = time.time_ns() // 1_000_000
                updated = connection.execute(
                    """UPDATE lila_memory_vector_backfills
                    SET cursor_memory_key=?,
                        lease_digest=NULL,
                        lease_until_ms=NULL,
                        completed=?,
                        scanned_count=scanned_count+?,
                        updated_at_ms=?
                    WHERE owner_key=? AND profile_key=? AND lease_digest=?""",
                    (
                        cursor_memory_key,
                        0 if has_more else 1,
                        scanned_count,
                        now,
                        owner_key,
                        profile_key,
                        lease_digest,
                    ),
                )
                if updated.rowcount != 1:
                    raise MemoryVectorBackfillLeaseLost(
                        "Memory vector backfill checkpoint changed before commit"
                    )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    async def save_memory_vectors(
        self,
        *,
        principal_id: str,
        embeddings: Sequence[tuple[MemorySnippet, Sequence[float]]],
        provider_id: str,
        model_id: str,
    ) -> tuple[str, ...]:
        """Persist a bounded batch only while its source memories are unchanged."""
        if isinstance(embeddings, (str, bytes)) or not isinstance(embeddings, Sequence):
            raise ValueError("memory embeddings must be a sequence")
        values = tuple(embeddings)
        if len(values) > self._MAX_SEMANTIC_CANDIDATES:
            raise ValueError("memory embedding batch exceeds the supported bound")
        if not values:
            return ()

        records = []
        seen_ids: set[str] = set()
        dimensions: int | None = None
        owner_key = self._owner_key(principal_id)
        for item in values:
            try:
                raw_memory, raw_vector = item
            except (TypeError, ValueError):
                raise ValueError("memory embedding entries must contain a memory and vector") from None
            memory = MemorySnippet.model_validate(raw_memory)
            if memory.memory_id in seen_ids:
                raise ValueError("memory embedding batch contains duplicate identifiers")
            seen_ids.add(memory.memory_id)
            vector = self._validate_memory_vector(raw_vector)
            if dimensions is None:
                dimensions = len(vector)
            elif len(vector) != dimensions:
                raise ValueError("memory embedding batch has inconsistent dimensions")
            records.append(
                (
                    memory.memory_id,
                    self._resource_key("memory", memory.memory_id, 128),
                    self._memory_vector_source_digest(owner_key, memory.content),
                    vector,
                )
            )

        await self.initialize()
        assert dimensions is not None
        profile_key = self._embedding_profile_key(
            owner_key, provider_id, model_id, dimensions
        )
        return await asyncio.to_thread(
            self._save_memory_vectors_sync,
            owner_key,
            profile_key,
            dimensions,
            tuple(records),
        )

    def _save_memory_vectors_sync(
        self,
        owner_key: str,
        profile_key: str,
        dimensions: int,
        records: tuple[tuple[str, str, str, tuple[float, ...]], ...],
    ) -> tuple[str, ...]:
        connection = self._connect()
        saved: list[str] = []
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                now = time.time_ns() // 1_000_000
                for memory_id, memory_key, source_digest, vector in records:
                    row = connection.execute(
                        "SELECT nonce, ciphertext FROM lila_memories "
                        "WHERE owner_key=? AND memory_key=?",
                        (owner_key, memory_key),
                    ).fetchone()
                    if row is None:
                        continue
                    current = self._decode_memory(
                        owner_key, memory_key, row["nonce"], row["ciphertext"]
                    )
                    if self._resource_key("memory", current.memory_id, 128) != memory_key:
                        raise LilaStoreIntegrityError(
                            "Stored Lila memory identifier does not match its authenticated index"
                        )
                    if (
                        current.status == "superseded"
                        or not hmac.compare_digest(
                            self._memory_vector_source_digest(owner_key, current.content),
                            source_digest,
                        )
                    ):
                        continue

                    payload = json.dumps(
                        {
                            "schema_version": 1,
                            "dimensions": dimensions,
                            "vector": list(vector),
                        },
                        separators=(",", ":"),
                        allow_nan=False,
                    ).encode("utf-8")
                    nonce, ciphertext = self._encrypt(
                        payload,
                        self._aad(
                            "memory_embedding", owner_key, memory_key, profile_key
                        ),
                    )
                    connection.execute(
                        """INSERT INTO lila_memory_vectors(
                            owner_key, memory_key, profile_key, source_digest,
                            nonce, ciphertext, updated_at_ms
                        ) VALUES(?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(owner_key, memory_key, profile_key) DO UPDATE SET
                            source_digest=excluded.source_digest,
                            nonce=excluded.nonce,
                            ciphertext=excluded.ciphertext,
                            updated_at_ms=excluded.updated_at_ms""",
                        (
                            owner_key,
                            memory_key,
                            profile_key,
                            source_digest,
                            nonce,
                            ciphertext,
                            now,
                        ),
                    )
                    saved.append(memory_id)

                    profile_rows = connection.execute(
                        "SELECT profile_key FROM lila_memory_vectors "
                        "WHERE owner_key=? AND memory_key=? "
                        "ORDER BY updated_at_ms DESC, profile_key ASC",
                        (owner_key, memory_key),
                    ).fetchall()
                    if len(profile_rows) > self._MAX_MEMORY_VECTOR_PROFILES:
                        keep = {profile_key}
                        for profile_row in profile_rows:
                            candidate_key = str(profile_row["profile_key"])
                            if candidate_key != profile_key and len(keep) < self._MAX_MEMORY_VECTOR_PROFILES:
                                keep.add(candidate_key)
                        for profile_row in profile_rows:
                            candidate_key = str(profile_row["profile_key"])
                            if candidate_key not in keep:
                                connection.execute(
                                    "DELETE FROM lila_memory_vectors "
                                    "WHERE owner_key=? AND memory_key=? AND profile_key=?",
                                    (owner_key, memory_key, candidate_key),
                                )
                                connection.execute(
                                    "DELETE FROM lila_memory_vector_backfills "
                                    "WHERE owner_key=? AND profile_key=?",
                                    (owner_key, candidate_key),
                                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()
        return tuple(saved)

    @classmethod
    def _memory_metadata_relevance(
        cls, memory: MemorySnippet, *, now_epoch_millis: int
    ) -> float | None:
        """Return a bounded metadata score, or None before a record becomes valid.

        Unknown confidence is neutral rather than zero. Expired records remain
        searchable as history, but rank below records whose validity is current.
        """
        if (
            memory.valid_from_epoch_millis is not None
            and memory.valid_from_epoch_millis > now_epoch_millis
        ):
            return None

        confidence = 0.5 if memory.confidence is None else memory.confidence
        score = (
            0.70 * cls._MEMORY_STATUS_RELEVANCE[memory.status]
            + 0.20 * confidence
            + 0.10 * memory.importance
        )
        if (
            memory.valid_until_epoch_millis is not None
            and memory.valid_until_epoch_millis < now_epoch_millis
        ):
            score *= cls._MEMORY_EXPIRED_VALIDITY_WEIGHT
        return score

    def _search_memories_sync(
        self, owner_key: str, query: str, limit: int
    ) -> tuple[MemorySnippet, ...]:
        query_term_keys = self._term_keys(
            owner_key, query, self._MAX_QUERY_TERMS
        )
        query_term_set = set(query_term_keys)
        connection = self._connect()
        try:
            if not query_term_keys:
                # Preserve empty-query behavior without scanning/decrypting all
                # memories: metadata reranks only the newest bounded result window.
                rows = connection.execute(
                    "SELECT memory_key, nonce, ciphertext, updated_at_ms "
                    "FROM lila_memories WHERE owner_key=? "
                    "ORDER BY updated_at_ms DESC, memory_key ASC LIMIT ?",
                    (owner_key, limit),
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

        ranked: list[tuple[float, int, MemorySnippet]] = []
        now_epoch_millis = int(time.time() * 1000)
        for row in rows:
            memory_key = str(row["memory_key"])
            memory = self._decode_memory(
                owner_key, memory_key, row["nonce"], row["ciphertext"]
            )
            if query_term_keys:
                # Recompute against authenticated plaintext so a stale or
                # modified auxiliary index cannot create false-positive matches.
                memory_term_set = set(
                    self._term_keys(owner_key, memory.content, self._MAX_MEMORY_TERMS)
                )
                overlap = len(query_term_set & memory_term_set)
                if overlap == 0:
                    continue
                lexical_score = overlap / len(query_term_set | memory_term_set)
            else:
                lexical_score = 0.0

            metadata_score = self._memory_metadata_relevance(
                memory, now_epoch_millis=now_epoch_millis
            )
            if metadata_score is None:
                continue
            score = (
                self._MEMORY_LEXICAL_WEIGHT * lexical_score
                + self._MEMORY_METADATA_WEIGHT * metadata_score
            )
            ranked.append((score, int(row["updated_at_ms"]), memory))

        ranked.sort(key=lambda item: (-item[0], -item[1], item[2].memory_id))
        return tuple(item[2] for item in ranked[:limit])

    _MAX_PROVIDERS_PER_OWNER = 20

    @staticmethod
    def _validate_provider_for_storage(provider: dict[str, object]) -> str:
        """Reject malformed provider records before encrypting or persisting them."""
        required = {
            "provider_id", "provider_type", "base_url", "model_id", "api_key",
            "timeout_seconds", "capabilities", "enabled",
        }
        provider_id = provider.get("provider_id")
        if (
            not required.issubset(provider)
            or not isinstance(provider_id, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", provider_id)
            or provider.get("provider_type") not in {"cloud", "local"}
            or not isinstance(provider.get("base_url"), str)
            or not 1 <= len(provider["base_url"]) <= 2048
            or not isinstance(provider.get("model_id"), str)
            or not 1 <= len(provider["model_id"]) <= 256
            or (
                provider.get("api_key") is not None
                and (
                    not isinstance(provider.get("api_key"), str)
                    or len(provider["api_key"]) > 4096
                )
            )
            or not isinstance(provider.get("timeout_seconds"), (int, float))
            or isinstance(provider.get("timeout_seconds"), bool)
            or not 1 <= float(provider["timeout_seconds"]) <= 120
            or provider.get("capabilities") != ["chat"]
            or not isinstance(provider.get("enabled"), bool)
        ):
            raise ValueError("Provider configuration fields are invalid")
        return provider_id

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
                or isinstance(payload.get("timeout_seconds"), bool)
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
        provider_id = self._validate_provider_for_storage(provider)
        provider_key = self._resource_key("provider", provider_id, 64)
        await self.initialize()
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
    ) -> dict[str, str | None]:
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
            result: dict[str, str | None] = {
                "provider_id": provider_id,
                "model_id": model_id,
            }
            fallback_provider_id = payload.get("fallback_provider_id")
            fallback_model_id = payload.get("fallback_model_id")
            if (fallback_provider_id is None) != (fallback_model_id is None):
                raise TypeError("fallback provider and model must be stored together")
            if fallback_provider_id is not None:
                self._validate_model_selection(fallback_provider_id, fallback_model_id)
                if fallback_provider_id == provider_id:
                    raise TypeError("fallback provider must differ from primary provider")
                result["fallback_provider_id"] = fallback_provider_id
                result["fallback_model_id"] = fallback_model_id
            return result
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
        fallback_provider_id: str | None = None,
        fallback_model_id: str | None = None,
    ) -> None:
        """Persist an encrypted owner-scoped primary and optional fallback selection."""
        self._validate_model_selection(provider_id, model_id)
        if (fallback_provider_id is None) != (fallback_model_id is None):
            raise ValueError("fallback provider and model must be configured together")
        if fallback_provider_id is not None:
            self._validate_model_selection(fallback_provider_id, fallback_model_id)
            if fallback_provider_id == provider_id:
                raise ValueError("fallback must use a different provider")
        await self.initialize()
        owner_key = self._owner_key(principal_id)
        conversation_key = self._resource_key("conversation", conversation_id, 128)
        provider_key = self._resource_key("provider", provider_id, 64)
        fallback_provider_key = (
            self._resource_key("provider", fallback_provider_id, 64)
            if fallback_provider_id is not None else None
        )
        selection_payload = {"provider_id": provider_id, "model_id": model_id}
        if fallback_provider_id is not None:
            selection_payload.update({
                "fallback_provider_id": fallback_provider_id,
                "fallback_model_id": fallback_model_id,
            })
        payload = bytearray(
            json.dumps(
                selection_payload,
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
            fallback_provider_key,
            nonce,
            ciphertext,
        )

    def _set_conversation_model_sync(
        self,
        owner_key: str,
        conversation_key: str,
        provider_key: str,
        fallback_provider_key: str | None,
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
                if "chat" not in provider.get("capabilities", []):
                    raise ValueError("Selected provider does not support chat")
                if fallback_provider_key is not None:
                    if fallback_provider_key == provider_key:
                        raise ValueError("fallback must use a different provider")
                    fallback_row = connection.execute(
                        "SELECT nonce, ciphertext FROM lila_providers WHERE owner_key=? AND provider_key=?",
                        (owner_key, fallback_provider_key),
                    ).fetchone()
                    if fallback_row is None:
                        raise ProviderNotFound("Fallback provider not found for owner")
                    fallback_provider = self._decode_provider(
                        owner_key,
                        fallback_provider_key,
                        fallback_row["nonce"],
                        fallback_row["ciphertext"],
                    )
                    if not fallback_provider["enabled"]:
                        raise ProviderDisabled("Fallback provider is disabled")
                    if "chat" not in fallback_provider.get("capabilities", []):
                        raise ValueError("Fallback provider does not support chat")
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
    ) -> dict[str, str | None] | None:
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

