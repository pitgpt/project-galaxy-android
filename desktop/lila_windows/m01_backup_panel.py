"""Tk composition for M01. No automatic producer, path discovery or Core calls."""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk


class M01EventDispatcher:
    """Use the application's existing queue; worker never invokes Tk."""

    def __init__(self, events):
        self._events = events
        self._owner = threading.current_thread()
        self._lock = threading.Lock()
        self._stopped = False

    def is_dispatch_thread(self):
        return threading.current_thread() is self._owner

    def post(self, callback):
        with self._lock:
            if not self._stopped:
                self._events.put(("m01_ui", callback))

    def stop(self):
        with self._lock:
            self._stopped = True


def _submit_read(action):
    # Match the existing Desktop's daemon-worker convention. Closing a panel
    # invalidates display, not the physical read; no join on the UI thread.
    threading.Thread(target=action, daemon=True, name="m01-readonly").start()


class _PanelSink:
    def __init__(self, panel, token):
        self._panel, self._token = panel, token

    def replace(self, view):
        self._panel._deliver(self._token, view)


class M01BackupPanel:
    """One visible window and an explicitly supplied trusted local binding.

    All public lifecycle commands belong to the existing Tk UI thread.
    Composition supplies an accepted producer/authority pair and BatchSnapshot;
    it must call set_snapshot on selection change and unbind on trust loss.
    Nothing in this panel obtains a snapshot from chat or Core.
    """

    def __init__(self, root, events):
        self._root = root
        self._dispatcher = M01EventDispatcher(events)
        self._window = None
        self._controller = None
        self._sink_token = None
        self._binding = None
        self._snapshot = None
        self._stopped = False

    def _check_ui(self):
        if not self._dispatcher.is_dispatch_thread():
            raise RuntimeError("M01 command outside UI thread")

    def dispatch(self, callback):
        self._check_ui()
        if self._stopped:
            return
        try:
            callback()
        except Exception:
            # Never render an exception from producer, Tk or transport.
            self._drop_controller()
            self._binding = self._snapshot = None
            self._unavailable()

    def bind(self, authority, source, snapshot=None):
        """Explicit local composition; never derive authority from source."""
        self._check_ui()
        if self._stopped:
            return False
        self.unbind()
        try:
            # Import only upon explicit connection; a bare Desktop can open
            # the unavailable panel without the separately deployed M01 chain.
            from m01_snapshot_binding import (
                BatchSnapshot, ProducerSnapshotPort, SnapshotAuthority,
            )
            from .m01_readonly_controller import M01ReadOnlyPanelController

            if (type(authority) is not SnapshotAuthority or
                    type(source) is not ProducerSnapshotPort or
                    (snapshot is not None and type(snapshot) is not BatchSnapshot)):
                return False
            self._binding = (authority, source, BatchSnapshot, M01ReadOnlyPanelController)
            self._snapshot = snapshot
            self._start_if_ready()
            return True
        except Exception:
            self.unbind()
            return False

    def unbind(self):
        self._check_ui()
        self._drop_controller()
        self._binding = self._snapshot = None
        self._unavailable()

    def set_snapshot(self, snapshot):
        self._check_ui()
        if self._stopped:
            return
        if self._binding is None or type(snapshot) is not self._binding[2]:
            self._snapshot = None
            self._drop_controller()
            self._unavailable()
            return
        if self._snapshot is not None and self._snapshot.raw == snapshot.raw:
            return
        self._snapshot = snapshot
        if self._window is None:
            return
        # Clear synchronously before any queued result can be drawn.
        self._pending()
        try:
            if self._controller is None:
                self._start_if_ready()
            else:
                self._controller.set_snapshot(snapshot)
        except Exception:
            self.unbind()

    def open(self):
        self._check_ui()
        if self._stopped:
            return
        if self._window is not None:
            self._window.lift()
            return
        window = tk.Toplevel(self._root)
        self._window = window
        window.title("M01 — состояние резервных копий")
        window.transient(self._root)
        window.geometry("740x450")
        window.minsize(480, 300)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Destroy>", lambda event: self._destroyed(event, window), add="+")
        content = ttk.Frame(window, padding=12)
        content.pack(fill="both", expand=True)
        self._title = tk.StringVar(master=window)
        self._reason = tk.StringVar(master=window)
        self._scope = tk.StringVar(master=window)
        ttk.Label(content, text="HOLD — восстановление не разрешено",
                  font=("Segoe UI", 12, "bold")).pack(anchor="w")
        ttk.Label(content, textvariable=self._title,
                  font=("Segoe UI", 11, "bold"), wraplength=440).pack(anchor="w", pady=(8, 2))
        ttk.Label(content, textvariable=self._reason, wraplength=440).pack(anchor="w", pady=(0, 8))
        table = ttk.Frame(content)
        table.pack(fill="both", expand=True)
        self._rows = ttk.Treeview(table, columns=("candidate", "status", "detail"), show="headings")
        for name, label, width in (("candidate", "Кандидат", 75), ("status", "Статус", 160),
                                   ("detail", "Причина", 390)):
            self._rows.heading(name, text=label)
            self._rows.column(name, width=width, minwidth=60, stretch=name == "detail")
        vertical = ttk.Scrollbar(table, orient="vertical", command=self._rows.yview)
        horizontal = ttk.Scrollbar(table, orient="horizontal", command=self._rows.xview)
        self._rows.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self._rows.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        ttk.Label(content, textvariable=self._scope, wraplength=440).pack(anchor="w", pady=8)
        actions = ttk.Frame(content)
        actions.pack(fill="x")
        self._refresh = ttk.Button(actions, text="Обновить проверку", command=self.refresh)
        self._refresh.pack(side="left")
        ttk.Button(actions, text="Закрыть", command=self.close).pack(side="right")
        self._unavailable()
        try:
            self._start_if_ready()
        except Exception:
            self.unbind()

    def _start_if_ready(self):
        if self._window is None or self._binding is None or self._snapshot is None:
            self._unavailable()
            return
        if self._controller is not None:
            return
        authority, source, _, controller_type = self._binding
        token = object()
        self._sink_token = token
        self._pending()
        self._controller = controller_type(authority, source, self._dispatcher,
                                           _submit_read, _PanelSink(self, token))
        self._controller.open(self._snapshot)

    def refresh(self):
        self._check_ui()
        if self._window is None or self._controller is None:
            return
        try:
            result = self._controller.refresh()
            if result in ("STARTED", "REJECTED"):
                self._pending()
        except Exception:
            self.unbind()

    def _replace(self, title, reason, scope, rows=(), *, refresh=False):
        if self._window is None:
            return
        # Single UI turn, whole replacement; no update()/nested event loop.
        children = self._rows.get_children()
        if children:
            self._rows.delete(*children)
        self._title.set(title)
        self._reason.set(reason)
        self._scope.set(scope)
        for row in rows:
            self._rows.insert("", "end", values=row)
        self._refresh.configure(state="normal" if refresh else "disabled")

    def _unavailable(self):
        self._replace("Отчёт недоступен", "Доверенный локальный источник или снимок не подключён.",
                      "Проверка не подтверждена.")

    def _pending(self):
        self._replace("Ожидание проверки", "Получение нового отчёта только для чтения.",
                      "Прежние результаты скрыты.")

    def _deliver(self, token, view):
        self._check_ui()
        if token is not self._sink_token or self._window is None or not view.visible:
            return
        if view.phase == "PENDING":
            self._pending()
            return
        readiness = view.readiness
        # The pinned presenter already removes paths, digests and raw errors.
        # Do not expose the original report, snapshot, or arbitrary port data.
        if readiness.disposition != "HOLD" or readiness.restore_authorized is not False:
            self.unbind()
            return
        reason = readiness.message
        if readiness.rejected_candidate is not None:
            reason += f" Кандидат № {readiness.rejected_candidate}."
        rows = tuple((f"{row.number}", row.title, row.message) for row in readiness.candidates)
        self._replace(readiness.title, reason, readiness.scope, rows, refresh=True)

    def _drop_controller(self):
        # Revoke the sink before close; even a queued delivery cannot target a
        # replacement window or a newly attached binding.
        self._sink_token = None
        controller, self._controller = self._controller, None
        if controller is not None:
            controller.close()

    def _destroyed(self, event, window):
        if event.widget is window and self._window is window:
            self._window = None
            self._drop_controller()

    def close(self):
        self._check_ui()
        window, self._window = self._window, None
        self._drop_controller()
        if window is not None:
            try:
                window.destroy()
            except tk.TclError:
                # The parent may already have destroyed this window.
                pass

    def shutdown(self):
        self._check_ui()
        self._stopped = True
        try:
            self.close()
        finally:
            self._binding = self._snapshot = None
            self._dispatcher.stop()
