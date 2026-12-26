# Lila Desktop avatar research

## Sources and licenses

- [AIRI](https://github.com/moeru-ai/airi) has a [MIT license](https://github.com/moeru-ai/airi/blob/main/LICENSE). Its [Live2D model component](https://github.com/moeru-ai/airi/blob/main/packages/stage-ui-live2d/src/components/scenes/live2d/Model.vue) demonstrates a Pixi-based renderer. The project includes additional dependencies whose licenses must be checked separately.
- [Miru](https://github.com/kiyotakali/Miru) uses Apache-2.0 for its own code. Its [third-party notices](https://github.com/kiyotakali/Miru/blob/main/THIRD_PARTY_NOTICES.md) explicitly exclude Live2D Core and the Hiyori sample from that license.
- [Live2D SDK terms](https://www.live2d.com/en/sdk/license/) and [sample data terms](https://www.live2d.com/en/learn/sample/) apply separately to the runtime and model. Review the applicable terms before downloading, using or distributing them.

## Integration decision

Keep the existing Desktop shell and Core event reducer. Use the AIRI renderer structure as a reference for the local Cubism renderer. No AIRI code, model, SDK or network service is bundled in this change. If code is copied later, retain the applicable MIT notice and record its upstream revision.

The transparent Windows overlay currently renders an original diagnostic drawing for A0 shell testing. It is not the fixed-appearance Live2D avatar. A licensed runtime and one owner-approved model are still needed for A1, followed by motion, lifecycle and ecosystem acceptance. Core events cannot select files or execute commands.

## Native host and local bundle

The source now includes a Windows WebView2 host and an offline Cubism 4 scene. The host can load a local test page. Cubism Core R6 and Hiyori have been tested locally with an owner-approved evaluation bundle. The renderer adapts the changed render-order API and reports readiness only after a successful frame.

Build the host with the Microsoft WebView2 SDK. The download script pins the package and verifies SHA-512. Run these commands from the installed release's `desktop/lila_windows` directory or the source directory.

```powershell
$sdk = Join-Path $env:TEMP ('lila-webview-' + [guid]::NewGuid().ToString('N'))
.\Get-WebView2Sdk.ps1 -DestinationDirectory $sdk
.\Build-AvatarHost.ps1 -WebViewSdkDirectory $sdk -OutputDirectory (Join-Path $env:LOCALAPPDATA 'LilaDesktop\avatar-host')
```

The owner supplies a licensed Cubism runtime, compatible PixiJS 6 and pixi-live2d-display Cubism 4 browser builds, and one approved model under `%LOCALAPPDATA%\LilaDesktop\avatar`. Keep their notices and license terms with the assets. The runtime files must be named `runtime/pixi.min.js`, `runtime/live2dcubismcore.min.js` and `runtime/cubism4.min.js`. The loader serves only files referenced by the model manifest. It never downloads assets.

Example manifest shape, with names replaced by the actual model's names:

```json
{
  "version": 1,
  "look_id": "lila",
  "model": "character/lila.model3.json",
  "expressions": {"happy": "Smile"},
  "motions": {"idle": {"group": "Idle", "index": 0}},
  "poses": {}
}
```

Paths must use ASCII letters, digits, dots, underscores or hyphens. All model references must remain within the bundle and use supported file types. Start Desktop and use the avatar menu. Without a manifest the menu opens the clearly labelled diagnostic shell.


## Parameter controls and native verification

A bundle may optionally include `parameter_expressions` mapping emotion names to
Cubism parameter IDs and target values, and `walk_parameters` mapping IDs to
oscillation amplitudes. Use only parameters supported by the selected model.
Hiyori's upper-body oscillation is an evaluation motion, not a full-body walk.

Run the opt-in native test on Windows with locally licensed assets. Set
`LILA_HIYORI_EVALUATION` to the evaluation bundle directory and
`LILA_AVATAR_HOST` to the built host executable, then run

```powershell
python -B -m unittest desktop.lila_windows.tests.test_live2d_native -v
```

The test copies the bundle to a temporary directory, checks actual Cubism
parameter values in rendered frames, and closes its own host. It is skipped
in CI when licensed assets are unavailable. Do not commit SDK files or models.

## Original Lila portrait

Desktop includes an original, offline SVG portrait with silver hair, blue eyes
and gold accents. Select **Портрет Лилы** in Settings to show or hide it.
The portrait uses the same native window and Core event reducer as Live2D.
It supports blinking, breathing, head movement, six emotional states, two
poses and speech mouth movement. Walking is a gentle upper-body motion.
The SVG portrait is not a Cubism model. The separate **Аватар Live2D** menu
continues to use the locally supplied licensed bundle.

The native portrait test requires the built avatar host and
`LILA_AVATAR_HOST`. Run `python -B -m unittest desktop.lila_windows.tests.test_portrait -v`.
