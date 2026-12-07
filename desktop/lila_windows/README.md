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

The **Озвучить ответ** button reads the latest assistant message using installed Windows voices. Speech synthesis runs locally.

## Tests

```powershell
python -m unittest discover -s desktop/lila_windows/tests -v
python -m compileall -q desktop/lila_windows
```

Tests use standard-library request/response fakes for deterministic contract checks. They do not claim a live Supabase/Core/provider or physical Windows GUI acceptance test.
