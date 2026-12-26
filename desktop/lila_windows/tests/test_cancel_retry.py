import queue
import unittest
from unittest.mock import Mock, patch

from desktop.lila_windows.app import LilaDesktopApp


class CancelRetryTests(unittest.TestCase):
    def run_cancel(self, status, history=None):
        app = LilaDesktopApp.__new__(LilaDesktopApp)
        app.pending = ("draft", "key", None)
        app.operation_busy = False
        app.conversation_id = "conversation"
        app.events = queue.Queue()
        app.client = Mock()
        app.client.get_turn_status.return_value = status
        app.client.get_history.return_value = history
        app._busy = Mock()
        with patch("desktop.lila_windows.app.threading.Thread") as thread:
            thread.return_value.start.side_effect = lambda: thread.call_args.kwargs["target"]()
            app._cancel_retry()
        app.client.get_turn_status.assert_called_once_with("conversation", "key")
        return app, app.events.get_nowait()

    def test_missing_can_restore_draft(self):
        app, event = self.run_cancel("missing")
        self.assertEqual(event, ("turn_discarded", "draft"))
        app.client.get_history.assert_not_called()

    def test_completed_recovers_committed_history(self):
        app, event = self.run_cancel("completed", [{"role": "assistant", "content": "ok"}])
        self.assertEqual(event[0], "turn_complete")
        self.assertEqual(event[2][0]["content"], "ok")

    def test_pending_cannot_be_discarded(self):
        app, event = self.run_cancel("pending")
        self.assertEqual(event, ("turn_pending",))
        app.client.get_history.assert_not_called()
