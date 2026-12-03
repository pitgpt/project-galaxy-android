# Android image-generation reuse audit

**Date:** 2026-12-03  
**Target:** Project Galaxy / Lila Core Android image generation  
**Reference implementation:** PR #132, `feature/galaxy-lila-comfyui-full-integration`  
**Audit branch:** `research/android-image-generation-reuse-audit`

## Executive summary

Do not start a parallel Android image-generation app or reimplement the ComfyUI client. Galaxy already has a large, provider-neutral image-generation integration in Draft PR [#132](https://github.com/pitgpt/project-galaxy-android/pull/132), stacked on provider management PR [#130](https://github.com/pitgpt/project-galaxy-android/pull/130).

The audited PR #132 contains 136 changed files (roughly 23k additions) and already adds:
- Core image-generation request, capability, status and result contracts.
- ComfyUI API transport/runtime, connection validation, explicitly mapped workflow templates, checkpoint discovery and bounded workflow JSON import.
- Durable job/request correlation, status recovery and queued-only cancellation semantics.
- Room/SQLCipher job and request persistence; generated image metadata and encrypted binary storage.
- Compose generation panel and ComfyUI settings UI in the Lila conversation.
- Image history sync with Lila Core, bounded result import and regression/instrumentation coverage.
- Provider-neutral Core image generation API and server-side owner/conversation history integration.

PR #132 documents exact-head Android CI success (6/6 jobs) on its current recorded HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`. This is branch/CI evidence, not physical-device acceptance or general-purpose local-model validation. PR remains Draft and open.

## Reference projects and what to reuse

| Project | Reuse value | Recommended treatment |
|---|---|---|
| [ComfyChair](https://github.com/legal-hkr/comfychair) | Excellent native Compose/Material 3 UX reference: prompt library, queue actions, dynamic workflow fields, model/LoRA menus, source-media flow, gallery/result reuse, node graph browser/editor, server profiles and auth | Study interaction patterns and state model. Do not copy GPL-3.0-only source into Galaxy without a deliberate licensing decision |
| [SDAI-KMP](https://github.com/ShiftHackZ/SDAI-KMP) | Provider capability matrix, provider discovery/selection, local-vs-remote routing, device readiness/benchmarking, storage/network usage, shared generation UI | Architectural reference only. AGPL-3.0-only source is not a casual code-reuse candidate |
| [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) | Existing C/C++ inference engine; broad SD/SDXL/Flux/Qwen Image/Z-Image and newer image/video families, LoRA/ControlNet/IP-Adapter, GGUF and multiple compute backends | Best native-runtime candidate. MIT license permits integration subject to preserving notices; pin a commit and audit transitive dependencies/build flags/model formats. API is active and may change |
| [Nightmare Mobile](https://github.com/AbrahamPaulJ/nightmare-mobile) | Useful mobile inference, memory scheduling, model gating and touch-node-graph research; demonstrates real Snapdragon/NPU constraints | Do not transplant app/backend code into a product distributed commercially: repository license is CC BY-NC 4.0. Study behavior and separately review dependencies |
| [Stable Diffusion Sketch](https://github.com/jordenyt/stable_diffusion_sketch) | Creative input workflow: sketch, source image, reference/inpaint, project grouping, progress and ComfyUI workflow selection | UX reference. GPL-3.0 source requires licensing review before reuse |

## Existing Galaxy code to extend rather than duplicate

On PR #132 branch:
- Core contracts: `app/src/main/java/com/pitgpt/galaxy/core/model/ImageGeneration.kt`
- Provider boundary: `app/src/main/java/com/pitgpt/galaxy/core/repository/ImageGenerationProvider.kt`
- ComfyUI transport/API and workflow template: `app/src/main/java/com/pitgpt/galaxy/data/providers/comfyui/ComfyUiApiClient.kt`
- ComfyUI provider/runtime: `app/src/main/java/com/pitgpt/galaxy/data/providers/comfyui/ComfyUiImageGenerationProvider.kt`
- Encrypted provider/workflow settings: `app/src/main/java/com/pitgpt/galaxy/data/providers/EncryptedProviderStore.kt`, `ComfyUiSavedSettings.kt`, `ProviderSettingsRepository.kt`
- Bounded workflow import and SDXL starter graph: `app/src/main/java/com/pitgpt/galaxy/ui/ComfyUiWorkflowImport.kt`
- ComfyUI setup screen: `app/src/main/java/com/pitgpt/galaxy/ui/ComfyUiSettingsScreen.kt`
- Conversation generation panel: `app/src/main/java/com/pitgpt/galaxy/ui/ImageGenerationPanel.kt`
- Existing encrypted result/history path: `GeneratedImageRepository`, `EncryptedMediaStore`, Room/SQLCipher job and image entities.

The ComfyUI adapter currently relies on explicit workflow mappings; it does not pretend arbitrary imported node graphs are automatically understood by Core. The provider reports reference-image support as false, and its cancellation contract is queued-only. Keep these honest capability declarations.

## Gaps confirmed from the audited branch

1. **Prompt preset library** — save, tag, search, favorite and reuse positive/negative prompt pairs. ComfyChair has a mature UX pattern; Galaxy should implement its own small Room-backed feature integrated with existing encrypted storage and owner/conversation scope.
2. **Dynamic workflow field/capability discovery** — expose only parameters a chosen workflow actually supports. Build on current explicit mapping and bounded JSON import; do not infer node IDs from arbitrary graph shapes or send unvalidated workflow JSON.
3. **Model and LoRA selection UX** — discover supported checkpoint/LoRA catalogs from the connected server, cache bounded metadata, and surface per-workflow choices. Do not add a separate provider catalog or settings store.
4. **Source-media workflow** — allow choosing an existing encrypted Galaxy asset or server-side input without unnecessary upload; add reference/img2img/inpaint capabilities only when the selected workflow advertises and validates them.
5. **Native local inference** — not delivered by PR #132. Add a separate provider adapter backed by stable-diffusion.cpp only after Android NDK/ABI, model loading, memory bounds, cancellation, process lifecycle, and license/dependency checks are validated. Keep it independent of ComfyUI and the cloud Core API.

## Recommended sequence

### P0 — Preserve and validate current integration
- Keep PR #132 and its provider/settings base intact; avoid another ComfyUI client or image-history store.
- Treat its exact-head CI as existing evidence; rerun CI after any changes and keep PR Draft until physical device and live local server checks are done.

### P1 — Add a native prompt preset library
- New Core contract + Room entity/DAO/repository/use cases; encrypted DB already used by the integration.
- Fields: preset ID, owner scope, optional character/conversation scope, title, positive prompt, negative prompt, tags, favorite flag, timestamps.
- UI: save current prompt, browse/search/filter, apply preset, edit/delete with confirmation.
- Tests: scope isolation, bounded text/tags, duplicate/empty handling, persistence across DB reopen, UI state restoration, no prompt content in logs.

### P2 — Workflow capabilities and model catalog
- Add typed, bounded workflow capability metadata and dynamic form rendering.
- Extend existing ComfyUI API client for safe model/LoRA catalog discovery where endpoints are supported.
- Add tests for malformed, oversized, unexpected, and unsupported responses; preserve endpoint security and sanitized errors.

### P3 — Source-image editing
- Add explicit provider capability contracts for img2img/reference/inpainting and cancellation distinctions.
- Reuse encrypted image repository and media pipeline; avoid a second gallery or plaintext temporary storage.
- Only enable UI controls when workflow mappings are validated.

### P4 — Native local engine spike
- Prototype stable-diffusion.cpp behind a separate local provider adapter and native library/process boundary.
- Pin upstream revision; preserve MIT notices; audit all bundled and fetched dependencies.
- Test on a real Android device with model-specific RAM/storage and latency measurements before claiming support.
- Do not copy ComfyChair, SDAI or Nightmare implementation code into Galaxy without a license review.

## Decision

**Reuse existing Galaxy PR #132 as the implementation base.** Adopt ComfyChair's UX patterns and SDAI's capability/provider architecture as references, not source-code imports. The next low-risk product slice is a native prompt preset library; the next larger integration is dynamic workflow/model/LoRA discovery. The MIT-licensed stable-diffusion.cpp engine is the strongest candidate for a future local inference adapter, subject to a dedicated Android feasibility spike.

## Sources
- Galaxy PR #132: https://github.com/pitgpt/project-galaxy-android/pull/132
- Galaxy PR #130: https://github.com/pitgpt/project-galaxy-android/pull/130
- ComfyChair README/license: https://github.com/legal-hkr/comfychair
- SDAI-KMP README/license: https://github.com/ShiftHackZ/SDAI-KMP
- stable-diffusion.cpp README/license: https://github.com/leejet/stable-diffusion.cpp
- Nightmare Mobile README/license: https://github.com/AbrahamPaulJ/nightmare-mobile
- Stable Diffusion Sketch README/license: https://github.com/jordenyt/stable_diffusion_sketch
