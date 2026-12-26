import unittest
from uuid import uuid4

from desktop.lila_windows.avatar import AvatarEngine


def event(kind, payload, version=1):
    return {"event_id": str(uuid4()), "version": version, "type": kind, "payload": payload}


class AvatarTests(unittest.TestCase):
    def setUp(self):
        self.engine = AvatarEngine(poses=frozenset({"greet"}), motions=frozenset({"idle", "pose"}))

    def test_duplicates_leave_revision_unchanged(self):
        smile = event("avatar.emotion", {"emotion": "happy", "intensity": 0.75})
        self.assertEqual(self.engine.apply_core_event(smile), "applied")
        self.assertEqual(self.engine.apply_core_event(smile), "duplicate")
        self.assertEqual((self.engine.state.emotion, self.engine.state.revision), ("happy", 1))

    def test_only_supported_pose_and_motion_apply(self):
        motion = event("avatar.action", {"action": "motion.set", "parameters": {"motion": "pose"}})
        self.assertEqual(self.engine.apply_core_event(motion), "asset_unavailable")
        pose = event("avatar.action", {"action": "pose.set", "parameters": {"pose_id": "greet"}})
        self.assertEqual(self.engine.apply_core_event(pose), "applied")
        self.assertEqual(self.engine.apply_core_event(motion), "applied")
        self.assertEqual((self.engine.state.motion, self.engine.state.pose_id), ("pose", "greet"))

    def test_invalid_or_os_directed_events_do_not_change_state(self):
        original = self.engine.state
        cases = [
            (event("avatar.emotion", {"emotion": "happy", "intensity": float("nan")}), "invalid"),
            (event("avatar.emotion", {"emotion": "happy", "intensity": True}), "invalid"),
            (event("avatar.emotion", {}, version=2), "unsupported"),
            (event("avatar.action", {"action": "window.focus", "parameters": {}}), "unsupported"),
            (event("avatar.action", {"action": "pose.set", "parameters": {"pose_id": "missing"}}), "asset_unavailable"),
        ]
        for message, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(self.engine.apply_core_event(message), expected)
                self.assertIs(self.engine.state, original)
