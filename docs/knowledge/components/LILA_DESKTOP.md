# Component: Lila Desktop

## Product boundary

Lila Desktop is planned as a separate Windows client for the shared Lila Core. It may show a normal chat window and an optional transparent avatar overlay. It is not a second Core, memory owner, model router or independent persona.

The planned repository boundary is separate from project-galaxy-android. No Desktop product code should be placed in the Android Gradle module.

## MVP direction

The current product decision in Draft PR #117 is visual-first:
- fixed approved Live2D 2D appearance for the first avatar milestone;
- show/hide overlay;
- move/reposition avatar;
- idle / small motion and allow-listed emotion/pose changes;
- chat shell is a separate window;
- avatar may remain visible when chat is minimized;
- no speech/listening, autonomous decisions or arbitrary computer actions in the visual-only first release.

## Rendering responsibilities

Separate:
- Desktop shell: window lifecycle, tray/menu, overlay, positioning and local preferences;
- Avatar Engine: asset loading, compositing, state machine and rendering;
- chat client: Core conversation and image-generation APIs;
- Core event adapter: validates versioned emotion/pose/motion events before applying them.

The model must never send raw HTML/JS/CSS, filesystem paths or arbitrary commands to the renderer. Asset resolution uses a versioned manifest and opaque IDs.

## Technology status

Tauri 2 is a candidate for the Windows shell proof-of-concept, not an approved production commitment. The critical unresolved question is transparent WebView pixel hit-testing and correct click-through while retaining draggable avatar interaction. A real Windows proof-of-concept must answer this before framework selection. Live2D runtime licensing, redistribution and Windows integration also require validation.

## Integration with Lila Core

Desktop receives the same authenticated Core identity, context and versioned avatar events as Android. Avatar rendering is presentation; personality, history, memory and model selection remain in Core.

A later Desktop Agent may expose local workspace execution, but only after Core task protocol, Policy Gate, explicit pairing, scoped grants, sandboxing and audit are implemented. The visual MVP does not authorize local autonomous actions.

## Current status

- Product/technical documents: open Draft PR #117.
- Exact-head Android CI run #577 passed, but that is not a Windows runtime test.
- No executable Desktop application, Windows overlay prototype or packaged installer is claimed in this repository snapshot.
- A fresh repository search under owner `pitgpt` for `lila` found no separate Desktop repository as of 2026-11-28. PR #117 remains a documentation/foundation Draft in the Android repository; no Desktop product code or new repository was created.
- Desktop remains deferred until the shared Core identity/history/provider contract is stable and a real Windows overlay proof-of-concept is available.
