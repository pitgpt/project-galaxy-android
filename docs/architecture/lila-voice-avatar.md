# Lila voice and avatar architecture

## Goal

Add optional voice interaction and an expressive avatar without coupling either capability to a specific language model or making text chat dependent on media services.

## Voice boundaries

- A character profile selects a voice by provider-neutral voice ID and stores user-facing preferences such as speaking rate and preferred language.
- A speech provider exposes capability discovery, synthesis or realtime session creation, cancellation, health status, and structured errors.
- Keep speech-to-text, text-to-speech, and realtime duplex conversation as distinct capabilities; providers may implement any subset.
- Audio permissions, microphone state, network state, and session lifecycle belong to the runtime, not the character identity.
- Streaming playback must support interruption, cancellation, and graceful return to text-only chat.
- Secrets and provider credentials are held by the secure provider settings layer; never put them in profile JSON or logs.

## Emotional delivery

- Represent delivery as bounded presentation hints (pace, pause, emphasis, prosody), not as claims about internal human feelings.
- Stable character behavior remains in the profile. Temporary conversational affect is ephemeral runtime state with expiry.
- User voice and accessibility settings take precedence over automatically selected delivery hints.
- If a provider cannot express a hint, ignore it safely rather than failing the response.

## Avatar boundaries

- Define an asset manifest with stable asset ID, format, dimensions, provenance/license, preview, and supported states.
- First milestone is a static portrait with deterministic states: idle, listening, thinking, speaking.
- Expressions are driven by explicit UI/runtime events; do not infer sensitive traits from the user's voice or image.
- Animation is optional, battery-aware, lifecycle-aware, and falls back to a static image when unsupported.
- Keep avatar rendering independent from chat message storage and model provider selection.

## Suggested implementation slices

1. Add provider-neutral voice capability contracts and fake-provider tests.
2. Add per-character voice selection and user settings UI.
3. Add playback/session lifecycle, interruption, permission, and text fallback.
4. Add avatar manifest and static portrait rendering.
5. Add deterministic expression state machine.
6. Add optional animation after lifecycle and battery tests.

## Acceptance criteria

- Text chat remains fully functional with no microphone permission and no voice provider.
- A provider failure never loses the text response or conversation history.
- Voice selection persists per character and survives app restart.
- Playback and recording can be stopped reliably when leaving a conversation.
- Avatar assets have documented provenance and a static fallback.
- Runtime tests cover permission denial, provider failure, interruption, and background/foreground transitions.

## Planned local companion integration (2026-12-11)

This supplement preserves the original voice/avatar specification from feature/lila-voice-avatar-foundation (source blob 101eeb20a8e5fdb740106f98e562f0857b9cc5be). It is a proposal, not a feature implementation. Reconcile this document if the original feature branch is merged later.

See [Research & Reuse Registry](../research/REUSE_REGISTRY.md) (AIRI-01–04) and the [Roadmap §4.1](https://chatgpt.com/space/page_b40d10df5c5081918a95eb6b2b94f288). After Gate B, keep the current Desktop shell and authenticated Core API, not AIRI's entire UI framework.

- Audio: microphone → VAD → local faster-whisper → semantic endpoint judge (bounded timeout, VAD fallback) → final authenticated text turn with existing conversation_id → streamed response → sentence/phrase segmentation → local TTS → playback. Evaluate Russian speech quality and local model/voice licensing; Kokoro is only a candidate.
- Cancellation: bind input, text stream, audio queue and playback to turn_id; interruption cancels production and playback, drops late segments, and preserves text fallback. On STT/TTS failure, no conversation loss.
- Optional retrieval experiment: owner-scoped read-only prefetch during partial STT, abort stale work; recompute final retrieval from final transcript. No early actions, writes, or cloud egress. Measure against baseline and keep disabled unless beneficial.
- Presentation: keep static fallback, then one Live2D asset with idle/listening/thinking/speaking + audio envelope lipsync, then VRM. Both use the same validated event contract. No raw model-generated script execution. Asset manifest retains provenance, license and SDK restrictions.
- Acceptance on target Windows: offline text→voice→text in one conversation; real Russian speech, interruption, cancellation and restart; measure end-of-turn to first audible output and peak RAM/VRAM with local LLM. Confirm disable/fallback and asset swap do not mutate history, identity or memory.
