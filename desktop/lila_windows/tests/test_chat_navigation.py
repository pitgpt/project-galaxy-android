"""Offline navigation tests: real Tk widgets, synthetic Core, deterministic workers."""
from __future__ import annotations

from copy import deepcopy
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch
import uuid

from desktop.lila_windows.app import LilaDesktopApp, _provider_label
from desktop.lila_windows.client import AuthSession, ConnectionSettings, LilaApiError, stable_conversation_id


MAIN = stable_conversation_id("local-owner")
PROVIDER = {"provider_id": "local-test", "provider_type": "local", "model_id": "synthetic-model"}
A_HISTORY = [{"role": "user", "content": "A question"}, {"role": "assistant", "content": "A answer"}]


class FakeCore:
    def __init__(self, history=None, *, local=True):
        self.settings = (ConnectionSettings("http://127.0.0.1:18766") if local else
                         ConnectionSettings("https://core.example", "https://auth.example", "sb_publishable_test"))
        self.session = AuthSession("synthetic-token", "local-owner" if local else "owner-x")
        self.histories = {MAIN: deepcopy(A_HISTORY if history is None else history)}
        self.history_requests = []
        self.turn_requests = []
        self.turn_keys = []
        self.status_requests = []
        self.turn_status = "missing"
        self.model_requests = []
        self.connect_error = None
        self.connect_requests = 0
        self.history_errors = {}
        self.stream_error = None

    def connect_local(self, token):
        self.connect_requests += 1
        if self.connect_error:
            raise self.connect_error

    def get_history(self, conversation_id):
        self.history_requests.append(conversation_id)
        if conversation_id in self.history_errors:
            raise self.history_errors[conversation_id]
        return deepcopy(self.histories.get(conversation_id, []))

    def list_provider_settings(self):
        return []

    def list_local_models(self):
        return [PROVIDER.copy()]

    def select_model(self, conversation_id, provider_id, model_id):
        self.model_requests.append((conversation_id, provider_id, model_id))
        return {"selected": True}

    def get_turn_status(self, conversation_id, key):
        self.status_requests.append((conversation_id, key))
        return self.turn_status

    def get_turn_receipt(self, conversation_id, key):
        status = self.get_turn_status(conversation_id, key)
        if status != "completed":
            return status, None
        answer = next(item["content"] for item in reversed(self.histories[conversation_id])
                      if item["role"] == "assistant")
        return status, {"conversation_id": conversation_id, "text": answer}

    def stream_turn(self, conversation_id, message, key, on_delta, **kwargs):
        self.turn_requests.append((conversation_id, message, kwargs))
        self.turn_keys.append(key)
        if self.stream_error:
            raise self.stream_error
        answer = "B answer" if conversation_id != MAIN else "A new answer"
        on_delta(answer)
        self.histories.setdefault(conversation_id, []).extend([
            {"role": "user", "content": message}, {"role": "assistant", "content": answer},
        ])
        return {"conversation_id": conversation_id, "text": answer}


class ChatNavigationTests(unittest.TestCase):
    def setUp(self):
        # Actual Tk UI; no network, credentials, voice, or background scheduling needed.
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        after_patch = patch.object(self.root, "after")
        after_patch.start()
        self.addCleanup(after_patch.stop)
        self.jobs = []

        class DeferredThread:
            def __init__(thread, *, target, daemon):
                thread.target = target

            def start(thread):
                self.jobs.append(thread.target)

        worker_patch = patch("desktop.lila_windows.app.threading.Thread", DeferredThread)
        worker_patch.start()
        self.addCleanup(worker_patch.stop)
        dark_patch = patch.object(LilaDesktopApp, "_apply_dark_frame")
        dark_patch.start()
        self.addCleanup(dark_patch.stop)
        self.app = LilaDesktopApp(self.root)
        # Explicitly drive the event queue; don't run auto-connect or scheduled callbacks.
        self.core = FakeCore()
        self.app.events.put(("connected", self.core, MAIN, [], {}, self.core.get_history(MAIN)))
        self.app._drain_events()
        self.assertEqual(self.jobs, [])
        self.app.refresh_button.invoke()
        self.run_job()
        self.app.model_choice.set(_provider_label(PROVIDER))
        self.core.history_requests.clear()

    def run_job(self, index=0, *, drain=True):
        self.jobs.pop(index)()
        if drain:
            self.app._drain_events()

    def transcript(self):
        return self.app.transcript.get("1.0", "end-1c")

    def assert_button(self, button, enabled):
        self.assertEqual(str(button.cget("state")), "normal" if enabled else "disabled")

    def new_chat(self):
        self.app.new_chat_button.invoke()
        new_id = self.app.conversation_id
        self.assertNotEqual(new_id, MAIN)
        self.assertEqual(str(uuid.UUID(new_id)), new_id)
        return new_id

    def test_separate_histories_return_and_conversation_only_reset(self):
        app = self.app
        app.message.set("A unsent draft")
        self.assertTrue(app._attach_report(str(uuid.uuid4())))
        self.assertTrue(app._attach_lesson_scope("synthetic-scope"))
        model = app.model_choice.get()
        b = self.new_chat()
        self.assertEqual(app.history, [])
        self.assertEqual(self.transcript(), "")
        self.assertEqual(app.message.get(), "")
        self.assertIsNone(app.report_review_id)
        self.assertIsNone(app.lesson_scope)
        self.assertEqual(app.last_answer, "")
        self.assertIs(app.client, self.core)
        self.assertEqual(app.model_choice.get(), model)
        self.assert_button(app.send_button, False)
        self.run_job()
        self.assertEqual(self.core.history_requests, [b])
        self.assert_button(app.send_button, True)
        app.message.set("B question")
        app._send()
        self.run_job()
        self.assertEqual(self.core.turn_requests, [(b, "B question", {
            "model_id": PROVIDER["model_id"], "report_review_id": None, "lesson_scope": None,
        })])
        self.assertIn("B answer", self.transcript())
        self.assertNotIn("A answer", self.transcript())
        app.message.set("B unsent draft")
        app.main_chat_button.invoke()
        self.assertEqual(app.conversation_id, MAIN)
        self.assertEqual(app.message.get(), "")
        self.run_job()
        self.assertEqual(app.history, A_HISTORY)
        self.assertEqual(self.core.histories[MAIN], A_HISTORY)
        self.assertEqual(len(self.core.histories[b]), 2)
        self.assertNotIn("B answer", self.transcript())
        self.assertEqual(app.model_choice.get(), model)
        app._send()  # no draft from B
        self.assertEqual(len(self.core.turn_requests), 1)

    def test_late_success_and_error_after_fast_return(self):
        for failure in (False, True):
            with self.subTest(failure=failure):
                b = self.new_chat()
                if failure:
                    self.core.history_errors[b] = LilaApiError(500, "stale B error")
                self.app.main_chat_button.invoke()
                self.run_job(1)  # A completes first
                status = self.app.status.get()
                self.run_job(0)  # B result arrives late
                self.assertEqual(self.app.conversation_id, MAIN)
                self.assertEqual(self.app.history, A_HISTORY)
                self.assertIn("A answer", self.transcript())
                self.assertEqual(self.app.status.get(), status)
                self.assert_button(self.app.send_button, True)

    def test_late_same_id_result_rejected_by_generation(self):
        self.new_chat()
        self.app.main_chat_button.invoke()  # first A request
        self.new_chat()
        self.app.main_chat_button.invoke()  # second A request, same client and ID
        self.run_job(1, drain=False)  # queue old A result
        latest = [{"role": "assistant", "content": "latest A"}]
        self.core.histories[MAIN] = latest
        self.run_job(2, drain=False)  # queue second A result
        # Explicitly reorder delivery: newest A, then oldest A.
        old = self.app.events.get_nowait()
        new = self.app.events.get_nowait()
        self.app.events.put(new)
        self.app.events.put(old)
        self.app._drain_events()
        self.assertEqual(self.app.history, latest)
        self.assertIn("latest A", self.transcript())
        self.run_job()
        self.run_job()
        self.assertEqual(self.app.history, latest)

    def test_reconnect_same_address_and_local_owner_falls_back_to_main(self):
        app = self.app
        b = self.new_chat()
        app.main_chat_button.invoke()  # old main load also still pending
        old_core = self.core
        old_core.history_errors[b] = LilaApiError(500, "stale B error during reconnect")
        replacement_history = [{"role": "assistant", "content": "replacement owner history"}]
        replacement = FakeCore(replacement_history)
        self.assertEqual(old_core.session, replacement.session)
        self.assertEqual(old_core.settings, replacement.settings)
        # Same address and same local-owner label/token are not evidence of identity.
        app.message.set("old owner draft")
        app.local_token.set("synthetic-token")
        with patch("desktop.lila_windows.app.LilaClient", return_value=replacement):
            app._connect()
            self.assertTrue(app.operation_busy)
            self.run_job(0)  # old B error while connecting
            self.assertTrue(app.operation_busy)
            self.assert_button(app.send_button, False)
            self.run_job(1)  # new connection completes before old A
        status = app.status.get()
        self.run_job(0)  # old A returns with same conversation ID
        self.assertIs(app.client, replacement)
        self.assertEqual(app.main_conversation_id, MAIN)
        self.assertEqual(app.conversation_id, MAIN)
        self.assertEqual(app.history, replacement_history)
        self.assertEqual(app.message.get(), "")
        self.assertNotIn("A answer", self.transcript())
        self.assertEqual(app.status.get(), status)
        self.assertEqual(replacement.history_requests, [MAIN])
        self.assertNotIn(b, replacement.history_requests)

    def test_reconnect_from_new_chat_does_not_restore_unverified_id(self):
        b = self.new_chat()
        self.run_job()
        self.app.message.set("old draft")
        self.assertTrue(self.app._attach_lesson_scope("old-scope"))
        replacement = FakeCore()
        self.app.local_token.set("synthetic-token")
        with patch("desktop.lila_windows.app.LilaClient", return_value=replacement):
            self.app._connect()
            self.run_job()
        # Reconnect restores history without automatically discovering providers.
        self.assertEqual(self.jobs, [])
        self.assertEqual(self.app.conversation_id, MAIN)
        self.assertEqual(replacement.history_requests, [MAIN])
        self.assertNotIn(b, replacement.history_requests)
        self.assertEqual(self.app.message.get(), "")
        self.assertIsNone(self.app.lesson_scope)

    def test_navigation_blocked_while_streaming_and_unresolved_retry(self):
        b = self.new_chat()
        self.run_job()
        self.app.message.set("B question")
        self.app._send()
        self.assertTrue(self.app.operation_busy)
        for button in (self.app.new_chat_button, self.app.main_chat_button):
            self.assert_button(button, False)
            button.invoke()
        # Direct callbacks must have the same guards as disabled buttons.
        self.app._new_chat()
        self.app._main_chat()
        self.assertEqual(self.app.conversation_id, b)
        self.assertEqual(len(self.jobs), 1)
        self.run_job()
        self.assert_button(self.app.new_chat_button, True)
        self.assert_button(self.app.main_chat_button, True)
        self.app.message.set("B failed turn")
        self.core.stream_error = LilaApiError(None, "synthetic failure")
        self.app._send()
        with patch("desktop.lila_windows.app.messagebox.showerror"):
            self.run_job()
        self.assertFalse(self.app.operation_busy)
        self.assertIsNotNone(self.app.pending)
        self.assert_button(self.app.new_chat_button, False)
        self.assert_button(self.app.main_chat_button, False)
        self.app._main_chat()
        self.assertEqual(self.app.conversation_id, b)

    def test_clear_screen_keeps_id_and_saved_history(self):
        self.app._clear_screen()
        self.assertTrue(self.app.history_hidden)
        self.assertEqual(self.app.conversation_id, MAIN)
        self.assertEqual(self.app.history, A_HISTORY)
        self.assertEqual(self.transcript(), "")
        self.app._show_history()
        self.assertIn("A answer", self.transcript())
        self.assertEqual(self.core.history_requests, [])
        self.assertEqual(self.core.histories[MAIN], A_HISTORY)

    def test_current_history_error_blocks_send_and_main_can_retry(self):
        self.new_chat()
        self.run_job()
        self.core.history_errors[MAIN] = LilaApiError(500, "current error")
        self.app.main_chat_button.invoke()
        self.run_job()
        self.assertIn("current error", self.app.status.get())
        self.assert_button(self.app.send_button, False)
        self.assert_button(self.app.main_chat_button, True)
        self.app.message.set("do not send")
        self.app._send()
        self.assertEqual(self.core.turn_requests, [])
        del self.core.history_errors[MAIN]
        self.app.main_chat_button.invoke()
        self.run_job()
        self.assertEqual(self.app.history, A_HISTORY)
        self.assert_button(self.app.send_button, True)

    def test_new_id_404_means_empty_but_other_errors_do_not(self):
        b = self.new_chat()
        self.core.history_errors[b] = LilaApiError(404, "not created")
        self.run_job()
        self.assertEqual(self.app.history, [])
        self.assert_button(self.app.send_button, True)
        c = self.new_chat()
        self.assertNotEqual(b, c)
        self.core.history_errors[c] = LilaApiError(403, "not authorized")
        self.run_job()
        self.assert_button(self.app.send_button, False)
        self.assertIn("not authorized", self.app.status.get())

    def test_remote_explicit_model_preserved_at_first_turn_after_switch(self):
        core = FakeCore(local=False)
        self.app.events.put(("connected", core, MAIN, [PROVIDER], {
            "selected": True, "provider_id": PROVIDER["provider_id"], "model_id": PROVIDER["model_id"],
        }, A_HISTORY))
        self.app._drain_events()
        b = self.new_chat()
        self.run_job()
        self.assertEqual(core.model_requests, [])  # no writes from a history worker
        self.app.message.set("B question")
        self.app._send()
        self.run_job()
        self.assertEqual(core.model_requests, [(b, PROVIDER["provider_id"], PROVIDER["model_id"])])
        self.assertEqual(core.turn_requests[0][0], b)
        self.assertIsNone(core.turn_requests[0][2]["model_id"])
        self.app.main_chat_button.invoke()
        self.run_job()
        self.assertEqual(self.app.model_choice.get(), _provider_label(PROVIDER))
        self.app.message.set("A next")
        self.app._send()
        self.run_job()
        self.assertEqual(core.model_requests[-1], (MAIN, PROVIDER["provider_id"], PROVIDER["model_id"]))


    def fail_turn(self):
        self.core.stream_error = LilaApiError(None, "synthetic stream failure")
        self.app.message.set("retry me")
        self.app._send()
        with patch("desktop.lila_windows.app.messagebox.showerror"):
            self.run_job()
        self.assertIsNotNone(self.app.pending)
        self.assertFalse(self.app.operation_busy)
        self.assert_button(self.app.retry_button, True)
        return self.app.pending

    def test_retry_preserves_remote_model_chat_and_key_and_rejects_open_picker(self):
        app = self.app
        core = self.core = FakeCore(local=False)
        alternative = dict(PROVIDER, model_id="other-model")
        app.events.put(("connected", core, MAIN, [PROVIDER, alternative], {
            "selected": True, "provider_id": PROVIDER["provider_id"], "model_id": PROVIDER["model_id"],
        }, A_HISTORY))
        app._drain_events()
        b = self.new_chat()
        self.run_job()
        app._choose_model()  # Open before the turn, then exercise the actual Apply callback.
        picker = next(w for w in self.root.winfo_children()
                      if isinstance(w, tk.Toplevel) and w.title() == "Провайдер и модель")

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        radio = next(w for w in descendants(picker) if isinstance(w, tk.Radiobutton)
                     and w.cget("value") == _provider_label(alternative))
        apply = next(w for w in descendants(picker) if isinstance(w, ttk.Button)
                     and w.cget("text") == "Выбрать")
        radio.invoke()
        pending = self.fail_turn()
        self.assert_button(app.model_picker, False)
        self.assert_button(app.refresh_button, False)
        apply.invoke()
        self.assertFalse(picker.winfo_exists())
        app._choose_model()
        app._select_model()
        app._load_catalog()
        self.assertEqual(self.jobs, [])
        self.assertEqual(app.model_choice.get(), _provider_label(PROVIDER))
        self.assertIs(app.pending, pending)
        self.assertEqual(core.model_requests, [(b, PROVIDER["provider_id"], PROVIDER["model_id"])])
        core.stream_error = None
        app.retry_button.invoke()
        self.run_job()
        self.assertEqual(core.status_requests, [(b, pending[1])])
        self.assertEqual(core.turn_keys, [pending[1]])
        self.assertEqual(core.model_requests, [(b, PROVIDER["provider_id"], PROVIDER["model_id"])])
        self.assertEqual(app.model_choice.get(), _provider_label(PROVIDER))
        self.assertIs(app.pending, pending)
        self.assertIn("Исход неизвестен", app.status.get())
        self.assert_button(app.retry_button, True)
        core.turn_status = "completed"
        core.histories[b] = [{"role": "user", "content": "retry me"},
                             {"role": "assistant", "content": "already saved"}]
        app.retry_button.invoke()
        self.run_job()
        self.assertEqual(core.status_requests, [(b, pending[1])] * 2)
        self.assertEqual(core.turn_keys, [pending[1]])
        self.assertEqual(core.model_requests, [(b, PROVIDER["provider_id"], PROVIDER["model_id"])])
        self.assertIsNone(app.pending)
        self.assert_button(app.model_picker, True)
        app.main_chat_button.invoke()
        self.run_job()
        self.assertEqual(app.history, A_HISTORY)
        self.assertEqual(app.model_choice.get(), _provider_label(PROVIDER))

    def test_retry_local_status_pending_then_completed_does_not_resend(self):
        b = self.new_chat()
        self.run_job()
        pending = self.fail_turn()
        self.core.turn_status = "pending"
        self.app.retry_button.invoke()
        self.run_job()
        self.assertIs(self.app.pending, pending)
        self.assert_button(self.app.model_picker, False)
        self.assertEqual(self.core.turn_keys, [pending[1]])
        self.core.turn_status = "completed"
        self.core.histories[b] = [{"role": "user", "content": "retry me"},
                                  {"role": "assistant", "content": "already saved"}]
        self.app.retry_button.invoke()
        self.run_job()
        self.assertEqual(self.core.status_requests, [(b, pending[1])] * 2)
        self.assertEqual(self.core.turn_keys, [pending[1]])
        self.assertEqual(self.core.turn_requests[0][2]["model_id"], PROVIDER["model_id"])
        self.assertEqual(self.app.history, self.core.histories[b])
        self.assertIsNone(self.app.pending)
        self.assert_button(self.app.model_picker, True)

    def test_check_remote_existing_chat_does_not_change_explicit_model(self):
        core = self.core = FakeCore(local=False)
        self.app.events.put(("connected", core, MAIN, [PROVIDER], {
            "selected": True, "provider_id": PROVIDER["provider_id"], "model_id": PROVIDER["model_id"],
        }, A_HISTORY))
        self.app._drain_events()
        pending = self.fail_turn()
        self.assertEqual(core.model_requests, [])  # No extra model write on normal first send.
        core.stream_error = None
        self.app.retry_button.invoke()
        self.run_job()
        self.assertEqual(core.status_requests, [(MAIN, pending[1])])
        self.assertEqual(core.turn_keys, [pending[1]])
        self.assertEqual(core.model_requests, [])
        self.assertIs(self.app.pending, pending)
        self.assertIn("Исход неизвестен", self.app.status.get())

    def test_reconnect_cancel_preserves_retry_without_connecting(self):
        b = self.new_chat()
        self.run_job()
        pending = self.fail_turn()
        generation = self.app.navigation_generation
        status = self.app.status.get()
        self.app.local_token.set("synthetic-token")
        with patch("desktop.lila_windows.app.messagebox.askyesno", return_value=False) as confirm, \
                patch("desktop.lila_windows.app.LilaClient") as factory:
            self.app._connect()
        confirm.assert_called_once()
        factory.assert_not_called()
        self.assertEqual(self.jobs, [])
        self.assertIs(self.app.pending, pending)
        self.assertIs(self.app.client, self.core)
        self.assertEqual(self.app.conversation_id, b)
        self.assertEqual(self.app.navigation_generation, generation)
        self.assertEqual(self.app.status.get(), status)
        self.assert_button(self.app.retry_button, True)

    def test_reconnect_failure_preserves_old_retry_and_client(self):
        b = self.new_chat()
        self.run_job()
        pending = self.fail_turn()
        old = self.core
        for stage in ("auth", "history"):
            with self.subTest(stage=stage):
                replacement = FakeCore()
                error = LilaApiError(503, "replacement unavailable")
                if stage == "auth":
                    replacement.connect_error = error
                else:
                    replacement.history_errors[MAIN] = error
                self.app.local_token.set("synthetic-token")
                with patch("desktop.lila_windows.app.messagebox.askyesno", return_value=True), \
                        patch("desktop.lila_windows.app.LilaClient", return_value=replacement), \
                        patch("desktop.lila_windows.app.messagebox.showerror"):
                    self.app._connect()
                    self.assertIs(self.app.pending, pending)
                    self.assert_button(self.app.retry_button, False)
                    self.run_job()
                self.assertEqual(replacement.connect_requests, 1)
                self.assertIs(self.app.pending, pending)
                self.assertIs(self.app.client, old)
                self.assertEqual(self.app.conversation_id, b)
                self.assertEqual(self.app.model_choice.get(), _provider_label(PROVIDER))
                self.assert_button(self.app.model_picker, False)
                self.assert_button(self.app.retry_button, True)
                self.assertEqual(replacement.turn_requests, [])
                self.assertEqual(replacement.status_requests, [])
        old.stream_error = None
        self.app.retry_button.invoke()
        self.run_job()
        self.assertEqual(old.status_requests, [(b, pending[1])])
        self.assertEqual(old.turn_keys, [pending[1]])
        self.assertIs(self.app.pending, pending)
        self.assertIn("Исход неизвестен", self.app.status.get())

    def test_reconnect_success_discards_only_local_retry_after_connection(self):
        b = self.new_chat()
        self.run_job()
        pending = self.fail_turn()
        old = self.core
        replacement_history = [{"role": "assistant", "content": "replacement history"}]
        replacement = FakeCore(replacement_history)
        self.app.local_token.set("synthetic-token")
        with patch("desktop.lila_windows.app.messagebox.askyesno", return_value=True) as confirm, \
                patch("desktop.lila_windows.app.LilaClient", return_value=replacement):
            self.app._connect()
            self.assertIs(self.app.pending, pending)
            self.assertIs(self.app.client, old)
            self.run_job(drain=False)
            self.assertIs(self.app.pending, pending)  # Worker cannot discard it.
            self.app._drain_events()
        confirm.assert_called_once()
        self.assertEqual(self.jobs, [])
        self.assertIs(self.app.client, replacement)
        self.assertEqual(self.app.conversation_id, MAIN)
        self.assertEqual(self.app.history, replacement_history)
        self.assertIsNone(self.app.pending)
        self.assertIsNone(self.app.pending_model_selection)
        self.assert_button(self.app.retry_button, False)
        self.app._retry()
        self.assertEqual(self.jobs, [])
        self.assertEqual(old.status_requests, [])
        self.assertEqual(old.turn_keys, [pending[1]])
        self.assertEqual(replacement.history_requests, [MAIN])
        self.assertNotIn(b, replacement.history_requests)
        self.assertEqual(replacement.turn_requests, [])
        self.assertEqual(replacement.status_requests, [])


if __name__ == "__main__":
    unittest.main()
