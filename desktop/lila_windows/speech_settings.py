"""Local Windows speech options. No network or credentials are used."""
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import subprocess
import tempfile


@dataclass(frozen=True)
class SpeechOptions:
    voice: str = ""
    rate: int = 0
    volume: int = 100

    def __post_init__(self):
        if not isinstance(self.voice, str) or len(self.voice) > 256 or any(ord(c) < 32 for c in self.voice):
            raise ValueError("Invalid voice")
        if type(self.rate) is not int or not -10 <= self.rate <= 10:
            raise ValueError("Invalid rate")
        if type(self.volume) is not int or not 0 <= self.volume <= 100:
            raise ValueError("Invalid volume")


def settings_path() -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / "LilaDesktop" / "speech-settings.json"


def load_options(path: Path | None = None) -> SpeechOptions:
    try:
        data = json.loads((path or settings_path()).read_text(encoding="utf-8"))
        return SpeechOptions(**data)
    except (OSError, ValueError, TypeError, KeyError):
        return SpeechOptions()


def save_options(options: SpeechOptions, path: Path | None = None) -> None:
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            name = file.name
            json.dump(asdict(options), file, ensure_ascii=False)
        os.replace(name, path)
        name = None
    finally:
        if name is not None:
            Path(name).unlink(missing_ok=True)


def powershell_path() -> Path:
    return Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"


_LIST_VOICES = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $items = @($s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object {
        @{ name = $_.VoiceInfo.Name; culture = $_.VoiceInfo.Culture.Name }
    })
    ConvertTo-Json -InputObject $items -Compress
} finally { $s.Dispose() }
"""


def list_voices() -> list[tuple[str, str]]:
    if os.name != "nt":
        raise RuntimeError("Озвучивание доступно в Windows.")
    try:
        result = subprocess.run(
            [str(powershell_path()), "-NoProfile", "-NonInteractive", "-Command", _LIST_VOICES],
            capture_output=True, timeout=15, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        items = json.loads(result.stdout.decode("utf-8-sig"))
        return [(item["name"], item["culture"]) for item in items]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        raise RuntimeError("Не удалось получить список голосов Windows.") from None


_SPEAK_CONFIGURED = """
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    if ($env:LILA_SPEECH_VOICE) {
        $voice.SelectVoice($env:LILA_SPEECH_VOICE)
    } else {
        try { $voice.SelectVoiceByHints(
            [System.Speech.Synthesis.VoiceGender]::Female,
            [System.Speech.Synthesis.VoiceAge]::Adult, 0,
            [Globalization.CultureInfo]::GetCultureInfo('ru-RU')
        ) } catch {}
    }
    $voice.Rate = [int]$env:LILA_SPEECH_RATE
    $voice.Volume = [int]$env:LILA_SPEECH_VOLUME
    $voice.Speak([Console]::In.ReadToEnd())
} finally { $voice.Dispose() }
"""


def speech_environment(options: SpeechOptions) -> dict[str, str]:
    return dict(os.environ, LILA_SPEECH_VOICE=options.voice,
                LILA_SPEECH_RATE=str(options.rate), LILA_SPEECH_VOLUME=str(options.volume))
