import unittest
from unittest.mock import Mock, sentinel

from desktop.lila_windows.app import LilaDesktopApp
from desktop.lila_windows.route_draft_slots import Scope


class AutoReplySpeechTest(unittest.TestCase):
    def setUp(self):
        app = self.app = LilaDesktopApp.__new__(LilaDesktopApp)
        app.client = sentinel.client
        app.navigation_generation = 3
        app.conversation_id = "chat"
        app._auto_speech_enabled = Mock()
        app._auto_speech_enabled.get.return_value = True
        app._auto_speech_attempt = self.attempt = (app.client, Scope(3, "chat"), "fresh")
        app.root = Mock()
        app.root.focus_get.return_value.winfo_toplevel.return_value = app.root
        app.last_answer = "fresh answer"
        app.history_hidden = False
        app.playback = app.dictation_stop = None
        app._speak_answer = Mock(side_effect=lambda: setattr(app, "playback", sentinel.playback))

    def test_only_exact_fresh_foreground_reply_and_only_once(self):
        result = {"text": "fresh answer"}
        self.app._maybe_auto_speak(self.attempt, result, None)
        self.app._maybe_auto_speak(self.attempt, result, None)
        self.app._speak_answer.assert_called_once()

    def test_recovery_background_wrong_chat_and_opt_out_never_speak(self):
        app = self.app
        for token, result, replay, foreground, enabled in (
            (None, None, ("old", "fresh answer"), True, True),
            (self.attempt, {"text": "fresh answer"}, None, False, True),
            ((app.client, Scope(2, "other"), "old"), {"text": "fresh answer"}, None, True, True),
            (self.attempt, {"text": "fresh answer"}, None, True, False),
        ):
            app._auto_speech_attempt = self.attempt
            app.root.focus_get.return_value.winfo_toplevel.return_value = app.root if foreground else sentinel.other
            app._auto_speech_enabled.get.return_value = enabled
            app._maybe_auto_speak(token, result, replay)
        app._speak_answer.assert_not_called()
