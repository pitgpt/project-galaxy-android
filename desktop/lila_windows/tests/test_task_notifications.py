"""Desktop task notification integration; real Tk, fake authenticated Core transport."""

import json
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from desktop.lila_windows.app import LilaDesktopApp
from desktop.lila_windows.client import ConnectionSettings, LilaClient
from desktop.lila_windows.task_window import TaskWindow
from desktop.lila_windows.tests.test_client import FakeResponse, fake_local_identity


FIRST, SECOND = (str(UUID(int=n)) for n in (1, 2))
PRIVATE = "PRIVATE_OBJECTIVE_DO_NOT_NOTIFY"
TITLE = "Проверка сборки"


class TaskNotificationTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.tasks = {key: self.snapshot(key) for key in (FIRST, SECOND)}
        self.requests = []

        def open_request(request, timeout):
            route = request.selector
            self.requests.append((request.get_method(), route))
            if "/client-session?" in route:
                return fake_local_identity()
            if route.endswith("/providers") or route.endswith("/workspaces") or route.endswith("/checks"):
                data = {"providers": []} if route.endswith("/providers") else []
            elif "/tasks?" in route:
                data = list(self.tasks.values())
            elif route.rsplit("/", 1)[-1] in self.tasks:
                data = self.tasks[route.rsplit("/", 1)[-1]]
            else:
                raise AssertionError(route)
            return FakeResponse(json.dumps(data).encode())

        self.client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=open_request)
        self.client.connect_local("lila_" + "Z" * 43)
        self.window = TaskWindow(self.root, self.client, "fixture-chat")
        self.wait(lambda: not self.window._busy)
        self.assertEqual(self.window.selected_id, FIRST)
        self.notifications = []
        # Capture both notification arguments, rather than suppressing real state handling.
        self.present = patch.object(self.window, "_show_completion",
                                    side_effect=lambda title, outcome: self.notifications.append((title, outcome)))
        self.present.start()
        self.addCleanup(self.present.stop)

    @staticmethod
    def snapshot(key, state="running", revision=1):
        return {"task_id": key, "state": state, "revision": revision,
                "goal": {"objective": PRIVATE, "deliverables": ["PRIVATE_CONTENT"]},
                "error_code": "PRIVATE_ERROR" if state == "failed" else None}

    def wait(self, condition, timeout=5):
        deadline = time.monotonic() + timeout
        while not condition():
            self.root.update()
            if time.monotonic() >= deadline:
                self.fail("Desktop task update timed out")
            time.sleep(0.005)
        self.root.update()

    def watch(self, title=TITLE):
        self.assertFalse(self.window.notify_enabled.get())
        with patch("desktop.lila_windows.task_window.simpledialog.askstring", return_value=title):
            self.window.notify_button.invoke()
        self.assertTrue(self.window.notify_enabled.get())

    def finish(self, key=FIRST, state="completed", revision=2):
        self.tasks[key] = self.snapshot(key, state, revision)

    def poll(self):
        self.window._poll()
        self.wait(lambda: not self.window._busy)

    def refresh(self):
        self.window.refresh()
        self.wait(lambda: not self.window._busy)

    def test_subscribed_completion_once_even_after_refresh_and_reopen(self):
        self.watch()
        self.window._close_window()
        self.assertEqual(self.window.state(), "withdrawn")
        self.finish()
        # Exercise the existing scheduled poll while the task window is closed.
        self.wait(lambda: len(self.notifications) == 1)
        self.assertEqual(self.notifications, [(TITLE, "Выполнена")])
        self.assertIsNone(self.window._schedule)
        app = object.__new__(LilaDesktopApp)
        app.client = self.client
        app.tasks_window = self.window
        app.conversation_id = self.window.conversation_id
        app._open_tasks()
        self.wait(lambda: not self.window._busy)
        self.assertNotEqual(self.window.state(), "withdrawn")
        self.refresh()
        self.poll()
        self.assertEqual(self.notifications, [(TITLE, "Выполнена")])
        self.assertFalse(self.window.notify_enabled.get())
        self.assertEqual(str(self.window.notify_button["state"]), "disabled")
        self.assertTrue(all(method == "GET" for method, _ in self.requests))

    def test_unsubscribed_completion_does_not_notify(self):
        self.assertFalse(self.window.notify_enabled.get())
        self.finish()
        self.poll()
        self.refresh()
        self.assertEqual(self.notifications, [])

    def test_disabling_subscription_prevents_notification(self):
        self.watch()
        self.window.notify_button.invoke()
        self.assertFalse(self.window.notify_enabled.get())
        self.finish()
        self.poll()
        self.assertEqual(self.notifications, [])

    def test_failure_and_cancellation_for_multiple_tasks(self):
        self.watch()
        self.window.listing.selection_set(SECOND)
        self.window._choose(None)
        self.wait(lambda: not self.window._busy)
        self.watch("Вторая проверка")
        self.finish(FIRST, "failed")
        self.finish(SECOND, "cancelled")
        self.poll()
        self.refresh()
        self.assertCountEqual(self.notifications, [(TITLE, "Завершилась ошибкой"),
                                                     ("Вторая проверка", "Отменена")])
        self.assertNotIn(PRIVATE, repr(self.notifications))
        self.assertNotIn("PRIVATE_ERROR", repr(self.notifications))

    def test_stale_revision_and_unknown_outcome_do_not_notify(self):
        self.watch()
        self.window._observe_notification(self.snapshot(FIRST, "completed", 1))
        self.assertEqual(self.notifications, [])
        self.finish(FIRST, "outcome_unknown")
        self.poll()
        self.assertEqual(self.notifications, [])
        self.assertFalse(self.window.notify_enabled.get())
        self.assertEqual(str(self.window.notify_button["state"]), "disabled")

    def test_cancel_title_dialog_leaves_subscription_off(self):
        with patch("desktop.lila_windows.task_window.simpledialog.askstring", return_value=None):
            self.window.notify_button.invoke()
        self.assertFalse(self.window.notify_enabled.get())
        self.finish()
        self.poll()
        self.assertEqual(self.notifications, [])

    def test_real_popup_contains_only_local_title_and_outcome(self):
        self.present.stop()
        self.watch()
        self.window._close_window()
        self.finish()
        self.poll()
        self.root.update()
        popups = [widget for widget in self.window.winfo_children() if isinstance(widget, tk.Toplevel)]
        self.assertEqual(len(popups), 1)
        self.assertTrue(popups[0].winfo_viewable())
        labels = [str(widget["text"]) for widget in popups[0].winfo_children() if isinstance(widget, tk.ttk.Label)]
        self.assertEqual(labels, [TITLE, "Выполнена"])
        self.refresh()
        self.assertEqual(len([widget for widget in self.window.winfo_children() if isinstance(widget, tk.Toplevel)]), 1)


if __name__ == "__main__":
    unittest.main()
