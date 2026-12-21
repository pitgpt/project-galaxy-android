"""Opt-in Windows voice and memory acceptance against an isolated Core.

The fixture directory must contain question.wav (the synthetic question) and
owner.token (a disposable local token). Seed the expected fact in another chat.
"""

from pathlib import Path
import os
import time
import tkinter as tk
from unittest.mock import patch
import wave
from uuid import uuid4
import unittest
from desktop.lila_windows.app import LilaDesktopApp
from desktop.lila_windows import playback



@unittest.skipUnless(os.name == "nt" and os.getenv("LILA_VOICE_ACCEPTANCE_PROFILE"),
                     "Requires an isolated Windows Core and synthetic voice fixtures")
class VoiceMemoryAcceptance(unittest.TestCase):
    def test_synthetic_dictation_recall_and_speech_output(self):
        import sounddevice

        suite = Path(os.environ["LILA_VOICE_ACCEPTANCE_PROFILE"])
        with wave.open(str(suite / "question.wav"), "rb") as source:
            assert source.getnchannels() == 1 and source.getsampwidth() == 2
            rate = source.getframerate()
            pcm = source.readframes(source.getnframes())

        class RecordedInput:
            def __init__(self, *, samplerate, blocksize, channels, dtype):
                assert (samplerate, channels, dtype) == (rate, 1, "int16")
                self.offset = 0

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, frames):
                block = pcm[self.offset:self.offset + frames * 2]
                self.offset += frames * 2
                return block.ljust(frames * 2, b'\0'), False

        def wait_for(predicate, seconds=15):
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                root.update()
                if errors:
                    raise AssertionError(errors)
                if predicate():
                    return
                time.sleep(0.03)
            raise AssertionError("Desktop did not complete the expected step: " + app.status.get())

        errors = []
        root = tk.Tk()
        root.withdraw()
        try:
            with patch("desktop.lila_windows.app.load_desktop_token", return_value=None), \
                 patch("desktop.lila_windows.app.messagebox.showerror", side_effect=lambda *args: errors.append(args)):
                app = LilaDesktopApp(root)
                app.core_url.set("http://127.0.0.1:18768")
                app.local_token.set((suite / "owner.token").read_text().strip())
                app._connect()
                wait_for(lambda: app.client is not None and not app.operation_busy)
                app.conversation_id = f'acceptance-voice-recall-{uuid4().hex}'
                assert not app.client.get_history(app.conversation_id)
                app.history = []
                app.last_answer = ''
                with patch.object(sounddevice, "query_devices", return_value={"default_samplerate": rate}), \
                     patch.object(sounddevice, "RawInputStream", RecordedInput):
                    app.dictation_button.invoke()
                    wait_for(lambda: app.dictation_stop is None, 25)
                transcript = app.message.get()
                assert "фонар" in transcript.casefold() and "маяк" in transcript.casefold(), transcript
                app.send_button.invoke()
                wait_for(lambda: bool(app.last_answer) and not app.operation_busy, 65)
                assert "кобалт" in app.last_answer.casefold().replace("ь", "") and "стекл" in app.last_answer.casefold(), app.last_answer
                assert any(item["role"] == "assistant" and item["content"] == app.last_answer for item in app.history)
                answer_file = suite / f"answer-{uuid4().hex}.wav"
                os.environ["LILA_ACCEPTANCE_WAVE_OUTPUT"] = str(answer_file)
                wav_script = playback._SPEAK.replace(
                    "$voice.Speak([Console]::In.ReadToEnd())",
                    "$voice.SetOutputToWaveFile($env:LILA_ACCEPTANCE_WAVE_OUTPUT)\n    $voice.Speak([Console]::In.ReadToEnd())",
                )
                with patch.object(playback, "_SPEAK", wav_script):
                    app.speech_button.invoke()
                    wait_for(lambda: not app.speaking, 20)
                with wave.open(str(answer_file), "rb") as answer:
                    duration = answer.getnframes() / answer.getframerate()
                    assert duration > 0.3
                print(f"Recognized: {transcript}; recalled: {app.last_answer}; SAPI audio: {duration:.2f} seconds")
        finally:
            root.destroy()
