import unittest
from queue import Queue
from unittest.mock import Mock, patch

from desktop.lila_windows import app as desktop

class SpeechDoneIdentityTests(unittest.TestCase):

    def setUp(self):
        self.app = desktop.LilaDesktopApp.__new__(
            desktop.LilaDesktopApp
        )
        self.app.events = Queue()
        self.app.playback = None
        self.app.speaking = False
        self.app.last_answer = "Synthetic answer"
        self.app.dictation_stop = None
        self.app.speech_button = Mock(spec=["configure"])
        self.app.root = Mock(spec=["after"])
        self.app._update_navigation_controls = Mock()

        self.jobs = []

        thread = self.mock_patch(
            desktop.threading, "Thread"
        )
        thread.side_effect = self.deferred_thread

        self.factory = self.mock_patch(
            desktop, "SpeechPlayback"
        )
        self.showerror = self.mock_patch(
            desktop.messagebox, "showerror"
        )

    def mock_patch(self, obj, name):
        patcher = patch.object(obj, name)
        mock = patcher.start()
        self.addCleanup(patcher.stop)
        return mock

    def deferred_thread(self, *, target, daemon):
        thread = Mock(spec=["start"])
        thread.start.side_effect = (
            lambda: self.jobs.append(target)
        )
        return thread

    def start_playback(self):
        playback = Mock(spec=["play", "stop"])
        self.factory.return_value = playback

        self.app._speak_answer()

        self.assertIs(self.app.playback, playback)
        self.assertTrue(self.app.speaking)
        return playback

    def test_current_completion_after_stop(self):
        a = self.start_playback()

        # Реальный обработчик кнопки остановки.
        self.app._speak_answer()

        a.stop.assert_called_once_with()
        self.app.speech_button.configure.assert_called_with(
            state="disabled"
        )
        self.assertIs(self.app.playback, a)
        self.assertTrue(self.app.speaking)
        self.assertEqual(len(self.jobs), 1)

        # Реальный worker, но фиктивный playback.
        self.jobs.pop(0)()

        # Проверяем также контракт производителя события.
        event = self.app.events.get_nowait()
        self.assertEqual(len(event), 3)
        self.assertEqual(event[0], "speech_done")
        self.assertIs(event[1], a)
        self.assertIsNone(event[2])

        self.app.events.put(event)
        self.app._drain_events()

        self.assertIsNone(self.app.playback)
        self.assertFalse(self.app.speaking)
        self.app.speech_button.configure.assert_called_with(
            text="Озвучить ответ",
            state="normal",
        )
        self.showerror.assert_not_called()

    def test_stale_completion_preserves_active_playback(self):
        a = Mock(spec=["play", "stop"])
        b = self.start_playback()

        self.app.speech_button.reset_mock()
        self.app._update_navigation_controls.reset_mock()

        self.app.events.put(("speech_done", a, None))
        self.app._drain_events()

        self.assertIs(self.app.playback, b)
        self.assertTrue(self.app.speaking)
        self.app.speech_button.configure.assert_not_called()
        self.app._update_navigation_controls.assert_not_called()
        b.stop.assert_not_called()
        self.showerror.assert_not_called()

    def test_stale_error_is_not_displayed(self):
        a = Mock(spec=["play", "stop"])
        b = self.start_playback()

        self.app.speech_button.reset_mock()
        self.app._update_navigation_controls.reset_mock()

        self.app.events.put(
            ("speech_done", a, "stale playback error")
        )
        self.app._drain_events()

        self.assertIs(self.app.playback, b)
        self.assertTrue(self.app.speaking)
        self.app.speech_button.configure.assert_not_called()
        self.app._update_navigation_controls.assert_not_called()
        b.stop.assert_not_called()
        self.showerror.assert_not_called()

    def test_stale_error_before_current_completion(self):
        a = Mock(spec=["play", "stop"])
        b = self.start_playback()

        self.app.speech_button.reset_mock()
        self.app.root.after.reset_mock()

        self.app.events.put(
            ("speech_done", a, "stale error")
        )
        self.app.events.put(
            ("speech_done", b, None)
        )

        self.app._drain_events()

        self.assertTrue(self.app.events.empty())
        self.assertIsNone(self.app.playback)
        self.assertFalse(self.app.speaking)

        self.showerror.assert_not_called()

        self.app.speech_button.configure.assert_called_once_with(
            text="Озвучить ответ",
            state="normal",
        )

        self.app.root.after.assert_called_once_with(
            75, self.app._drain_events
        )

if __name__ == "__main__":
    unittest.main()
