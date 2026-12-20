"""M01 producer-owned, one-shot binding of exact input and output bytes.

Trust domain: installed operator, this producer and its paired local authority.
Transport may substitute/replay data but must not execute arbitrary code in that
trust domain or access its key. No claim about filesystem freshness after read.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import hmac
import json
import secrets
from threading import Lock

import operator_readiness as operator

_VERSION = b'M01-producer-snapshot-v1'
_MAX_SEQ = (1 << 63) - 1
_MAX_REPORT = 65536
_EXIT = {'COMPLETED': operator.EXIT_COMPLETED, 'INPUT_INVALID': operator.EXIT_INPUT,
         'POLICY_REJECTED': operator.EXIT_POLICY, 'REPORT_UNAVAILABLE': operator.EXIT_UNAVAILABLE}


def _frame(*parts: bytes) -> bytes:
    return b''.join(len(p).to_bytes(8, 'big') + p for p in parts)


def _mac(key, domain, *parts):
    return hmac.digest(key, _frame(_VERSION, domain, *parts), 'sha256')


def _seq(value):
    return type(value) is int and 1 <= value <= _MAX_SEQ


def _bytes(value, size):
    return type(value) is bytes and len(value) == size


def _raw(value):
    return type(value) is bytes and 0 < len(value) <= operator.MAX_INPUT_BYTES


def _count(raw):
    if not _raw(raw):
        raise ValueError('invalid snapshot')
    try:
        rows = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError):
        raise ValueError('invalid snapshot') from None
    if type(rows) is not list or not 1 <= len(rows) <= operator.MAX_CANDIDATES:
        raise ValueError('invalid snapshot')
    return len(rows)


def _roots_bytes(roots):
    if (type(roots) is not tuple or not 1 <= len(roots) <= operator.MAX_ROOTS or
            any(type(r) is not str or not 1 <= len(r) <= 4096 for r in roots)):
        raise ValueError('invalid root configuration')
    return json.dumps(roots, ensure_ascii=True, separators=(',', ':')).encode('ascii')


def _pin(key, roots_bytes, raw):
    # Ordered exact bytes, including all descriptors, expected manifest pins,
    # versions and the trusted root-index mapping; no path printed in a view.
    return _mac(key, b'batch', roots_bytes, raw)


def _call_parts(seq, nonce, pin):
    return seq.to_bytes(8, 'big'), nonce, pin


def _request_valid(request):
    return (type(request) is SnapshotRequest and _seq(request.sequence) and
            _bytes(request.nonce, 32) and _bytes(request.batch_pin, 32) and
            _bytes(request.proof, 32) and _raw(request.raw))


@dataclass(frozen=True, slots=True, repr=False)
class SnapshotRequest:
    sequence: int
    nonce: bytes
    batch_pin: bytes
    raw: bytes
    proof: bytes


@dataclass(frozen=True, slots=True, repr=False)
class SnapshotReply:
    sequence: int
    nonce: bytes
    batch_pin: bytes
    exit_code: int
    report: bytes
    proof: bytes


@dataclass(frozen=True, slots=True, repr=False)
class BatchSnapshot:
    """Immutable ordered descriptor bytes; count derived, never supplied by transport."""
    raw: bytes
    candidate_count: int = field(init=False)

    def __post_init__(self):
        object.__setattr__(self, 'candidate_count', _count(self.raw))


class SnapshotAuthority:
    """Trusted consumer capability; never obtain it from the read port."""
    def __init__(self, key, roots_bytes):
        self.__key = key
        self.__roots = roots_bytes
        self.__lock = Lock()
        self.__sequence = 0

    def issue(self, batch: BatchSnapshot) -> SnapshotRequest:
        if type(batch) is not BatchSnapshot:
            raise ValueError('invalid snapshot')
        raw = batch.raw
        if _count(raw) != batch.candidate_count:
            raise ValueError('invalid snapshot')
        with self.__lock:
            if self.__sequence >= _MAX_SEQ:
                raise RuntimeError('snapshot session exhausted')
            self.__sequence += 1
            seq = self.__sequence
        nonce = secrets.token_bytes(32)
        pin = _pin(self.__key, self.__roots, raw)
        proof = _mac(self.__key, b'request', *_call_parts(seq, nonce, pin))
        return SnapshotRequest(seq, nonce, pin, raw, proof)

    def verify(self, request: SnapshotRequest, reply: SnapshotReply) -> bool:
        if not _request_valid(request) or type(reply) is not SnapshotReply:
            return False
        if (not _seq(reply.sequence) or not _bytes(reply.nonce, 32) or
                not _bytes(reply.batch_pin, 32) or not _bytes(reply.proof, 32) or
                type(reply.exit_code) is not int or reply.exit_code not in _EXIT.values() or
                type(reply.report) is not bytes or not 0 < len(reply.report) <= _MAX_REPORT):
            return False
        pin = _pin(self.__key, self.__roots, request.raw)
        parts = _call_parts(request.sequence, request.nonce, pin)
        if (not hmac.compare_digest(request.batch_pin, pin) or
                not hmac.compare_digest(request.proof, _mac(self.__key, b'request', *parts)) or
                reply.sequence != request.sequence or
                not hmac.compare_digest(reply.nonce, request.nonce) or
                not hmac.compare_digest(reply.batch_pin, pin)):
            return False
        expected = _mac(self.__key, b'result', *parts,
                        reply.exit_code.to_bytes(2, 'big'), reply.report)
        return hmac.compare_digest(reply.proof, expected)


class ProducerSnapshotPort:
    """Fixed real M01 producer. No API accepts externally supplied report bytes.

    Authenticated calls are claimed once, before work. Older sequence numbers
    arriving after a newer claim are rejected, not retried. In-flight older work
    may finish; the consumer's active-call check discards its result.
    """
    def __init__(self, key, roots):
        self.__key = key
        self.__roots = roots
        self.__roots_bytes = _roots_bytes(roots)
        self.__lock = Lock()
        self.__claimed = 0

    def read(self, request: SnapshotRequest) -> SnapshotReply | None:
        if not _request_valid(request):
            return None
        seq, nonce, raw = request.sequence, request.nonce, request.raw
        pin = _pin(self.__key, self.__roots_bytes, raw)
        parts = _call_parts(seq, nonce, pin)
        if (not hmac.compare_digest(request.batch_pin, pin) or
                not hmac.compare_digest(request.proof, _mac(self.__key, b'request', *parts))):
            return None
        with self.__lock:
            if seq <= self.__claimed:
                return None
            self.__claimed = seq
        try:
            # This is the same function and serialization as the pinned CLI.
            # No cache, no external result, no second execution on failure.
            result = operator.inspect_allowed(raw, allowed_roots=self.__roots)
            if type(result) is not operator.ReadinessReport or result.restore_authorized is not False:
                return None
            code = _EXIT[result.status]
            report = (json.dumps(asdict(result), ensure_ascii=True,
                                 separators=(',', ':')) + '\n').encode('ascii')
            if not 0 < len(report) <= _MAX_REPORT:
                return None
            proof = _mac(self.__key, b'result', *parts, code.to_bytes(2, 'big'), report)
            return SnapshotReply(seq, nonce, pin, code, report, proof)
        except Exception:
            return None


def open_snapshot_binding(*, allowed_roots: tuple[str, ...]) -> tuple[ProducerSnapshotPort, SnapshotAuthority]:
    """Trusted local composition. New key and sequence space on every opening."""
    roots_bytes = _roots_bytes(allowed_roots)
    key = secrets.token_bytes(32)
    return ProducerSnapshotPort(key, allowed_roots), SnapshotAuthority(key, roots_bytes)
