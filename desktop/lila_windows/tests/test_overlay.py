import tempfile
import unittest
from pathlib import Path
from desktop.lila_windows.avatar_overlay import clamp_position, read_position, write_position


class OverlayPlacementTests(unittest.TestCase):
    def test_clamp_including_negative_monitor_coordinates(self):
        bounds = (-1920, 0, 1920, 1080)
        self.assertEqual(clamp_position(-1800, 25, 260, 340, bounds), (-1800, 25))
        self.assertEqual(clamp_position(3000, 2000, 260, 340, bounds), (1660, 740))
        self.assertEqual(clamp_position(-3000, -50, 260, 340, bounds), (-1920, 0))

    def test_position_roundtrip_and_invalid_data(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "position.json"
            self.assertIsNone(read_position(path))
            write_position(path, (-120, 45))
            self.assertEqual(read_position(path), (-120, 45))
            path.write_text('[true, 20]', encoding="utf-8")
            self.assertIsNone(read_position(path))
            path.write_text('{', encoding="utf-8")
            self.assertIsNone(read_position(path))
