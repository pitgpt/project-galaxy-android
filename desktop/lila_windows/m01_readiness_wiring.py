"""Read-only port + atomic sink for M01 Desktop. No actual producer invocation.

The caller owns trusted batch identity, source truth/freshness and invalidation.
The synchronous controller must run on one owner thread; sink must atomically
replace its whole view and must not reenter or throw. No UI toolkit is assumed.
"""
from __future__ import annotations

from dataclasses import dataclass
from threading import current_thread
from typing import Protocol

from .m01_readiness_view import MAX_CANDIDATES, ReadinessView, present, unavailable


@dataclass(frozen=True, eq=False)
class BatchPin:
    """Opaque identity, unique for a selection; never contains paths."""
    candidate_count: int

    def __post_init__(self):
        if type(self.candidate_count) is not int or not 1 <= self.candidate_count <= MAX_CANDIDATES:
            raise ValueError('invalid candidate count')


@dataclass(frozen=True, eq=False)
class ReadRequest:
    batch: BatchPin


@dataclass(frozen=True)
class ReadReply:
    request: ReadRequest
    exit_code: int
    report: bytes


class ReadOnlyPort(Protocol):
    def read(self, request: ReadRequest) -> ReadReply | None:
        """Fresh response bound to exactly this request; never relabel cached data.

        Return None on missing/unconfirmed report. Trusted implementation must
        verify batch identity and source provenance, not simply echo the token.
        """
        ...


class ViewSink(Protocol):
    def replace(self, view: ReadinessView) -> None:
        """Atomic replacement including all candidate rows; no merge or reentry."""
        ...


class ReadinessWiring:
    def __init__(self, source: ReadOnlyPort, sink: ViewSink):
        self._source, self._sink = source, sink
        self._owner = current_thread()
        self._active: ReadRequest | None = None
        self._sink.replace(unavailable())

    def _check_owner(self):
        if current_thread() is not self._owner:
            raise RuntimeError('wrong owner thread')

    def invalidate(self) -> None:
        self._check_owner()
        self._active = None
        self._sink.replace(unavailable('INVALIDATED'))

    def refresh(self, batch: BatchPin) -> None:
        self._check_owner()
        self._active = None
        if type(batch) is not BatchPin:
            self._sink.replace(unavailable('MALFORMED'))
            return
        request = ReadRequest(batch)
        self._active = request
        self._sink.replace(unavailable('PENDING'))
        try:
            reply = self._source.read(request)
        except Exception:
            reply = None
        # An invalidation or nested refresh during read supersedes this result.
        if self._active is not request:
            return
        if reply is None:
            view = unavailable()
        elif type(reply) is not ReadReply or reply.request is not request:
            view = unavailable('STALE')
        else:
            view = present(reply.report, exit_code=reply.exit_code,
                           expected_count=batch.candidate_count)
        self._active = None
        self._sink.replace(view)
