import tempfile
import unittest
from pathlib import Path
from desktop.lila_windows.speech_settings import SpeechOptions, load_options, save_options, speech_environment


class SpeechSettingsTests(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            options = SpeechOptions("Microsoft Irina Desktop", -3, 72)
            self.assertEqual(load_options(path), SpeechOptions())
            save_options(options, path)
            self.assertEqual(load_options(path), options)
            self.assertEqual(speech_environment(options)["LILA_SPEECH_RATE"], "-3")

    def test_invalid_or_corrupt_settings_fall_back(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            for value in ('{', '[]', '{"rate": 99}', '{"voice": "\\n"}'):
                path.write_text(value, encoding="utf-8")
                self.assertEqual(load_options(path), SpeechOptions())
        for kwargs in ({"rate": True}, {"rate": -11}, {"volume": 101}, {"voice": "\n"}):
            with self.assertRaises(ValueError):
                SpeechOptions(**kwargs)
