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

PR #132 HEAD: `74f0b4ba3e1aa2eef8027dc6803f44948100e0ac`; Android CI #1028 completed successfully with 7/7 jobs.

PR #145 exact-head Android CI #1040 also passed the separate production-authenticated ComfyUI v0.46.0 CPU lifecycle job: one live test passed, including Redis quota handling and encrypted image history after backend restart. The test runs a CPU lifecycle/persistence path; it does not demonstrate SDXL text-to-image inference or GPU performance.

In Android CI #1040, the separate Live model E2E job ran the Ollama production-composition test successfully. Its llama.cpp build/server, ComfyUI runtime and live Android/Core steps were skipped. No physical Android device, user Windows machine or RTX 5060 Ti execution is claimed.

The ComfyUI integration remains a Draft-branch implementation. Refresh exact HEAD and keep CPU lifecycle, live Android/Core, SDXL GPU inference and physical-device verification as distinct acceptance gates.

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

Before claiming the product flow complete:
1. Exact-head CI is terminal and required jobs pass.
2. Android live E2E against Core and ComfyUI passes.
3. Request submission, duplicate retry, cancellation, lost response and process recovery are covered.
4. SQLCipher migration/reopen and encrypted media tests pass on the final integrated tree.
5. Physical Android device flow is validated and recorded separately from emulator CI.
