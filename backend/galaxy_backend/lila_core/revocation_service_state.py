"""Durable REF-01 journal state for a service-owned directory outside Core backups."""

import hashlib
import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .revocation_ledger import (
    RevocationCheckpoint, RevocationEntry, RevocationLedger, RevocationScope, RevocationTarget,
    RevocationVerification, verify_revocation_ledger,
)


class RevocationStateError(RuntimeError):
    """The retained authority cannot safely be read or advanced."""


@dataclass(frozen=True)
class RevocationServiceConfiguration:
    directory: Path
    installation_id: str

    def __post_init__(self) -> None:
        if not self.directory.is_absolute() or ".." in self.directory.parts:
            raise ValueError("REF-01 state requires an absolute service directory")
        if not self.installation_id.strip() or len(self.installation_id) > 256:
            raise ValueError("REF-01 requires a valid installation identifier")

    def authority(self, owner: str) -> "RevocationServiceState":
        return RevocationServiceState(self.directory, RevocationScope(installation_id=self.installation_id, owner_id=owner))


class _Intent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    operation_id: UUID
    entries: tuple[RevocationEntry, ...] = Field(min_length=1)
    checkpoint: RevocationCheckpoint


class _ServiceState(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    committed: RevocationCheckpoint
    pending: _Intent | None = None


ProjectRevocation = Callable[[UUID, tuple[RevocationTarget, ...]], None]


@contextmanager
def _exclusive_lock(path: Path) -> Iterator[None]:
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def _publish(path: Path, payload: str) -> None:
    fd, filename = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(filename)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            move = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
            move.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD)
            move.restype = wintypes.BOOL
            replace_existing, write_through = 0x1, 0x8
            if not move(str(temporary), str(path), replace_existing | write_through):
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            os.replace(temporary, path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


class RevocationServiceState:
    """Manage one owner under the installation-wide lock.

    The caller provisions and protects the directory and establishes that it
    survived recovery. Projection callbacks run under the lock and must be
    transactional, monotonic and idempotent on replay. They must not acquire
    this lock again.
    """

    def __init__(self, directory: Path, scope: RevocationScope) -> None:
        if not directory.is_absolute() or not directory.is_dir():
            raise ValueError("Revocation state requires an existing absolute service directory")
        name = hashlib.sha256(scope.model_dump_json().encode("utf-8")).hexdigest()
        self.scope = scope
        self.lock_path = directory / "revocation.lock"
        self.ledger_path = directory / f"{name}.journal.json"
        self.checkpoint_path = directory / f"{name}.checkpoint.json"

    def enroll(
        self, journal: RevocationLedger, *, record_enrollment: Callable[[RevocationCheckpoint], None] | None = None,
    ) -> RevocationCheckpoint:
        """Publish the verified live history supplied by explicit maintenance."""
        with _exclusive_lock(self.lock_path):
            if self.checkpoint_path.exists() or self.ledger_path.exists() or journal.scope != self.scope:
                raise RevocationStateError("Revocation authority is already present or names another owner or installation")
            checkpoint = journal.checkpoint()
            if record_enrollment is not None:
                record_enrollment(checkpoint)
            _publish(self.ledger_path, journal.model_dump_json())
            _publish(self.checkpoint_path, _ServiceState(committed=checkpoint).model_dump_json())
            return checkpoint

    @contextmanager
    def verified(self, *, authority_retained: bool) -> Iterator[RevocationVerification]:
        """Hold the authority lock until the caller finishes its protected operation."""
        if authority_retained is not True:
            yield RevocationVerification("authority_unavailable")
            return
        with ExitStack() as stack:
            try:
                stack.enter_context(_exclusive_lock(self.lock_path))
                state = self._load_state()
                if state.pending is not None:
                    result = RevocationVerification("authority_unavailable")
                else:
                    result = verify_revocation_ledger(
                        self.ledger_path.read_bytes(), state.committed.model_dump_json(),
                        expected_scope=self.scope, authority_retained=True,
                    )
            except (OSError, RevocationStateError):
                result = RevocationVerification("authority_unavailable")
            yield result

    def revoke(
        self, operation_id: UUID, validate_targets: Callable[[], tuple[RevocationTarget, ...]],
        project: ProjectRevocation,
    ) -> RevocationCheckpoint:
        with _exclusive_lock(self.lock_path):
            state = self._load_state()
            journal = self._load_ledger()
            if state.pending is not None or journal.checkpoint() != state.committed:
                raise RevocationStateError("Revocation authority requires reconciliation")
            targets = validate_targets()
            if not targets:
                return state.committed
            entries = tuple(RevocationEntry(sequence=sequence, target=target)
                            for sequence, target in enumerate(targets, state.committed.sequence + 1))
            updated = RevocationLedger(scope=self.scope, entries=journal.entries + entries)
            intent = _Intent(operation_id=operation_id, entries=entries, checkpoint=updated.checkpoint())
            pending = _ServiceState(committed=state.committed, pending=intent)
            _publish(self.checkpoint_path, pending.model_dump_json())
            return self._finish(pending, journal, project)

    def recover(self, project: ProjectRevocation) -> RevocationCheckpoint:
        with _exclusive_lock(self.lock_path):
            return self._finish(self._load_state(), self._load_ledger(), project)

    def _load_state(self) -> _ServiceState:
        try:
            state = _ServiceState.model_validate_json(self.checkpoint_path.read_bytes())
        except (OSError, ValidationError) as error:
            raise RevocationStateError("Cannot read the retained revocation checkpoint") from error
        if state.committed.scope != self.scope:
            raise RevocationStateError("Retained checkpoint belongs to a different owner or installation")
        return state

    def _load_ledger(self) -> RevocationLedger:
        try:
            return RevocationLedger.model_validate_json(self.ledger_path.read_bytes())
        except (OSError, ValidationError) as error:
            raise RevocationStateError("Cannot read the retained revocation journal") from error

    def _finish(self, state: _ServiceState, journal: RevocationLedger, project: ProjectRevocation) -> RevocationCheckpoint:
        intent = state.pending
        if intent is None:
            if journal.checkpoint() != state.committed:
                raise RevocationStateError("Journal and checkpoint disagree without a durable intent")
            return state.committed

        prefix = RevocationLedger(scope=journal.scope, entries=journal.entries[:state.committed.sequence])
        if prefix.checkpoint() != state.committed:
            raise RevocationStateError("Journal prefix differs from the committed checkpoint")
        try:
            updated = RevocationLedger(scope=self.scope, entries=prefix.entries + intent.entries)
        except ValidationError as error:
            raise RevocationStateError("Pending entries do not extend the committed journal") from error
        if updated.checkpoint() != intent.checkpoint or journal not in (prefix, updated):
            raise RevocationStateError("Journal does not match the durable intent")
        if journal == prefix:
            _publish(self.ledger_path, updated.model_dump_json())
        project(intent.operation_id, tuple(entry.target for entry in intent.entries))
        _publish(self.checkpoint_path, _ServiceState(committed=intent.checkpoint).model_dump_json())
        return intent.checkpoint
