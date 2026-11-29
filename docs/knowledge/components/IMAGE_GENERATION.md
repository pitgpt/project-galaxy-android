# Component: Image Generation

## Product responsibility

Image generation is a specialized multimodal service integrated into the active Galaxy/Lila conversation. It is not a separate conversation owner and not a general agent task orchestrator.

## Current main status

The base main commit does not contain an end-to-end ComfyUI generation feature. The ComfyUI runtime, durable jobs, conversation panel and encrypted image pipeline are developed in Draft PR #132 and its parent integration stack.

## PR #132 scope

The PR is stacked on the exact PR #130 integration head and adds:
- provider-neutral image-generation request/result contracts;
- ComfyUI API client, endpoint selection, connection probe and runtime;
- encrypted ComfyUI connection/workflow settings;
- bounded workflow JSON import;
- durable Galaxy request IDs and ComfyUI prompt/job correlation;
- queued-only cancellation semantics;
- Room/SQLCipher persistence for request/job/image metadata;
- EncryptedMediaStore for image bytes;
- image panel and settings UI in Galaxy Android;
- migration, crash/recovery and end-to-end tests;
- Core image provider client and same-conversation history integration.

Legacy database/key files from older branches were not copied; the PR explicitly builds on the #130 encrypted storage and composition boundaries.

## State and verification snapshot

PR #132 provides the ComfyUI API/runtime, bounded workflow import, durable request/job correlation, Room/SQLCipher persistence, encrypted media and same-conversation Android UI. PR #145 extends the live Android/Core acceptance path.

On PR #145 exact HEAD `941ca2d42ada829a3fe54d2836dbbb61d5c2f87c`, Android CI #1050 passed 7/7 jobs. The live API 33 Android E2E submitted a ComfyUI v0.46.0 CPU job using deterministic EmptyImage → SaveImage at 64×64 in the same conversation as Ollama/llama.cpp turns. It verified completed job state, same-conversation history, PNG signature/dimensions/SHA-256, SQLCipher integrity/WAL, per-message identity revision after independent Room/SQLCipher reopen, and AES-GCM media readback.

Backend CI #168 passed 325 tests (2 skipped). Its image lifecycle regression suite covers:
- queued-only cancellation; running jobs are not globally interrupted;
- ambiguous post-send submission is never blindly resubmitted;
- duplicate idempotency returns the same job;
- prepared/queued/result-pending jobs recover after service restart;
- encrypted result/history persistence and recovery grace handling.

The Android settings UI already builds the validated `lila.sdxl.v1` workflow from a discovered/entered checkpoint name. The Windows live harness `scripts/lila-comfyui-live-e2e.ps1` can require that workflow ID and exact checkpoint. This is a real ComfyUI CPU API and persistence test plus unit/regression coverage, not SDXL text-to-image inference or RTX 5060 Ti performance. No user-Windows or physical Android run is claimed. PR #145 and PR #132 remain Draft branches, not main integration.

The remaining environment acceptance gates are SDXL on the user's Windows/RTX 5060 Ti, physical-device migration/backup/restore and inline image display/history. CI has not run against user data or hardware.

## Reliability requirements

- Every local request has a durable request identity before/with provider submission.
- Preserve correlation when ComfyUI returns a prompt ID.
- Do not use global interrupt for cancellation; only a Galaxy-owned queued job can be cancelled.
- Do not blindly resubmit ambiguous provider requests.
- Job writes must be owner-scoped and recoverable after process restart.
- Image bytes and credentials must remain inside encrypted/protected storage boundaries.
- Result metadata should be linked to the originating conversation and owner.
- Workflow imports must be bounded and validated; endpoint/network controls must resist SSRF and DNS rebinding.
- Keep job lifecycle distinct from future Agentic Runtime task lifecycle.

## Acceptance gates

1. Exact-head CI on PR #145 HEAD `941ca2d`: PASS — Backend #168 (325 passed, 2 skipped) and Android #1050 (7/7 jobs).
2. Android live E2E against Core and ComfyUI: PASS on API 33 emulator; CPU EmptyImage 64×64 only.
3. Request submission, idempotent replay and same-conversation history: covered by live E2E. Queued-only cancellation, duplicate idempotency, ambiguous post-send non-retry and service-restart recovery: covered by passing backend regression tests in #168; physical-device lifecycle acceptance remains open.
4. SQLCipher integrity/WAL, per-message identity revision, independent database reopen and encrypted media readback: PASS in emulator E2E. Physical migration and backup/restore remain open.
5. Physical Android device flow: OPEN.
6. SDXL inference with a real checkpoint on RTX 5060 Ti: OPEN.
