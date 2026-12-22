# Lila Windows Desktop (MVP)

This client connects to the existing Galaxy Core. The local path uses a Core-issued bearer token, loopback and no cloud credentials.

## Run

Use Windows with Python 3.13 or newer and Tkinter installed. From the repository root:

```powershell
python -m desktop.lila_windows.app
```

For the deployed Windows service, leave Core at http://127.0.0.1:18766 and enter the local bearer token in the masked Core token field. A manually entered token stays in memory for the session. A provisioned Desktop token is stored under the Windows profile with DPAPI and is sent only to the deployed default Core address. Use the model picker to send the next turn with a specific model or leave the Core default selected. The existing Supabase sign-in remains available by leaving the local token empty and supplying the Supabase fields.

The decrypted token is kept in process memory. The password field is cleared after sign-in. Provider API keys are managed by Core and are never downloaded by this client. The shared conversation ID uses the same owner partition and stable-ID algorithm as Galaxy Android (`galaxy.default`).

The client supports authenticated streaming turns with idempotent retry, the last 20 shared history messages, selection among enabled owner-managed provider configurations, and authenticated search/delete operations against the shared memory API. A model's selectable ID is the configured model ID returned by Core; discovery and provider editing stay in the existing Core/Android provider settings.

Open **Общая память** from settings to search active, disputed, superseded or archived records. **Источники и версии** opens the original messages and earlier text. **Исправить** saves new wording through Core, and **В архив** / **Активировать** move records out of and back into recall. The expanded controls require a Core build with the long-term memory API.

The **Озвучить ответ** button reads the latest assistant message using installed Windows voices. Speech synthesis runs locally.

## Install and update on Windows

From a clean checkout, run:

```powershell
.\desktop\lila_windows\Install-LilaDesktop.ps1 -Release (git rev-parse --short HEAD) -Launch
```

The installer stages each version under the current Windows profile and updates the **Lila Desktop** shortcut in Start. To update an open app, close it and start it again from the shortcut. Each version has its own files. The provisioned Windows-user-protected credential and speech resources remain outside release folders.

For optional Russian dictation, use a dedicated virtual environment and the [official small Vosk Russian model](https://alphacephei.com/vosk/models):

```powershell
$desktop = Join-Path $env:LOCALAPPDATA 'LilaDesktop'
python -m venv (Join-Path $desktop 'speech')
& (Join-Path $desktop 'speech\Scripts\python.exe') -m pip install -r .\desktop\lila_windows\requirements-speech.txt
```

Extract the model archive so that `%LOCALAPPDATA%\LilaDesktop\models\vosk-model-small-ru-0.22\am\final.mdl` exists, then run the installer again. **Микрофон** starts a local recording and **Стоп** ends it early. The transcript appears in the input box for review before sending. Audio is processed in memory and stays on this PC.

## Tests

```powershell
python -m unittest discover -s desktop/lila_windows/tests -v
python -m compileall -q desktop/lila_windows
```

Tests use standard-library request/response fakes for deterministic contract checks. They do not claim a live Supabase/Core/provider or physical Windows GUI acceptance test.


### Voice memory acceptance on Windows

Run the optional `test_voice_memory_acceptance.py` from the speech environment
with an isolated Core listening on port 18768. Set
`LILA_VOICE_ACCEPTANCE_PROFILE` to a private fixture directory containing the
test owner's `owner.token` and a synthetic mono 16-bit `question.wav` asking
“Из чего сделан фонарь маяка?”. In a separate synthetic chat for that owner,
seed the fact that the lighthouse lantern is made of cobalt glass.
The test supplies the WAV through the audio capture interface, uses the
installed Russian Vosk model, sends the recognized question through Desktop,
and directs Windows SAPI into a new answer WAV in the fixture directory.
## Agent tasks

After connecting to Core, open **Задачи** from the main window. Select a workspace configured by the Core operator, enter the goal and expected deliverable, and choose a verification check for each required path. Use `.` for the workspace root. Choose A0 for a plan, A1 for read-only inspection, or A2 for the fixed Python syntax check or creation of a new empty file.

The window displays the proposed plan, exact argument paths, progress, evidence and event history. Authorize the displayed digest only after reviewing its scope. The same Core connection and credentials serve chat and tasks. Closing the window leaves execution and recovery with Core.

### Optional recovery from a previous Desktop process

An isolated harness may pass `cold_saved_attempt` to `LilaDesktopApp` and pair it
with a loopback Core explicitly composed with a provisioned recovery installation.
The callback must return an already persisted `RecoveryAttempt` or `None`.
A click checks the current Core context and reads the exact receipt; it does not
submit a turn, change the route, or modify the attempt. The result is displayed
only for the same live Desktop view, session, and saved attempt, in a separate
preview that does not append to chat history. Clearing the screen or changing
chat removes the preview. The standard
launcher, installer, and production Core configuration do not enable this pilot.

### Изображения Core (P1)

В меню «Настройки → Изображения текущего чата» можно открыть историю изображений
именно выбранного диалога, перейти к более ранним записям и посмотреть готовый PNG.
Core должен быть запущен с явным разрешением P1. Desktop проверяет размер и SHA-256,
не хранит изображение на диске и закрывает окно при смене чата или подключения.
Явный запуск создаёт один запрос. При неопределённом исходе Desktop хранит его ключ
в памяти текущего входа и предлагает только сверить запись Core, не повторяет POST.
После перезапуска Desktop доступна история Core; ключ не хранится на диске.

Кнопка «ComfyUI» открывает настройки того же Core (адрес, сохранённый ключ без его
отображения, workflow JSON или шаблон SDXL). Сохранение и проверка связи запускаются
только нажатием кнопки. Проверка не генерирует изображение.

Меню «Сверить учётную запись Core» показывает фактического владельца и основной
диалог из текущей авторизованной сессии, не переключая старую историю при несовпадении.

Для изолированного Core с частным HTTPS сертификатом можно указать один публичный CA
в PEM/DER в настройках подключения. Только локальный Core на loopback, проверка
имени хоста и цепочки остаётся обязательной, приватный ключ принимать нельзя.
