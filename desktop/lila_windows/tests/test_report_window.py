import json
import time
import tkinter as tk
import unittest
from unittest.mock import patch
from uuid import UUID

from desktop.lila_windows.client import ConnectionSettings, LilaClient
from desktop.lila_windows.task_window import TaskWindow
from desktop.lila_windows.tests.test_client import FakeResponse, fake_local_identity


class ReportWindowTests(unittest.TestCase):
    def test_select_attach_reopen_and_revoke_report_in_desktop_window(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        root.withdraw()
        self.addCleanup(root.destroy)
        task_id, review_id, lesson_id = (str(UUID(int=value)) for value in (1, 2, 3))
        commit = "a" * 40
        attached = []
        requests = []
        lesson = {"lesson_id": lesson_id, "workspace_id": "repo", "revision": 1, "status": "validated",
                  "available_for_use": False}
        review = {
            "review_id": review_id, "request": {"workspace_id": "repo", "requested_commit": commit},
            "lesson": {"lesson_id": lesson_id, "revision": 1}, "assessment": "correct_revision",
            "observed_commit": commit,
        }

        def open_request(request, timeout):
            route = request.selector
            requests.append(route)
            if "/client-session?" in route:
                return fake_local_identity()
            if route.endswith("/providers"):
                result = {"providers": []}
            elif route.endswith("/workspaces"):
                result = ["repo"]
            elif route.endswith("/checks"):
                result = ["project_tests"]
            elif "/tasks?" in route:
                result = []
            elif route.endswith("/select") or route.endswith(f"/reviews/{review_id}"):
                result = review
            elif route.endswith("/lessons/repo"):
                result = lesson
            elif route.endswith("/outcomes/repo"):
                reopened = any(entry.endswith(f"/reviews/{review_id}") for entry in requests)
                result = {"workspace_id": "repo", "mode_counts": {} if reopened else {
                    "lesson": {"correct_revision": 4}, "baseline": {"wrong_revision": 2},
                }, "lesson_revisions": [] if reopened else [{"revision": 1}]}
            elif route.endswith("/lessons/repo/deactivate?revision=1"):
                lesson.update(status="deactivated", revision=2)
                result = lesson
            else:
                raise AssertionError(route)
            return FakeResponse(json.dumps(result).encode())

        def await_ui(condition):
            deadline = time.monotonic() + 4
            while not condition():
                root.update()
                if time.monotonic() >= deadline:
                    self.fail(f"Desktop request did not finish: {requests}")
                time.sleep(0.01)

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=open_request)
        client.connect_local("lila_" + "Z" * 43)

        def attach(value):
            attached.append(value)
            return True

        window = TaskWindow(root, client, "new-chat", attach_report=attach)
        window.withdraw()
        await_ui(lambda: not window._busy)
        window.reports_button.invoke()
        dialog = window.report_dialog
        dialog.withdraw()
        dialog.workspace.set("repo")
        dialog.commit.set(commit)
        dialog.candidates.set(task_id)
        dialog._select()
        await_ui(lambda: dialog.review is not None)
        self.assertIn(commit, dialog.details.get("1.0", "end"))
        self.assertIn("Отчёт относится к запрошенному коммиту. 4", dialog.details.get("1.0", "end"))
        self.assertIn("Применённые ревизии урока: 1", dialog.details.get("1.0", "end"))
        self.assertIn("Применение урока заблокировано", dialog.details.get("1.0", "end"))
        dialog.attach_button.invoke()
        self.assertEqual(attached, [review_id])
        dialog._open()
        await_ui(lambda: not window._busy)
        self.assertTrue(any(route.endswith(f"/reviews/{review_id}") for route in requests))
        self.assertIn("Сохранённых исходов пока нет.", dialog.details.get("1.0", "end"))
        with patch("desktop.lila_windows.task_window.messagebox.askyesno", return_value=True):
            dialog.revoke.invoke()
        await_ui(lambda: dialog.lesson["revision"] == 2)
        self.assertEqual(str(dialog.revoke["state"]), "disabled")
