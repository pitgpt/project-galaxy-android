# ADR-0003: Lila Desktop is a client and presentation surface

**Status:** accepted product/architecture direction; implementation not started  
**Date:** 2026-11-28  
**Related:** Draft PR #117, ADR-0001, docs/architecture/LILA_CORE_ARCHITECTURE.md

## Context

A Windows avatar/desktop application is useful, but it must not become a second source of Lila identity, conversation history, memory, provider routing or agent authorization. The Desktop renderer also must not receive arbitrary executable instructions from a model.

## Decision

Lila Desktop is a separate Windows client that uses the shared Lila Core. Its responsibilities are desktop shell/window lifecycle, chat presentation, avatar rendering and validated client-side interaction.

The first avatar milestone is visual-first with one fixed, approved Live2D 2D appearance. The appearance is configured locally and has no runtime look gallery or appearance-generation workflow in the MVP.

Chat window and avatar overlay are separate windows. Avatar state is limited to explicit, validated visibility, position, emotion, motion and allow-listed pose state. Core may send versioned declarative avatar events; it does not send arbitrary renderer code, filesystem paths or unrestricted commands.

Tauri 2 is a candidate for a Windows proof-of-concept, not an approved production framework. Transparent WebView hit-testing, overlay click behavior and drag interactions must be proven on Windows before final selection.

## Consequences

- Desktop remains replaceable and shares Core identity/context with Android.
- Avatar Engine is presentation only; it does not own personality, history or memory.
- Asset bundles are versioned and referenced through opaque IDs/manifests.
- The visual MVP excludes voice, listening and autonomous computer actions.
- A future Desktop Agent requires separate pairing, scoped grants, policy checks, sandboxing and audit.

## Verification state

PR #117 provides product and technical documentation; its recorded CI run #577 passed, but that is not Windows runtime verification. No executable Desktop application or Windows overlay proof-of-concept is claimed.
