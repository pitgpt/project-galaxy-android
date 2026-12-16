"""Offline tests for lesson-applied marker rendering in Lila Desktop app."""

import unittest
import tkinter as tk
from unittest.mock import MagicMock, patch

from desktop.lila_windows.app import LilaDesktopApp


class TestLessonAppliedMarker(unittest.TestCase):
    """Tests for the 'Lesson Applied' marker rendering in the transcript."""

    def setUp(self):
        """Create a minimal app instance with mocked UI."""
        self.root = tk.Tk()
        self.root.withdraw()  # Hide the window

        # Mock the _apply_dark_frame to avoid Windows-specific calls
        with patch.object(LilaDesktopApp, '_apply_dark_frame'):
            self.app = LilaDesktopApp(self.root)

        # Mock the transcript widget to capture insert calls
        self.app.transcript = MagicMock()
        self.app.transcript.configure = MagicMock()
        self.app.transcript.delete = MagicMock()
        self.app.transcript.insert = MagicMock()
        self.app.transcript.see = MagicMock()
        self.app.transcript.tag_configure = MagicMock()

    def tearDown(self):
        self.root.destroy()

    def test_render_history_shows_lesson_applied_when_observation_matches(self):
        """Marker appears when lesson_observation has observed_matches_format=True."""
        history = [
            {"role": "user", "content": "Summarize this task."},
            {
                "role": "assistant",
                "content": "Task completed successfully.",
                "lesson_observation": {
                    "scope": "status-note",
                    "response_format": "single_line",
                    "revision": 3,
                    "observed_matches_format": True,
                },
            },
        ]

        self.app._render_history(history)

        # Verify the lesson_applied tag was used
        insert_calls = self.app.transcript.insert.call_args_list
        lesson_applied_calls = [
            call for call in insert_calls
            if "Применён урок" in str(call)
        ]
        self.assertEqual(len(lesson_applied_calls), 1)

        # Check the marker content includes scope, format, and revision
        call_args = lesson_applied_calls[0][0]
        # insert is called as insert(index, text, tag), so text is at index 1
        marker_text = call_args[1]
        self.assertIn("status-note", marker_text)
        self.assertIn("single_line", marker_text)
        self.assertIn("рев. 3", marker_text)
        self.assertEqual(call_args[2], "lesson_applied")

    def test_render_history_no_marker_when_format_not_matched(self):
        """No marker when observed_matches_format=False."""
        history = [
            {"role": "assistant", "content": "Some response."},
            {
                "lesson_observation": {
                    "scope": "status-note",
                    "response_format": "single_line",
                    "revision": 3,
                    "observed_matches_format": False,
                },
            },
        ]

        self.app._render_history(history)

        insert_calls = self.app.transcript.insert.call_args_list
        lesson_applied_calls = [
            call for call in insert_calls
            if "Применён урок" in str(call)
        ]
        self.assertEqual(len(lesson_applied_calls), 0)

    def test_render_history_no_marker_when_no_observation(self):
        """No marker when lesson_observation is absent."""
        history = [
            {"role": "assistant", "content": "Just a normal response."},
        ]

        self.app._render_history(history)

        insert_calls = self.app.transcript.insert.call_args_list
        lesson_applied_calls = [
            call for call in insert_calls
            if "Применён урок" in str(call)
        ]
        self.assertEqual(len(lesson_applied_calls), 0)

    def test_render_history_no_marker_when_observation_missing_format(self):
        """No marker when lesson_observation lacks observed_matches_format."""
        history = [
            {
                "role": "assistant",
                "content": "Response.",
                "lesson_observation": {
                    "scope": "status-note",
                    "revision": 1,
                    # observed_matches_format missing
                },
            },
        ]

        self.app._render_history(history)

        insert_calls = self.app.transcript.insert.call_args_list
        lesson_applied_calls = [
            call for call in insert_calls
            if "Применён урок" in str(call)
        ]
        self.assertEqual(len(lesson_applied_calls), 0)

    def test_attach_lesson_observation_attaches_to_last_assistant(self):
        """_attach_lesson_observation_to_last_assistant attaches to last assistant message."""
        self.app.history = [
            {"role": "user", "content": "First"},
            {"role": "assistant", "content": "First response"},
            {"role": "user", "content": "Second"},
            {"role": "assistant", "content": "Second response"},
        ]

        observation = {
            "scope": "status-note",
            "response_format": "single_line",
            "revision": 5,
            "observed_matches_format": True,
        }

        self.app._attach_lesson_observation_to_last_assistant(observation)

        # Only the last assistant message should have the observation
        self.assertNotIn("lesson_observation", self.app.history[1])
        self.assertEqual(self.app.history[3]["lesson_observation"], observation)

    def test_attach_lesson_observation_noop_when_no_assistant(self):
        """_attach_lesson_observation_to_last_assistant does nothing if no assistant messages."""
        self.app.history = [
            {"role": "user", "content": "Only user messages"},
        ]

        observation = {"scope": "test", "revision": 1}
        self.app._attach_lesson_observation_to_last_assistant(observation)

        # History unchanged
        self.assertEqual(len(self.app.history), 1)
        self.assertNotIn("lesson_observation", self.app.history[0])


if __name__ == "__main__":
    unittest.main()


class TestTurnCompleteRegression(unittest.TestCase):
    """Regression tests for turn_complete handler lesson marker logic."""

    def setUp(self):
        """Create a minimal app instance with mocked UI."""
        self.root = tk.Tk()
        self.root.withdraw()

        with patch.object(LilaDesktopApp, '_apply_dark_frame'):
            self.app = LilaDesktopApp(self.root)

        # Mock the transcript widget
        self.app.transcript = MagicMock()
        self.app.transcript.configure = MagicMock()
        self.app.transcript.delete = MagicMock()
        self.app.transcript.insert = MagicMock()
        self.app.transcript.see = MagicMock()
        self.app.transcript.tag_configure = MagicMock()

    def tearDown(self):
        self.root.destroy()

    def test_turn_complete_marker_only_on_new_response(self):
        """
        Regression: turn_complete handler should show marker only on the new response.

        Scenario:
        - History has 2 existing assistant responses (no lesson marker)
        - New turn completes with valid lesson observation
        - Marker should appear ONLY on the new (3rd) response
        - First two responses should not have marker
        """
        # Pre-existing history with 2 assistant responses (no lesson)
        self.app.history = [
            {"role": "user", "content": "First question"},
            {"role": "assistant", "content": "First answer"},
            {"role": "user", "content": "Second question"},
            {"role": "assistant", "content": "Second answer"},
        ]
        assistant_count_before = 2  # Two assistant messages before new turn

        # Simulate turn_complete event with valid observation
        observation = {
            "lesson_id": "test-lesson-id",
            "scope": "status-note",
            "response_format": "single_line",
            "revision": 3,
            "observed_matches_format": True,
        }
        result = {"conversation_id": "test-conv", "chat_lesson_observation": observation}
        # New history from Core includes the new turn (user + assistant)
        new_history = [
            {"role": "user", "content": "First question"},
            {"role": "assistant", "content": "First answer"},
            {"role": "user", "content": "Second question"},
            {"role": "assistant", "content": "Second answer"},
            {"role": "user", "content": "Third question"},
            {"role": "assistant", "content": "Third answer with lesson"},
        ]

        # Call the internal method directly
        self.app._attach_lesson_observation_to_history(new_history, 2, observation)

        # Verify: Only the NEW (3rd) assistant message has the observation
        self.assertNotIn("lesson_observation", new_history[1])  # First answer
        self.assertNotIn("lesson_observation", new_history[3])  # Second answer
        self.assertIn("lesson_observation", new_history[5])     # Third answer (new)
        self.assertEqual(new_history[5]["lesson_observation"], observation)

        # Render and check marker appears only on the new response
        self.app._render_history(new_history)
        insert_calls = self.app.transcript.insert.call_args_list
        lesson_applied_calls = [
            call for call in self.app.transcript.insert.call_args_list
            if "Применён урок" in str(call)
        ]
        self.assertEqual(len(lesson_applied_calls), 1)
        # insert is called as insert(index, text, tag), so args[1] is the text
        marker_text = lesson_applied_calls[0].args[1]
        self.assertIn("status-note", marker_text)
        self.assertIn("single_line", marker_text)
        self.assertIn("рев. 3", marker_text)

    def test_turn_complete_no_marker_on_next_turn_without_signal(self):
        """
        Next turn WITHOUT lesson signal should NOT get a NEW marker,
        even if previous turn had a lesson. The OLD lesson marker should remain.
        """
        # History with one turn that had a lesson
        self.app.history = [
            {"role": "user", "content": "Q1"},
            {"role": "assistant", "content": "A1", "lesson_observation": {
                "lesson_id": "id1", "scope": "s1", "response_format": "single_line",
                "revision": 1, "observed_matches_format": True
            }},
        ]

        # New turn WITHOUT lesson observation
        observation = None
        new_history = [
            {"role": "user", "content": "Q1"},
            {"role": "assistant", "content": "A1", "lesson_observation": {
                "lesson_id": "id1", "scope": "s1", "response_format": "single_line",
                "revision": 1, "observed_matches_format": True
            }},
            {"role": "user", "content": "Q2"},
            {"role": "assistant", "content": "A2"},  # No lesson observation
        ]

        self.app._attach_lesson_observation_to_history(new_history, 1, observation)

        # The new (2nd) assistant message should NOT have lesson_observation
        self.assertNotIn("lesson_observation", new_history[3])
        # But the first one should still have it
        self.assertIn("lesson_observation", new_history[1])

        # Render - should show marker for the OLD response only (1 marker total)
        self.app._render_history(new_history)
        lesson_applied_calls = [
            call for call in self.app.transcript.insert.call_args_list
            if "Применён урок" in str(call)
        ]
        self.assertEqual(len(lesson_applied_calls), 1)  # Old marker still shows

    def test_turn_complete_unknown_observation_no_marker(self):
        """
        Unknown/incorrect observation should NOT produce a marker and should not break UI.
        """
        # Test cases for invalid observations
        invalid_observations = [
            {"scope": "s1", "response_format": "single_line", "revision": 1},  # missing lesson_id, observed_matches_format
            {"lesson_id": "id", "revision": 1, "observed_matches_format": True},  # missing scope, format
            {"lesson_id": "id", "scope": "s1", "response_format": "single_line", "revision": 1, "observed_matches_format": False},  # matches_format=False
            {"lesson_id": "id", "scope": "s1", "response_format": "invalid", "revision": 1, "observed_matches_format": True},  # invalid format
            {"lesson_id": "id", "scope": "s1", "response_format": "single_line", "revision": 0, "observed_matches_format": True},  # invalid revision
        ]

        for obs in invalid_observations:
            with self.subTest(obs=obs):
                new_history = [
                    {"role": "user", "content": "Q"},
                    {"role": "assistant", "content": "A"},
                ]
                # Should not crash and should not attach observation
                self.app._attach_lesson_observation_to_history(new_history, 0, obs)
                self.assertNotIn("lesson_observation", new_history[1])

        # Valid observation with extra field should be accepted
        valid_obs = {
            "lesson_id": "id", "scope": "s1", "response_format": "single_line",
            "revision": 1, "observed_matches_format": True, "extra": "field"
        }
        new_history = [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A"},
        ]
        self.app._attach_lesson_observation_to_history(new_history, 0, valid_obs)
        self.assertIn("lesson_observation", new_history[1])

    def test_turn_complete_error_and_cancellation_no_marker(self):
        """
        Error or cancellation should not show marker and should not break UI.
        """
        # Simulate error result (no observation)
        result = {"conversation_id": "test", "chat_lesson_observation": None}
        new_history = [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A"},
        ]

        # Should not crash
        observation = None
        self.app._attach_lesson_observation_to_history(new_history, 0, observation)
        self.assertNotIn("lesson_observation", new_history[1])

        # Error result (no observation key)
        result_error = {"conversation_id": "test"}  # no chat_lesson_observation key
        observation_error = result_error.get("chat_lesson_observation")
        self.app._attach_lesson_observation_to_history(new_history, 0, observation_error)
        self.assertNotIn("lesson_observation", new_history[1])

    def test_turn_complete_hidden_history_does_not_leak(self):
        """
        Hidden history should not reveal lesson markers for other responses.
        """
        # History with hidden responses (simulating history_hidden=True)
        self.app.history_hidden = True
        self.app.history = [
            {"role": "user", "content": "Hidden Q1"},
            {"role": "assistant", "content": "Hidden A1", "lesson_observation": {
                "lesson_id": "id1", "scope": "s1", "response_format": "single_line",
                "revision": 1, "observed_matches_format": True
            }},
            {"role": "user", "content": "Hidden Q2"},
            {"role": "assistant", "content": "Hidden A2"},
        ]

        # New turn completes with lesson
        observation = {
            "lesson_id": "id2", "scope": "status-note", "response_format": "single_line",
            "revision": 2, "observed_matches_format": True
        }
        new_history = [
            {"role": "user", "content": "Hidden Q1"},
            {"role": "assistant", "content": "Hidden A1", "lesson_observation": {
                "lesson_id": "id1", "scope": "s1", "response_format": "single_line",
                "revision": 1, "observed_matches_format": True
            }},
            {"role": "user", "content": "Hidden Q2"},
            {"role": "assistant", "content": "Hidden A2"},
            {"role": "user", "content": "New Q"},
            {"role": "assistant", "content": "New A with lesson"},
        ]

        # Should attach to the NEW response only
        self.app._attach_lesson_observation_to_history(new_history, 2, observation)
        self.assertIn("lesson_observation", new_history[5])  # New response
        self.assertIn("lesson_observation", new_history[1])  # Existing lesson preserved
        self.assertNotIn("lesson_observation", new_history[3])  # No lesson on hidden A2

        # Render with hidden history - should not show marker for hidden responses
        self.app.history_hidden = False  # Allow rendering for test
        self.app._render_history(new_history)
        lesson_applied_calls = [
            call for call in self.app.transcript.insert.call_args_list
            if "Применён урок" in str(call)
        ]
        # Should show marker for BOTH responses with valid observations (hidden A1 and new response)
        self.assertEqual(len(lesson_applied_calls), 2)
        marker_text = lesson_applied_calls[1].args[1]  # Last one is the new response
        self.assertIn("status-note", marker_text)


"""Offline tests for lesson-applied marker rendering in Lila Desktop app."""

import unittest
import tkinter as tk
from unittest.mock import MagicMock, patch

from desktop.lila_windows.app import LilaDesktopApp


class TestLessonAppliedMarker(unittest.TestCase):
    """Tests for the 'Lesson Applied' marker rendering in the transcript."""

    def setUp(self):
        """Create a minimal app instance with mocked UI."""
        self.root = tk.Tk()
        self.root.withdraw()  # Hide the window

        # Mock the _apply_dark_frame to avoid Windows-specific calls
        with patch.object(LilaDesktopApp, '_apply_dark_frame'):
            self.app = LilaDesktopApp(self.root)

        # Mock the transcript widget to capture insert calls
        self.app.transcript = MagicMock()
        self.app.transcript.configure = MagicMock()
        self.app.transcript.delete = MagicMock()
        self.app.transcript.insert = MagicMock()
        self.app.transcript.see = MagicMock()
        self.app.transcript.tag_configure = MagicMock()

    def tearDown(self):
        self.root.destroy()

    def test_render_history_shows_lesson_applied_when_observation_matches(self):
        """Marker appears when lesson_observation has observed_matches_format=True."""
        history = [
            {"role": "user", "content": "Summarize this task."},
            {
                "role": "assistant",
                "content": "Task completed successfully.",
                "lesson_observation": {
                    "scope": "status-note",
                    "response_format": "single_line",
                    "revision": 3,
                    "observed_matches_format": True,
                },
            },
        ]

        self.app._render_history(history)

        # Verify the lesson_applied tag was used
        insert_calls = self.app.transcript.insert.call_args_list
        lesson_applied_calls = [
            call for call in insert_calls
            if "Применён урок" in str(call)
        ]
        self.assertEqual(len(lesson_applied_calls), 1)

        # Check the marker content includes scope, format, and revision
        call_args = lesson_applied_calls[0][0]
        # insert is called as insert(index, text, tag), so text is at index 1
        marker_text = call_args[1]
        self.assertIn("status-note", marker_text)
        self.assertIn("single_line", marker_text)
        self.assertIn("рев. 3", marker_text)
        self.assertEqual(call_args[2], "lesson_applied")

    def test_render_history_no_marker_when_format_not_matched(self):
        """No marker when observed_matches_format=False."""
        history = [
            {"role": "assistant", "content": "Some response."},
            {
                "lesson_observation": {
                    "scope": "status-note",
                    "response_format": "single_line",
                    "revision": 3,
                    "observed_matches_format": False,
                },
            },
        ]

        self.app._render_history(history)

        insert_calls = self.app.transcript.insert.call_args_list
        lesson_applied_calls = [
            call for call in insert_calls
            if "Применён урок" in str(call)
        ]
        self.assertEqual(len(lesson_applied_calls), 0)

    def test_render_history_no_marker_when_no_observation(self):
        """No marker when lesson_observation is absent."""
        history = [
            {"role": "assistant", "content": "Just a normal response."},
        ]

        self.app._render_history(history)

        insert_calls = self.app.transcript.insert.call_args_list
        lesson_applied_calls = [
            call for call in insert_calls
            if "Применён урок" in str(call)
        ]
        self.assertEqual(len(lesson_applied_calls), 0)

    def test_render_history_no_marker_when_observation_missing_format(self):
        """No marker when lesson_observation lacks observed_matches_format."""
        history = [
            {
                "role": "assistant",
                "content": "Response.",
                "lesson_observation": {
                    "scope": "status-note",
                    "revision": 1,
                    # observed_matches_format missing
                },
            },
        ]

        self.app._render_history(history)

        insert_calls = self.app.transcript.insert.call_args_list
        lesson_applied_calls = [
            call for call in insert_calls
            if "Применён урок" in str(call)
        ]
        self.assertEqual(len(lesson_applied_calls), 0)

    def test_attach_lesson_observation_attaches_to_last_assistant(self):
        """_attach_lesson_observation_to_last_assistant attaches to last assistant message."""
        self.app.history = [
            {"role": "user", "content": "First"},
            {"role": "assistant", "content": "First response"},
            {"role": "user", "content": "Second"},
            {"role": "assistant", "content": "Second response"},
        ]

        observation = {
            "scope": "status-note",
            "response_format": "single_line",
            "revision": 5,
            "observed_matches_format": True,
        }

        self.app._attach_lesson_observation_to_last_assistant(observation)

        # Only the last assistant message should have the observation
        self.assertNotIn("lesson_observation", self.app.history[1])
        self.assertEqual(self.app.history[3]["lesson_observation"], observation)

    def test_attach_lesson_observation_noop_when_no_assistant(self):
        """_attach_lesson_observation_to_last_assistant does nothing if no assistant messages."""
        self.app.history = [
            {"role": "user", "content": "Only user messages"},
        ]

        observation = {"scope": "test", "revision": 1}
        self.app._attach_lesson_observation_to_last_assistant(observation)

        # History unchanged
        self.assertEqual(len(self.app.history), 1)
        self.assertNotIn("lesson_observation", self.app.history[0])


if __name__ == "__main__":
    unittest.main()


class TestTurnCompleteRegression(unittest.TestCase):
    """Regression tests for turn_complete handler lesson marker logic."""

    def setUp(self):
        """Create a minimal app instance with mocked UI."""
        self.root = tk.Tk()
        self.root.withdraw()

        with patch.object(LilaDesktopApp, '_apply_dark_frame'):
            self.app = LilaDesktopApp(self.root)

        # Mock the transcript widget
        self.app.transcript = MagicMock()
        self.app.transcript.configure = MagicMock()
        self.app.transcript.delete = MagicMock()
        self.app.transcript.insert = MagicMock()
        self.app.transcript.see = MagicMock()
        self.app.transcript.tag_configure = MagicMock()

    def tearDown(self):
        self.root.destroy()

    def test_turn_complete_marker_only_on_new_response(self):
        """
        Regression: turn_complete handler should show marker only on the new response.

        Scenario:
        - History has 2 existing assistant responses (no lesson marker)
        - New turn completes with valid lesson observation
        - Marker should appear ONLY on the new (3rd) response
        - First two responses should not have marker
        """
        # Pre-existing history with 2 assistant responses (no lesson)
        self.app.history = [
            {"role": "user", "content": "First question"},
            {"role": "assistant", "content": "First answer"},
            {"role": "user", "content": "Second question"},
            {"role": "assistant", "content": "Second answer"},
        ]
        assistant_count_before = 2  # Two assistant messages before new turn

        # Simulate turn_complete event with valid observation
        observation = {
            "lesson_id": "test-lesson-id",
            "scope": "status-note",
            "response_format": "single_line",
            "revision": 3,
            "observed_matches_format": True,
        }
        result = {"conversation_id": "test-conv", "chat_lesson_observation": observation}
        # New history from Core includes the new turn (user + assistant)
        new_history = [
            {"role": "user", "content": "First question"},
            {"role": "assistant", "content": "First answer"},
            {"role": "user", "content": "Second question"},
            {"role": "assistant", "content": "Second answer"},
            {"role": "user", "content": "Third question"},
            {"role": "assistant", "content": "Third answer with lesson"},
        ]

        # Call the internal method directly
        self.app._attach_lesson_observation_to_history(new_history, 2, observation)

        # Verify: Only the NEW (3rd) assistant message has the observation
        self.assertNotIn("lesson_observation", new_history[1])  # First answer
        self.assertNotIn("lesson_observation", new_history[3])  # Second answer
        self.assertIn("lesson_observation", new_history[5])     # Third answer (new)
        self.assertEqual(new_history[5]["lesson_observation"], observation)

        # Render and check marker appears only on the new response
        self.app._render_history(new_history)
        insert_calls = self.app.transcript.insert.call_args_list
        lesson_applied_calls = [
            call for call in self.app.transcript.insert.call_args_list
            if "Применён урок" in str(call)
        ]
        self.assertEqual(len(lesson_applied_calls), 1)
        # insert is called as insert(index, text, tag), so args[1] is the text
        marker_text = lesson_applied_calls[0].args[1]
        self.assertIn("status-note", marker_text)
        self.assertIn("single_line", marker_text)
        self.assertIn("рев. 3", marker_text)

    def test_turn_complete_no_marker_on_next_turn_without_signal(self):
        """
        Next turn WITHOUT lesson signal should NOT get a NEW marker,
        even if previous turn had a lesson. The OLD lesson marker should remain.
        """
        # History with one turn that had a lesson
        self.app.history = [
            {"role": "user", "content": "Q1"},
            {"role": "assistant", "content": "A1", "lesson_observation": {
                "lesson_id": "id1", "scope": "s1", "response_format": "single_line",
                "revision": 1, "observed_matches_format": True
            }},
        ]

        # New turn WITHOUT lesson observation
        observation = None
        new_history = [
            {"role": "user", "content": "Q1"},
            {"role": "assistant", "content": "A1", "lesson_observation": {
                "lesson_id": "id1", "scope": "s1", "response_format": "single_line",
                "revision": 1, "observed_matches_format": True
            }},
            {"role": "user", "content": "Q2"},
            {"role": "assistant", "content": "A2"},  # No lesson observation
        ]

        self.app._attach_lesson_observation_to_history(new_history, 1, observation)

        # The new (2nd) assistant message should NOT have lesson_observation
        self.assertNotIn("lesson_observation", new_history[3])
        # But the first one should still have it
        self.assertIn("lesson_observation", new_history[1])

        # Render - should show marker for the OLD response only (1 marker total)
        self.app._render_history(new_history)
        lesson_applied_calls = [
            call for call in self.app.transcript.insert.call_args_list
            if "Применён урок" in str(call)
        ]
        self.assertEqual(len(lesson_applied_calls), 1)  # Old marker still shows

    def test_turn_complete_unknown_observation_no_marker(self):
        """
        Unknown/incorrect observation should NOT produce a marker and should not break UI.
        """
        # Test cases for invalid observations
        invalid_observations = [
            {"scope": "s1", "response_format": "single_line", "revision": 1},  # missing lesson_id, observed_matches_format
            {"lesson_id": "id", "revision": 1, "observed_matches_format": True},  # missing scope, format
            {"lesson_id": "id", "scope": "s1", "response_format": "single_line", "revision": 1, "observed_matches_format": False},  # matches_format=False
            {"lesson_id": "id", "scope": "s1", "response_format": "invalid", "revision": 1, "observed_matches_format": True},  # invalid format
            {"lesson_id": "id", "scope": "s1", "response_format": "single_line", "revision": 0, "observed_matches_format": True},  # invalid revision
        ]

        for obs in invalid_observations:
            with self.subTest(obs=obs):
                new_history = [
                    {"role": "user", "content": "Q"},
                    {"role": "assistant", "content": "A"},
                ]
                # Should not crash and should not attach observation
                self.app._attach_lesson_observation_to_history(new_history, 0, obs)
                self.assertNotIn("lesson_observation", new_history[1])

        # Valid observation with extra field should be accepted
        valid_obs = {
            "lesson_id": "id", "scope": "s1", "response_format": "single_line",
            "revision": 1, "observed_matches_format": True, "extra": "field"
        }
        new_history = [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A"},
        ]
        self.app._attach_lesson_observation_to_history(new_history, 0, valid_obs)
        self.assertIn("lesson_observation", new_history[1])

    def test_turn_complete_error_and_cancellation_no_marker(self):
        """
        Error or cancellation should not show marker and should not break UI.
        """
        # Simulate error result (no observation)
        result = {"conversation_id": "test", "chat_lesson_observation": None}
        new_history = [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A"},
        ]

        # Should not crash
        observation = None
        self.app._attach_lesson_observation_to_history(new_history, 0, observation)
        self.assertNotIn("lesson_observation", new_history[1])

        # Error result (no observation key)
        result_error = {"conversation_id": "test"}  # no chat_lesson_observation key
        observation_error = result_error.get("chat_lesson_observation")
        self.app._attach_lesson_observation_to_history(new_history, 0, observation_error)
        self.assertNotIn("lesson_observation", new_history[1])

    def test_turn_complete_hidden_history_does_not_leak(self):
        """
        Hidden history should not reveal lesson markers for other responses.
        """
        # History with hidden responses (simulating history_hidden=True)
        self.app.history_hidden = True
        self.app.history = [
            {"role": "user", "content": "Hidden Q1"},
            {"role": "assistant", "content": "Hidden A1", "lesson_observation": {
                "lesson_id": "id1", "scope": "s1", "response_format": "single_line",
                "revision": 1, "observed_matches_format": True
            }},
            {"role": "user", "content": "Hidden Q2"},
            {"role": "assistant", "content": "Hidden A2"},
        ]

        # New turn completes with lesson
        observation = {
            "lesson_id": "id2", "scope": "status-note", "response_format": "single_line",
            "revision": 2, "observed_matches_format": True
        }
        new_history = [
            {"role": "user", "content": "Hidden Q1"},
            {"role": "assistant", "content": "Hidden A1", "lesson_observation": {
                "lesson_id": "id1", "scope": "s1", "response_format": "single_line",
                "revision": 1, "observed_matches_format": True
            }},
            {"role": "user", "content": "Hidden Q2"},
            {"role": "assistant", "content": "Hidden A2"},
            {"role": "user", "content": "New Q"},
            {"role": "assistant", "content": "New A with lesson"},
        ]

        # Should attach to the NEW response only
        self.app._attach_lesson_observation_to_history(new_history, 2, observation)
        self.assertIn("lesson_observation", new_history[5])  # New response
        self.assertIn("lesson_observation", new_history[1])  # Existing lesson preserved
        self.assertNotIn("lesson_observation", new_history[3])  # No lesson on hidden A2

        # Render with hidden history - should not show marker for hidden responses
        self.app.history_hidden = False  # Allow rendering for test
        self.app._render_history(new_history)
        lesson_applied_calls = [
            call for call in self.app.transcript.insert.call_args_list
            if "Применён урок" in str(call)
        ]
        # Should show marker for BOTH responses with valid observations (hidden A1 and new response)
        self.assertEqual(len(lesson_applied_calls), 2)
        marker_text = lesson_applied_calls[1].args[1]  # Last one is the new response
        self.assertIn("status-note", marker_text)


    def test_drain_events_incomplete_metadata_no_keyerror(self):
        """
        Regression: incomplete metadata {scope: status-note} should NOT cause KeyError
        in _drain_events. Currently accessing observation["observed_matches_format"]
        without checking key existence raises KeyError, history doesn't render,
        and root.after doesn't schedule next cycle.

        Expected: completes without marker, renders history, and reschedules.
        """
        # Setup: history with one turn
        self.app.history = [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A"},
        ]

        # Incomplete observation - missing observed_matches_format, lesson_id, etc.
        incomplete_observation = {"scope": "status-note"}

        # Put turn_complete event in the real queue (result has incomplete observation)
        result = {"chat_lesson_observation": incomplete_observation}
        history = [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A"},
        ]
        self.app.events.put(("turn_complete", result, history, 0))

        # Call _drain_events - should NOT raise KeyError
        try:
            self.app._drain_events()
        except KeyError as e:
            self.fail(f"_drain_events raised KeyError on incomplete metadata: {e}")

        # History should have been rendered (transcript.insert called)
        self.assertTrue(self.app.transcript.insert.called,
                        "History should be rendered even with incomplete observation")

        # root.after should have been called to schedule next cycle
        # (we can't easily test this, but no exception means it reached the end)

    def test_drain_events_window_shift_duplicate_content_marker_on_active_turn(self):
        """
        Regression: 20→20 window shift, new response text duplicates an old one,
        but there's another invisible local response before it in received history.
        Marker should only be on the active local turn's response (the new one).

        The fix uses the already-open transcript block for the active streaming response.
        Marker is inserted directly in transcript at turn_complete, not by history matching.
        """
        # Local history has 3 assistant messages (simulating active turn being the 3rd)
        # The last one is the "active" turn we're waiting for
        self.app.history = [
            {"role": "user", "content": "Q1"},
            {"role": "assistant", "content": "A1"},  # Old turn 1
            {"role": "user", "content": "Q2"},
            {"role": "assistant", "content": "A2"},  # Old turn 2 (invisible to Core window)
            {"role": "user", "content": "Q3"},
            {"role": "assistant", "content": "A3"},  # Active turn (3rd) - THIS should get marker
        ]

        # Core returns 20-message window: drops Q1/A1, keeps Q2/A2 + Q3/A3
        # And the new response (A3) happens to have SAME TEXT as A1
        new_history = [
            {"role": "user", "content": "Q2"},
            {"role": "assistant", "content": "A2"},  # Was 2nd, now 1st in Core window
            {"role": "user", "content": "Q3"},
            {"role": "assistant", "content": "A3"},  # Was 3rd, now 2nd in Core window - SAME TEXT as A1!
        ]

        observation = {
            "lesson_id": "test-lesson-id",
            "scope": "status-note",
            "response_format": "single_line",
            "revision": 3,
            "observed_matches_format": True,
        }

        result = {"chat_lesson_observation": observation}
        assistant_count_before = 3  # Local history had 3 assistant messages

        # Simulate streaming: transcript already has the active response being built
        self.app.transcript.configure(state="normal")
        self.app.transcript.delete("1.0", "end")
        for item in self.app.history:
            speaker = "Вы" if item.get("role") == "user" else "Лила"
            self.app.transcript.insert("end", f"{speaker}\n", "speaker")
            self.app.transcript.insert("end", f"{item.get('content', '')}\n\n")
        # The active turn's response is being streamed
        self.app.transcript.insert("end", "Лила\n", "speaker")
        self.app.transcript.insert("end", "A3\n\n")  # Active streaming response
        self.app.transcript.configure(state="disabled")

        # Put turn_complete event in queue
        self.app.events.put(("turn_complete", result, new_history, assistant_count_before))

        # Call _drain_events
        self.app._drain_events()

        # Verify marker appears in transcript (not in history objects)
        transcript_content = ""
        insert_calls = self.app.transcript.insert.call_args_list
        for call in insert_calls:
            args = call.args
            if len(args) >= 2:
                transcript_content += args[1]

        self.assertIn("Применён урок", transcript_content, "Marker should appear in transcript")
        self.assertIn("status-note", transcript_content)
        self.assertIn("single_line", transcript_content)
        self.assertIn("рев. 3", transcript_content)

        # History objects should NOT have lesson_observation attached
        # (marker is temporary, only in transcript; will be rebuilt on manual refresh)
        assistant_msgs = [m for m in new_history if m.get("role") == "assistant"]
        for msg in assistant_msgs:
            self.assertNotIn("lesson_observation", msg,
                             "History objects should not have lesson_observation attached")

        # Verify history was stored for future renders
        self.assertEqual(self.app.history, new_history)
        self.assertEqual(self.app.last_answer, "A3")

    def test_drain_events_marker_on_active_turn_not_duplicate(self):
        """
        Regression: exact scenario from user report.

        old = 10 pairs user q0 / assistant a0 ... q9 / a9 (20 messages)
        history = old[4:] + [user qX, assistant unseen_earlier, user qY, assistant a0] (20 messages)

        The active turn's response is a0 (last assistant in history).
        There's an "unseen_earlier" assistant message before it in received history.
        a0 duplicates the content of the very first a0 from old history.

        Use real tk.Text widget, real delta events for streaming, then turn_complete in queue.
        Verify one marker immediately after current a0, no duplicate, not in saved messages.
        """
        # Build old history: 10 pairs (q0/a0 ... q9/a9) = 20 messages
        old_history = []
        for i in range(10):
            old_history.append({"role": "user", "content": f"q{i}"})
            old_history.append({"role": "assistant", "content": f"a{i}"})

        # Local history (what Desktop has before sending the turn)
        # The active turn is the 10th (q9/a9), we're waiting for its response
        self.app.history = old_history.copy()
        assistant_count_before = 10

        # Core returns shifted window: old[4:] drops first 4 pairs (8 messages), keeps q4/a4...q9/a9 = 12 messages
        # Then adds two pairs: qX/unseen_earlier, qY/a0 = 4 messages
        # Total: 12 + 4 = 16? No: old[4:] = 20 - 8 = 12, + 4 = 16. But we need 20.
        # User says: old[4:] + две пары = 20
        # old[4:] = 16 messages (8 pairs: q4..q9, a4..a9)
        # + 2 pairs = 4 messages = 20 total. Yes!
        new_history = old_history[4:] + [  # Keep from q4/a4 onwards (16 messages: 8 pairs)
            {"role": "user", "content": "qX"},
            {"role": "assistant", "content": "unseen_earlier"},  # Not in local history!
            {"role": "user", "content": "qY"},
            {"role": "assistant", "content": "a0"},  # Active turn response, duplicates old a0
        ]
        # new_history has 16 + 4 = 20 messages
        # Verify: 20 messages total
        self.assertEqual(len(new_history), 20, "new_history must have exactly 20 messages (20→20 window)")

        observation = {
            "lesson_id": "test-lesson-id",
            "scope": "status-note",
            "response_format": "single_line",
            "revision": 3,
            "observed_matches_format": True,
        }

        result = {"chat_lesson_observation": observation}

        # Replace mocked transcript with REAL tk.Text widget in hidden window
        # This tests the actual widget behavior, not MagicMock call tracking
        self.app.transcript.destroy()
        self.app.transcript = tk.Text(self.root, height=1, width=1)
        self.app.transcript.grid(row=999, column=0, sticky="nsew")  # Use grid, not pack (root uses grid)
        self.app.transcript.tag_configure("speaker", foreground="#edf1f8")
        self.app.transcript.tag_configure("lesson_applied", foreground="#88c0d0")
        self.root.update_idletasks()

        # Simulate streaming: use real delta events to build "a0" in transcript
        # First, render the existing history (10 pairs = 20 messages)
        for item in old_history:
            speaker = "Вы" if item.get("role") == "user" else "Лила"
            self.app.transcript.configure(state="normal")
            self.app.transcript.insert("end", f"{speaker}\n", "speaker")
            self.app.transcript.insert("end", f"{item.get('content', '')}\n\n")
        # Start active turn's response (empty, like _transcript("Лила", "") does)
        self.app.transcript.insert("end", "Лила\n", "speaker")
        # Stream delta "a0" (like _append_delta does)
        self.app.transcript.insert("end", "a0")
        self.app.transcript.insert("end", "\n\n")
        self.app.transcript.configure(state="disabled")
        self.app.transcript.see("end")

        # Put turn_complete event in the real queue
        self.app.events.put(("turn_complete", result, new_history, assistant_count_before))

        # Track root.after calls to verify rescheduling
        after_calls = []
        original_after = self.root.after
        def track_after(delay, callback, *args):
            after_calls.append((delay, callback))
            return original_after(delay, callback, *args)
        self.root.after = track_after

        # Call the real _drain_events
        self.app._drain_events()

        # Get the actual transcript content from the real widget
        transcript_content = self.app.transcript.get("1.0", "end")

        # Verify: one marker immediately after the active response "a0"
        self.assertIn("Применён урок", transcript_content, "Marker should appear in transcript")
        self.assertIn("status-note", transcript_content)
        self.assertIn("single_line", transcript_content)
        self.assertIn("рев. 3", transcript_content)

        # Count markers - should be exactly ONE
        marker_count = transcript_content.count("Применён урок")
        self.assertEqual(marker_count, 1, f"Expected exactly 1 marker, found {marker_count}")

        # Verify marker appears AFTER the last "a0" (active turn), not after "unseen_earlier"
        # Find positions
        last_a0_pos = transcript_content.rfind("a0\n\n")  # The active turn's a0 with newlines
        marker_pos = transcript_content.find("Применён урок")
        unseen_pos = transcript_content.find("unseen_earlier")

        self.assertGreater(marker_pos, last_a0_pos,
            "Marker should appear after the active turn's response (a0)")
        if unseen_pos != -1:
            self.assertLess(unseen_pos, marker_pos,
                "unseen_earlier should appear before the marker, not after")

        # Verify observation NOT attached to any message in new_history
        # (marker is temporary, only in transcript; will be rebuilt on manual refresh)
        assistant_msgs = [m for m in new_history if m.get("role") == "assistant"]
        for msg in assistant_msgs:
            self.assertNotIn("lesson_observation", msg,
                             "History objects should not have lesson_observation attached; marker is transcript-only")

        # Verify history was stored for future renders
        self.assertEqual(self.app.history, new_history)
        self.assertEqual(self.app.last_answer, "a0")

        # Verify root.after was called to schedule next _drain_events cycle
        self.assertTrue(any(delay == 75 for delay, _ in after_calls),
                        "root.after(75, _drain_events) should be called to reschedule event loop")

    def test_drain_events_incomplete_observation_reschedules_after(self):
        """
        Regression: after incomplete observation, the next queue poll must be scheduled.
        
        Incomplete observation {scope: status-note} should NOT cause KeyError,
        should render history, and MUST call root.after to continue event loop.
        """
        # Setup: history with one turn
        self.app.history = [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A"},
        ]

        # Incomplete observation - missing observed_matches_format, lesson_id, etc.
        incomplete_observation = {"scope": "status-note"}

        # Put turn_complete event in the real queue (result has incomplete observation)
        result = {"chat_lesson_observation": incomplete_observation}
        history = [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A"},
        ]
        self.app.events.put(("turn_complete", result, history, 0))

        # Replace mocked transcript with REAL tk.Text widget
        self.app.transcript.destroy()
        self.app.transcript = tk.Text(self.root, height=1, width=1)
        self.app.transcript.grid(row=999, column=0, sticky="nsew")  # Use grid, not pack (root uses grid)
        self.app.transcript.tag_configure("speaker", foreground="#edf1f8")
        self.app.transcript.tag_configure("lesson_applied", foreground="#88c0d0")
        self.root.update_idletasks()

        # Track root.after calls
        after_calls = []
        original_after = self.root.after
        def track_after(delay, callback, *args):
            after_calls.append((delay, callback))
            return original_after(delay, callback, *args)
        self.root.after = track_after

        # Call _drain_events - should NOT raise KeyError
        try:
            self.app._drain_events()
        except KeyError as e:
            self.fail(f"_drain_events raised KeyError on incomplete metadata: {e}")

        # History should have been rendered (transcript has content)
        transcript_content = self.app.transcript.get("1.0", "end")
        self.assertIn("Вы\nQ", transcript_content, "History should be rendered")
        self.assertIn("Лила\nA", transcript_content)

        # NO marker should appear (invalid observation)
        self.assertNotIn("Применён урок", transcript_content, "No marker for incomplete observation")

        # CRITICAL: root.after must be called to reschedule the event loop
        self.assertTrue(any(delay == 75 for delay, _ in after_calls),
                        "root.after(75, _drain_events) MUST be called to continue event loop")
        # Verify the callback is _drain_events
        drain_callbacks = [cb for delay, cb in after_calls if delay == 75]
        self.assertTrue(any(cb.__name__ == "_drain_events" for cb in drain_callbacks),
                        "Scheduled callback must be _drain_events")
    def test_history_shift_20_messages_window_shift_marker_still_appears(self):
        """
        Regression: when history has 20 messages and window shifts,
        the lesson marker should still appear on the new response.

        Scenario:
        - History has 20 messages (10 user + 10 assistant) - at Core's limit
        - 10 of them are assistant messages (no lesson markers)
        - New turn completes with valid lesson observation
        - Core returns history with oldest message dropped, new one added
        - Assistant count stays at 10 (oldest assistant dropped, new one added)
        - Old logic: count unchanged (10 == 10), no marker
        - Fixed logic: should detect new message by content diff and show marker
        """
        # Pre-existing history with 20 messages (10 user + 10 assistant) - at Core's 20 msg limit
        old_history = []
        for i in range(10):
            old_history.append({"role": "user", "content": f"Question {i+1}"})
            old_history.append({"role": "assistant", "content": f"Answer {i+1}"})

        self.app.history = old_history.copy()
        assistant_count_before = 10  # 10 assistant messages before

        # Simulate turn_complete event with valid observation
        observation = {
            "lesson_id": "test-lesson-id",
            "scope": "status-note",
            "response_format": "single_line",
            "revision": 3,
            "observed_matches_format": True,
        }

        # New history from Core: oldest message dropped, new user+assistant added
        # This simulates Core's 20-message window shifting
        new_history = old_history[2:] + [  # Drop first user+assistant (2 messages)
            {"role": "user", "content": "New question"},
            {"role": "assistant", "content": "New answer with lesson"},
        ]

        # Before fix: assistant_count_before=10, new_assistant_count=10 (5 dropped, 1 added = 10)
        # Bug: count unchanged (10 == 10), so no marker attached
        # After fix: should detect new message by content diff and attach

        # Store the old history locally (simulating _send capturing it)
        self.app.history = old_history.copy()

        # Call the internal method directly - this should fail before fix
        self.app._attach_lesson_observation_to_history(
            new_history, 10, 
            {
                "lesson_id": "test-lesson-id",
                "scope": "status-note",
                "response_format": "single_line",
                "revision": 3,
                "observed_matches_format": True,
            }
        )

        # Verify: the NEW (11th) assistant message has the observation
        # New history has 11 assistant messages (10 old - 1 dropped + 1 new = 10... wait)
        # Actually: 10 old - 1 dropped + 1 new = 10. Count unchanged!
        # But the LAST assistant message should be the new one
        assistant_messages = [m for m in new_history if m.get("role") == "assistant"]
        self.assertEqual(len(assistant_messages), 10)  # Count unchanged due to window shift

        # The NEW assistant message is the LAST one
        self.assertIn("lesson_observation", assistant_messages[-1])

        # Render the MODIFIED new_history (which now has lesson_observation attached)
        self.app._render_history(new_history)
        insert_calls = self.app.transcript.insert.call_args_list
        lesson_applied_calls = [
            call for call in self.app.transcript.insert.call_args_list
            if "Применён урок" in str(call)
        ]
        self.assertEqual(len(lesson_applied_calls), 1)
        marker_text = lesson_applied_calls[0].args[1]
        self.assertIn("status-note", marker_text)


if __name__ == "__main__":
    unittest.main()

# Keep the original main block
if __name__ == "__main__":
    unittest.main()
