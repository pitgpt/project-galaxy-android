"""Desktop consumer of the producer-bound M01 snapshot, not the legacy ID port.

All state transitions and sink calls belong to one owner thread. For a real UI,
call begin on owner, read on a worker, complete on owner (no sink reentry/throw).
No scheduling, network, restore, or app.py integration here.
"""
from __future__ import annotations

import json
from threading import current_thread
from typing import Protocol

from m01_snapshot_binding import (BatchSnapshot, SnapshotAuthority, SnapshotReply,
                                  SnapshotRequest)
from .m01_readiness_view import present, unavailable
from .m01_readiness_wiring import ViewSink


class SnapshotReadPort(Protocol):
    def read(self, request: SnapshotRequest) -> SnapshotReply | None: ...


def _pins_match(raw, report):
    """Additional semantic check after signature and existing strict presenter."""
    rows = json.loads(raw.decode('utf-8'))
    result = json.loads(report.decode('utf-8'))['report']['candidates']
    groups = {}
    for descriptor, row in zip(rows, result, strict=True):
        version = descriptor['contract_version']
        group = groups.setdefault(version, len(groups) + 1)
        supported = version == 'M01-report-cli-v1'
        if (row['expected_manifest_sha256'] != descriptor['expected_manifest_sha256'] or
                row['version_group'] != group or row['version_supported'] is not supported or
                row['contract_version'] != (version if supported else None)):
            return False
    return True


class BoundReadinessWiring:
    def __init__(self, authority: SnapshotAuthority, source: SnapshotReadPort, sink: ViewSink):
        if type(authority) is not SnapshotAuthority:
            raise ValueError('trusted authority required')
        self._authority, self._source, self._sink = authority, source, sink
        self._owner = current_thread()
        self._active: SnapshotRequest | None = None
        self._count = 0
        self._sink.replace(unavailable())

    def _check_owner(self):
        if current_thread() is not self._owner:
            raise RuntimeError('wrong owner thread')

    def invalidate(self):
        self._check_owner()
        self._active = None
        self._count = 0
        self._sink.replace(unavailable('INVALIDATED'))

    def begin(self, batch: BatchSnapshot) -> SnapshotRequest | None:
        self._check_owner()
        self._active = None
        self._count = 0
        self._sink.replace(unavailable('PENDING'))
        try:
            request = self._authority.issue(batch)
            count = batch.candidate_count
        except Exception:
            self._sink.replace(unavailable('MALFORMED'))
            return None
        self._active, self._count = request, count
        return request

    def complete(self, request: SnapshotRequest, reply: SnapshotReply | None):
        self._check_owner()
        if request is None or self._active is not request:
            return  # superseded; never touch the newer snapshot
        count = self._count
        self._active, self._count = None, 0  # one completion, even on failure
        if reply is None:
            view = unavailable()
        else:
            try:
                if not self._authority.verify(request, reply):
                    view = unavailable('STALE')
                else:
                    view = present(reply.report, exit_code=reply.exit_code, expected_count=count)
                    if view.status == 'COMPLETED' and not _pins_match(request.raw, reply.report):
                        view = unavailable('MALFORMED')
            except Exception:
                view = unavailable('MALFORMED')
        self._sink.replace(view)

    def refresh(self, batch: BatchSnapshot):
        """Synchronous convenience for tests/non-UI owner; never retry."""
        request = self.begin(batch)
        if request is None:
            return
        try:
            reply = self._source.read(request)
        except Exception:
            reply = None
        self.complete(request, reply)
