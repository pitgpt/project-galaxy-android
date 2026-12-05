# Lila Windows Desktop (MVP)

This client connects to the existing Galaxy Core and Supabase project. It does not contain a second Core or provider credentials.

## Run

Use Windows with Python 3.13 or newer and Tkinter installed. From the repository root:

```powershell
python -m desktop.lila_windows.app
```

Enter the Galaxy Core URL, Supabase project URL, Supabase publishable/legacy anon key, and Galaxy account credentials. HTTPS is required for remote services; plain HTTP is accepted only for localhost development.

The access token is kept in process memory and is never written to disk. The password field is cleared after sign-in. Provider API keys are managed by Core and are never downloaded by this client. The shared conversation ID uses the same owner partition and stable-ID algorithm as Galaxy Android (`galaxy.default`).

The client supports authenticated streaming turns with idempotent retry, the last 20 shared history messages, selection among enabled owner-managed provider configurations, and authenticated search/delete operations against the shared memory API. A model's selectable ID is the configured model ID returned by Core; discovery and provider editing stay in the existing Core/Android provider settings.

## Tests

```powershell
python -m unittest discover -s desktop/lila_windows/tests -v
python -m compileall -q desktop/lila_windows
```

Tests use standard-library request/response fakes for deterministic contract checks. They do not claim a live Supabase/Core/provider or physical Windows GUI acceptance test.
