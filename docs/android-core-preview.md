# Galaxy Core Preview

This is a test-only Android installation for the text dialogue in P0-B.
It installs beside Galaxy as `com.pitgpt.galaxy.corepreview` and appears
as **Galaxy Core Preview**. Its Android data is separate. Its sign-in
callback is `galaxy-core-preview://auth`, not Galaxy's `galaxy://auth`.

## Build locally from a trusted checkout

Use the trusted HTTPS origin of a test Lila Core and the Supabase
project it accepts. Use a confirmed test account and a **publishable**
Supabase key; never put a server key, access token or password into an
APK or a commit. Do not configure this build against a working database.

Set `GALAXY_API_BASE_URL`, `SUPABASE_URL`, and
`SUPABASE_PUBLISHABLE_KEY` in the local build environment, then run:

```sh
gradle :app:assembleDebug -PgalaxyCorePreview=true
```

Before installation, use `apkanalyzer manifest application-id` on
`app/build/outputs/apk/debug/app-debug.apk` and check for the exact ID
`com.pitgpt.galaxy.corepreview`. Without the preview flag, this command
builds the regular app instead. Do not combine `galaxyCorePreview` with
`galaxyP0aIsolatedTest`: the latter is a separate debug package for the
SQLCipher migration test, not the signed-in chat Preview. In the combined
source tree, both packages use encrypted Room storage, but their Android
application IDs and data directories remain separate.

## One end-to-end check

1. On a disposable emulator, open **Galaxy Core Preview** and sign in
   with the confirmed test account. Open **ДИАЛОГ С LILA CORE**.
2. Send one unique test message. Verify a reply appears with the expected
   test provider/model label.
3. Reopen the dialogue after restarting the app. Verify one user message
   and one reply are restored from Core without resending.

Using a deterministic test provider checks transport and history,
not a real language model. A chat against a real provider is a separate
product check. This APK must not be used to replace the production app.
