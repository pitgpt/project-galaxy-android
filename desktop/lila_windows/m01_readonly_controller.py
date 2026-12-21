"""Lifecycle controller for the producer-bound M01 read-only Desktop panel.

Commands are called on the UI-dispatch thread. Producer reads run only through
an injected worker submitter. Every panel delivery is posted to the injected UI
dispatcher; the controller never calls the visible sink from a worker.

This module deliberately does not own a Tk root, create a worker pool, perform
network I/O, or expose restore operations. Product composition supplies the
trusted producer/authority pair, worker executor, dispatcher and atomic sink.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Literal, Protocol

from m01_snapshot_binding import (
    BatchSnapshot,
    SnapshotAuthority,
    SnapshotReply,
    SnapshotRequest,
)
from .m01_readiness_view import ReadinessView, unavailable
from .m01_snapshot_wiring import BoundReadinessWiring, SnapshotReadPort


PanelPhase = Literal['CLOSED', 'PENDING', 'RESULT', 'ERROR']
CommandResult = Literal['STARTED', 'COALESCED', 'UNCHANGED', 'CLOSED', 'REJECTED', 'INVALIDATED']


@dataclass(frozen=True, slots=True)
class PanelView:
    """One complete immutable panel snapshot; no paths or transport data."""

    visible: bool
    phase: PanelPhase
    readiness: ReadinessView

    def __post_init__(self):
        if type(self.visible) is not bool:
            raise ValueError('invalid visibility')
        if self.phase not in ('CLOSED', 'PENDING', 'RESULT', 'ERROR'):
            raise ValueError('invalid panel phase')
        if type(self.readiness) is not ReadinessView:
            raise ValueError('invalid readiness view')
        if self.readiness.disposition != 'HOLD' or self.readiness.restore_authorized is not False:
            raise ValueError('unsafe readiness view')
        if self.phase == 'CLOSED' and self.visible:
            raise ValueError('closed panel must be hidden')
        if self.phase != 'CLOSED' and not self.visible:
            raise ValueError('open panel must be visible')


class UiDispatcher(Protocol):
    """FIFO dispatcher. post() must enqueue, never execute inline on caller."""

    def is_dispatch_thread(self) -> bool: ...

    def post(self, callback: Callable[[], None]) -> None: ...


class PanelSink(Protocol):
    """Atomically replace the complete panel view; no merge or reentry."""

    def replace(self, view: PanelView) -> None: ...


WorkerSubmit = Callable[[Callable[[], None]], object]


class _MemorySink:
    """Private bridge used by the existing verifier; never exposed to Desktop."""

    def __init__(self):
        self.view: ReadinessView = unavailable('INVALIDATED')

    def replace(self, view: ReadinessView) -> None:
        self.view = view


class M01ReadOnlyPanelController:
    """Own panel lifecycle while delegating all trust checks to the producer port.

    * open(snapshot) starts the first check; reopening requires a fresh snapshot.
    * refresh() coalesces while a request is in flight.
    * set_snapshot() invalidates the previous request and starts the new one.
    * close()/invalidate() clear candidate rows immediately in the next UI turn.
    * only the UI dispatcher may deliver a PanelView to the visible sink.

    `worker_submit` is normally `executor.submit`. The executor lifecycle remains
    with the caller. A worker performs exactly one `source.read(request)` call.
    """

    def __init__(
        self,
        authority: SnapshotAuthority,
        source: SnapshotReadPort,
        dispatcher: UiDispatcher,
        worker_submit: WorkerSubmit,
        sink: PanelSink,
    ):
        if not callable(getattr(dispatcher, 'is_dispatch_thread', None)) or not callable(
            getattr(dispatcher, 'post', None)
        ):
            raise ValueError('UI dispatcher required')
        if not dispatcher.is_dispatch_thread():
            raise RuntimeError('controller must be created on UI dispatcher thread')
        if type(authority) is not SnapshotAuthority:
            raise ValueError('trusted snapshot authority required')
        if not callable(worker_submit):
            raise ValueError('worker submitter required')
        self._dispatcher = dispatcher
        self._source = source
        self._worker_submit = worker_submit
        self._sink = sink
        self._memory = _MemorySink()
        # Reuse the accepted producer-bound verifier unchanged. Its sink is an
        # in-memory bridge; the actual Desktop sink is reached only via post().
        self._verified = BoundReadinessWiring(authority, source, self._memory)
        self._open = False
        self._snapshot: BatchSnapshot | None = None
        self._active_request: SnapshotRequest | None = None
        self._inflight = False
        self._panel_epoch = 0
        self._operation = 0
        self._view_revision = 0
        self._publish(PanelView(False, 'CLOSED', unavailable('INVALIDATED')))

    def _check_ui(self) -> None:
        if not self._dispatcher.is_dispatch_thread():
            raise RuntimeError('UI command/delivery outside dispatcher')

    def _publish(self, view: PanelView) -> None:
        """Queue a versioned whole-view replacement; obsolete queued views vanish."""
        self._check_ui()
        self._view_revision += 1
        revision = self._view_revision
        epoch = self._panel_epoch

        def deliver() -> None:
            self._check_ui()
            if revision != self._view_revision or epoch != self._panel_epoch:
                return
            self._sink.replace(view)

        self._dispatcher.post(deliver)

    def _view_for(self, readiness: ReadinessView) -> PanelView:
        phase: PanelPhase = 'ERROR' if readiness.status == 'REPORT_UNAVAILABLE' else 'RESULT'
        return PanelView(True, phase, readiness)

    def _start(self) -> CommandResult:
        self._check_ui()
        snapshot = self._snapshot
        if not self._open or snapshot is None:
            return 'CLOSED'
        self._operation += 1
        operation = self._operation
        epoch = self._panel_epoch
        request = self._verified.begin(snapshot)
        self._active_request = request
        if request is None:
            self._inflight = False
            self._publish(self._view_for(self._memory.view))
            return 'REJECTED'
        self._inflight = True
        self._publish(PanelView(True, 'PENDING', unavailable('PENDING')))

        def read_once() -> None:
            try:
                reply = self._source_read(request)
            except Exception:
                reply = None
            # This is the only route from a worker to controller completion.
            self._dispatcher.post(
                lambda: self._complete_on_ui(epoch, operation, request, reply)
            )

        try:
            self._worker_submit(read_once)
        except Exception:
            # Submission failure is reported on the UI dispatcher as NO_REPORT.
            self._dispatcher.post(
                lambda: self._complete_on_ui(epoch, operation, request, None)
            )
        return 'STARTED'

    def _source_read(self, request: SnapshotRequest) -> SnapshotReply | None:
        # Kept as a tiny seam for targeted tests; delegates exactly once.
        return self._source.read(request)

    def _complete_on_ui(
        self,
        epoch: int,
        operation: int,
        request: SnapshotRequest,
        reply: SnapshotReply | None,
    ) -> None:
        self._check_ui()
        if (
            not self._open
            or epoch != self._panel_epoch
            or operation != self._operation
            or not self._inflight
            or self._active_request is not request
        ):
            return
        self._active_request = None
        self._inflight = False
        self._verified.complete(request, reply)
        self._publish(self._view_for(self._memory.view))

    def open(self, snapshot: BatchSnapshot) -> CommandResult:
        """Open the panel and start its first fresh read-only check."""
        self._check_ui()
        if self._open:
            if type(snapshot) is BatchSnapshot and type(self._snapshot) is BatchSnapshot and snapshot.raw == self._snapshot.raw:
                return 'COALESCED' if self._inflight else 'UNCHANGED'
            return self.set_snapshot(snapshot)
        self._panel_epoch += 1
        self._open = True
        self._snapshot = snapshot if type(snapshot) is BatchSnapshot else None
        if self._snapshot is None:
            self._verified.invalidate()
            self._memory.replace(unavailable('MALFORMED'))
            self._publish(self._view_for(self._memory.view))
            return 'REJECTED'
        return self._start()

    def refresh(self) -> CommandResult:
        """Start a fresh check; repeated clicks while pending are coalesced."""
        self._check_ui()
        if not self._open or self._snapshot is None:
            return 'CLOSED'
        if self._inflight:
            return 'COALESCED'
        return self._start()

    def set_snapshot(self, snapshot: BatchSnapshot) -> CommandResult:
        """Switch the active selection; all prior requests become display-stale."""
        self._check_ui()
        if not self._open:
            return 'CLOSED'
        if type(snapshot) is BatchSnapshot and type(self._snapshot) is BatchSnapshot and snapshot.raw == self._snapshot.raw:
            return 'COALESCED' if self._inflight else 'UNCHANGED'
        self._operation += 1
        self._active_request = None
        self._inflight = False
        self._verified.invalidate()
        self._snapshot = snapshot if type(snapshot) is BatchSnapshot else None
        if self._snapshot is None:
            self._memory.replace(unavailable('MALFORMED'))
            self._publish(self._view_for(self._memory.view))
            return 'REJECTED'
        return self._start()

    def invalidate(self) -> CommandResult:
        """Drop trust/selection without cancelling already-started read-only work."""
        self._check_ui()
        self._operation += 1
        self._active_request = None
        self._inflight = False
        self._verified.invalidate()
        if not self._open:
            self._publish(PanelView(False, 'CLOSED', self._memory.view))
            return 'CLOSED'
        self._publish(self._view_for(self._memory.view))
        return 'INVALIDATED'

    def close(self) -> CommandResult:
        """Hide and clear the panel; reopen must provide a new explicit snapshot."""
        self._check_ui()
        if not self._open:
            return 'UNCHANGED'
        self._operation += 1
        self._panel_epoch += 1
        self._open = False
        self._snapshot = None
        self._active_request = None
        self._inflight = False
        self._verified.invalidate()
        self._publish(PanelView(False, 'CLOSED', self._memory.view))
        return 'CLOSED'

    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def is_pending(self) -> bool:
        return self._inflight
