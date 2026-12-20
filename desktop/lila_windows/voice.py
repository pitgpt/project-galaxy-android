"""Local speech output through Windows System.Speech."""

import functools
import json
import os
from pathlib import Path
import subprocess


_SPEAK = """
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    try { $voice.SelectVoiceByHints(
        [System.Speech.Synthesis.VoiceGender]::Female,
        [System.Speech.Synthesis.VoiceAge]::Adult, 0,
        [Globalization.CultureInfo]::GetCultureInfo('ru-RU')
    ) } catch {}
    $voice.Speak([Console]::In.ReadToEnd())
} finally { $voice.Dispose() }
"""


def speak(text: str) -> None:
    if os.name != "nt":
        raise RuntimeError("Озвучивание доступно в Windows.")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", _SPEAK],
            input=text.encode("utf-8"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=100, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError("Windows не смогла озвучить ответ.") from None


def _vosk_local_path(model: Path) -> str:
    """Vosk's Windows native loader requires an ASCII path on this build."""
    original = str(model)
    if os.name != "nt" or original.isascii():
        return original

    import ctypes
    from ctypes import wintypes

    short_path = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
    short_path.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    short_path.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    length = short_path(original, buffer, len(buffer))
    if 0 < length < len(buffer) and buffer.value.isascii():
        alias = Path(buffer.value)
        try:
            if alias.is_absolute() and alias.samefile(model):
                return str(alias)
        except OSError:
            pass
    raise RuntimeError(
        "\u0420\u0430\u0441\u043f\u043e\u0437\u043d\u0430\u0432\u0430\u043d\u0438\u0435 Vosk: "
        "\u0440\u0430\u0441\u043f\u0430\u043a\u0443\u0439\u0442\u0435 \u0442\u0435\u0441\u0442\u043e\u0432\u0443\u044e \u0441\u0431\u043e\u0440\u043a\u0443 \u0432 "
        "\u043f\u0443\u0442\u044c \u0431\u0435\u0437 \u043a\u0438\u0440\u0438\u043b\u043b\u0438\u0446\u044b \u0438 \u0434\u0440\u0443\u0433\u0438\u0445 "
        "\u0441\u0438\u043c\u0432\u043e\u043b\u043e\u0432 \u0432\u043d\u0435 ASCII."
    )


@functools.lru_cache(maxsize=1)
def _load_recognizer_model():
    import vosk

    model = Path(os.environ["LOCALAPPDATA"]) / "LilaDesktop" / "models" / "vosk-model-small-ru-0.22"
    if not (model / "am" / "final.mdl").is_file():
        raise RuntimeError("Русская модель Vosk не установлена.")
    vosk.SetLogLevel(-1)
    return vosk.Model(_vosk_local_path(model))


def recognize_pcm(chunks, sample_rate: int) -> str:
    """Recognize in-memory PCM locally, returning only transcript text."""
    import vosk

    recognizer = vosk.KaldiRecognizer(_load_recognizer_model(), sample_rate)
    parts = []
    for chunk in chunks:
        if recognizer.AcceptWaveform(chunk):
            parts.append(json.loads(recognizer.Result()).get("text", ""))
    parts.append(json.loads(recognizer.FinalResult()).get("text", ""))
    return " ".join(part for part in parts if part).strip()


def dictate(stop) -> str:
    try:
        import sounddevice

        _load_recognizer_model()
    except (ImportError, OSError):
        raise RuntimeError("Пакеты локального распознавания речи не установлены.") from None
    try:
        device = sounddevice.query_devices(kind="input")
        sample_rate = int(device["default_samplerate"])
        blocksize = sample_rate // 10
        with sounddevice.RawInputStream(
            samplerate=sample_rate, blocksize=blocksize, channels=1, dtype="int16",
        ) as stream:
            def capture():
                for _ in range(120):
                    if stop.is_set():
                        return
                    samples, _overflowed = stream.read(blocksize)
                    yield bytes(samples)

            return recognize_pcm(capture(), sample_rate)
    except (ValueError, sounddevice.PortAudioError):
        raise RuntimeError("Windows не смогла открыть микрофон по умолчанию.") from None
