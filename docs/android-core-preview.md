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

## Optional local Core authentication Preview (separate app)

The P0-B local-auth example is isolated and does not change Galaxy or the
Supabase Preview. It builds as `com.pitgpt.galaxy.localcorepreview`, with
no Supabase project configuration embedded and no local token in the APK.

Set `GALAXY_API_BASE_URL` to an explicitly trusted HTTPS Core origin, after
an operator has prepared a private authenticated route to a **disposable
Core installation**. Do not expose the existing loopback Windows service
to the public Internet or use cleartext HTTP for a phone token.

    gradle :app:assembleDebug -PgalaxyCorePreview=true -PgalaxyCoreLocalAuthPreview=true

The local token is issued with the existing Core `local_auth` CLI and
entered into the isolated Preview. Its owner is obtained from the server,
not typed or guessed; the Core must implement `/v1/lila/client-session`.
The optional remember checkbox encrypts the token via Android Keystore,
bound to the compiled HTTPS origin. Restore revalidates the token with
Core before any chat access; sign-out removes the local encrypted token.
The build containing an `.invalid` fixture origin disables login.
No legacy local conversations or profiles are shown in this mode.
After login, open **Диалог с Lila Core** or **Провайдеры и модели**.
Physical device installation, actual private HTTPS routing and native
Keystore acceptance need separate authorization and verification.


### Private HTTPS certificate (Local Core Preview only)

If the trusted Core endpoint uses a private CA instead of a public CA, the
operator may provide **only the public CA certificate** at build time:

    gradle :app:assembleDebug -PgalaxyCorePreview=true -PgalaxyCoreLocalAuthPreview=true -PgalaxyCorePrivateCaFile=/path/to/public-ca.pem

The configured Core origin still must be HTTPS, with a matching certificate
hostname/IP SAN. The generated Android network security configuration trusts
only that CA for that exact Core host, not subdomains, and keeps normal system
trust for unrelated destinations. No trust-all verifier, user-added system
certificate or cleartext fallback is introduced. Regular builds must reject
the private CA option and never retain its resource. Never supply the CA's
private key. The public certificate fingerprint can be verified separately.
See https://developer.android.com/privacy-and-security/security-config .
Native device verification of this trust config remains separate.
