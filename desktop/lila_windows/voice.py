"""Local speech output through Windows System.Speech."""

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
