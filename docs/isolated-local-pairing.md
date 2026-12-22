# Isolated Android + Desktop pairing without Supabase

This is a non-production acceptance path for the same local Lila Core on
Windows and one explicitly selected USB-connected Android or emulator.
The service binds loopback ONLY. Never expose the working Core, edit
firewall rules, copy user history, or install/replace an app without the
owner's authorization. All steps use a fresh stand; no model is loaded
by default.

## On the approved test computer

Use an existing private local directory as the parent. The tool refuses
an existing stand directory. Use the existing pinned Core Python runtime.

    python tools/isolated_local_pairing.py prepare --stage C:\Galaxy-Work\NewPairingStand --port 28443
    python tools/isolated_local_pairing.py serve --stage C:\Galaxy-Work\NewPairingStand --images

The created public CA is `core-ca.pem`; the local test token is in the
private `local-owner.token` file. Do not copy the latter or the TLS/storage
private keys into chat, APK, a repository, or another user account.
The CA private key is not persisted; the TLS certificate/key and
test DB remain in the private stand. The CA and leaf expire after seven
days, the local test token after a day. Use a new private stand when needed.
The service is foreground and closes with Ctrl-C. Reopen the same stand
to verify history. Configure a model/ComfyUI only as a separate approved
step; the blank Core does not call an engine during startup.

## Connect both clients

Desktop: from the matched Core and Desktop source root, first use the read-only preflight,
then open a separate window without writing installed-user settings or shortcuts:

    python tools/isolated_local_pairing.py desktop --stage C:\Galaxy-Work\NewPairingStand --check-only
    python tools/isolated_local_pairing.py desktop --stage C:\Galaxy-Work\NewPairingStand

The launcher reads the stand's local token privately, confirms the exact Core owner via HTTPS
and creates a fresh Desktop profile inside the stand only when opening a window. The running
Core must already be the isolated stand. No actual model call is made.
Alternatively, set Core URL to `https://127.0.0.1:28443`, choose the public
`core-ca.pem` in the local HTTPS CA field and use the stand's local token.
Check Settings → «Сверить учётную запись Core»; default subject
`local-owner` and the main conversation should match the Android client.

Android: after the owner authorizes a particular isolated emulator or
phone, list devices with `adb devices`, identify the exact serial,
check `adb -s SERIAL reverse --list` and avoid any existing mapping.
For a free port, create the temporary USB loopback route:

    adb -s SERIAL reverse tcp:28443 tcp:28443

This is not a public listener. Use that serial for all subsequent actions.
Build the distinct Local Core Preview from trusted source:

    gradle :app:assembleDebug -PgalaxyCorePreview=true -PgalaxyCoreLocalAuthPreview=true -PgalaxyApiBaseUrl=https://127.0.0.1:28443 -PgalaxyCorePrivateCaFile=C:/Galaxy-Work/NewPairingStand/core-ca.pem

Verify APK application ID `com.pitgpt.galaxy.localcorepreview`, certificate
and checksum; if an older differently signed Preview exists, stop rather
than uninstall or overwrite it. Never install over the working Galaxy app.
The app trusts the selected public CA only for the exact Core host and
still verifies the certificate/hostname. Enter the local token in the
app's protected input (optional Keystore remember); no Supabase sign-in.
Open the same Core main chat; test only synthetic messages and only with
authorized model resources. Verify native storage on the isolated fixture
before any work involving real data.

After finishing: terminate the stand process and remove ONLY the mapping
created for this test:

    adb -s SERIAL reverse --remove tcp:28443

Keep the private stand as agreed for later history/recovery testing.
This does not configure remote access over Wi-Fi/cellular, public Internet
or VPS. Such a deployment requires an explicitly approved private
network and certificate/identity design.
