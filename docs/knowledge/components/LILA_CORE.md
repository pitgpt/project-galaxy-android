# Component: Lila Core

## Latest semantic memory retrieval slice — 2026-12-01

PR #145 commit [`6344c10`](https://github.com/pitgpt/project-galaxy-android/commit/6344c10c0de3864818a2e7f89d5e8fa2137137e0) adds the first working semantic retrieval path to the existing Lila Core Memory Engine:

- Adds a provider-neutral `EmbeddingAdapter` contract with OpenAI-compatible `POST /embeddings` and native Ollama `POST /api/embed` adapters.
- Embedding requests are bounded to 32 inputs, 4,000 characters per input and 128,000 characters per batch. Responses are streamed with a 1 MiB cap; vector count/order, dimension consistency, finite numeric values and a 4,096-dimension ceiling are validated. Redirects are refused and provider response bodies/diagnostics are not exposed in errors.
- The managed adapter reuses the Core's existing DNS-pinned provider egress factory. Optional operator configuration uses `LILA_MEMORY_EMBEDDING_*`; local endpoints must pass the existing local-port allowlist, cloud endpoints require HTTPS, and API keys can be read from a mounted secret file. The embedding provider is separate from the per-conversation chat model selector at this stage.
- `SqliteLilaStore.load_recent_memories` retrieves at most 31 records by the authenticated owner's HMAC key, decrypts them through the existing AES-GCM path, verifies authenticated resource IDs and excludes future-valid candidates. Superseded records are excluded before ranking.
- `SemanticMemorySearch` embeds the query and bounded candidate text on demand, ranks by cosine similarity, and combines semantic and existing lexical/metadata rankings with weighted reciprocal-rank fusion (0.55 lexical / 0.45 semantic).
- `ContextAssembler` and the existing memory-search API use hybrid retrieval only when an embedding provider is explicitly configured. If the optional provider is unavailable or returns a malformed vector response, normal lexical retrieval remains available.
- Embedding inputs contain the query and candidate memory text. A configured cloud endpoint therefore receives those texts; local Ollama is the recommended private-memory path. No embedding request is made when the optional setting is absent.

This is an initial bounded semantic search, not a persistent vector index: vectors are generated per query and are not stored. It scans only the 31 most recent owner records; older records are not yet covered. No plaintext FTS5, persistent vector table, embedding backfill or memory consolidation is introduced. The next Memory Engine blocker is a persistent encrypted owner-scoped vector index with bounded backfill/recovery and dimension/model-version handling.

**Exact-head status:** PR #145 HEAD `6344c10c0de3864818a2e7f89d5e8fa2137137e0`, OPEN / Draft, 46 ahead / 0 behind live #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`. Backend CI [#46653322573](https://github.com/pitgpt/project-galaxy-android/actions/runs/46653322573) passed (**360 passed, 2 skipped**). Android CI [#46653322560](https://github.com/pitgpt/project-galaxy-android/actions/runs/46653322560) is still **IN PROGRESS**: unit tests, backend job, ComfyUI CPU lifecycle and Windows PowerShell self-tests passed; Android instrumentation and Live Android/Core E2E are running.

PR #145 remains OPEN / Draft and is not merged into main. Emulator/CI checks do not claim physical Android verification; Windows self-tests do not claim verification on the user's Windows machine.

## Previous associative memory retrieval slice — 2026-12-01 14:43 MSK

PR #145 commit [`d47197f`](https://github.com/pitgpt/project-galaxy-android/commit/d47197fc896db5bcd32ea95c9ce2cd89bab0df00) adds bounded one-hop associative retrieval to the existing owner-scoped Core context:

- Introduces a typed `MemoryAssociation` envelope carrying the source record, relation and validated target record.
- After lexical/metadata retrieval, `ContextAssembler` resolves at most 8 linked records by default (configurable ceiling 16) through `get_memory(principal_id, memory_id)`; the owner is always the authenticated server principal.
- Missing/other-owner records are skipped. Already-direct results and duplicate targets are not repeated. The traversal is one hop only; linked records are never recursively expanded.
- `supersedes` edges and records already marked `superseded` are excluded from active context. `contradicts` remains an explicit typed relation rather than silently merging conflicting facts.
- Future-valid linked records are withheld from current context. Expired records retain their validity metadata and can still be represented as historical context.
- OpenAI-compatible and native Ollama adapters serialize the same untrusted memory envelope. Internal memory IDs are not sent to the model; associations use the direct-memory source index and relation label.
- Regression tests cover authenticated-owner propagation, missing and already-direct targets, superseded corrections, contradictory links, one-hop bounds, future validity, and both provider prompt shapes.

The existing encrypted owner-bound HMAC lexical index and metadata ranking are unchanged. The first bounded query-time semantic retrieval is now implemented in the later slice above; a persistent encrypted vector index and consolidation remain open.

**Exact-head status at this Knowledge Base snapshot:** PR #145 HEAD `d47197fc896db5bcd32ea95c9ce2cd89bab0df00`, OPEN / Draft, 44 ahead / 0 behind live #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`. Backend CI [#46639157032](https://github.com/pitgpt/project-galaxy-android/actions/runs/46639157032) and Android CI [#46639157240](https://github.com/pitgpt/project-galaxy-android/actions/runs/46639157240) are **IN PROGRESS** on this exact HEAD. Do not mark the slice exact-head CI-passed until both are terminal.

PR #145 remains OPEN / Draft; not merged into main. Physical Android and user-Windows verification are not claimed.

## Previous metadata retrieval slice — 2026-12-01 10:47 MSK

PR #145 commit [`ff9d298`](https://github.com/pitgpt/project-galaxy-android/commit/ff9d29830eaadd137f02ab67e65aca9559fc1416) adds deterministic metadata-aware retrieval on top of the existing encrypted owner-scoped store:

- The primary lexical index remains an owner-bound HMAC token table. Query candidates are rechecked against authenticated plaintext after decryption; raw query terms and memory content are not written to the index.
- Ranking combines lexical relevance (0.85) with a bounded metadata score (0.15): status, confidence and importance. Lexical relevance therefore remains dominant; metadata only reranks relevant candidates.
- A record whose `valid_from_epoch_millis` is in the future is excluded from current context. An expired record remains searchable as history, but receives a 0.60 validity multiplier.
- Empty-query retrieval stays bounded to the newest result window; metadata reranks only that bounded set. The existing candidate/decryption caps and owner scoping remain intact.
- Three regression tests cover status/confidence/importance ordering, lexical relevance dominance, and future/expired validity.
- Exact-head Backend CI [#46601182651](https://github.com/pitgpt/project-galaxy-android/actions/runs/46601182651) passed (**333 passed, 2 skipped**). Exact-head Android CI [#46601182649](https://github.com/pitgpt/project-galaxy-android/actions/runs/46601182649) is still **PENDING** at this snapshot.

**FTS5 decision:** FTS5 is not currently used. The existing HMAC index already provides bounded lexical retrieval without plaintext term storage. A plaintext FTS5 index would weaken the current encrypted-at-rest boundary; any future FTS5 evaluation must index opaque HMAC tokens and pass a separate privacy/performance review.

PR #145 remains OPEN / Draft and is not integrated into main.

## Latest exact-head reliability update — 2026-12-01 08:03 MSK

PR #145 HEAD `74c939c72a5f4aa731c066724058dd83bef50917` separates model-turn quota from status-reconciliation quota:

- Production creates a Redis-backed per-user status limiter under the independent namespace `galaxy:lila:turn-status`.
- Development/tests use a distinct injected or in-memory status limiter.
- The status endpoint remains authenticated, owner-scoped and rate-limited, using the existing configured per-user minute/day limits.
- Regression test `test_turn_status_reconciliation_uses_separate_quota_after_turn_limit` commits one turn, observes HTTP 429 on replay, retrieves the completed response through GET status and asserts the model adapter was called exactly once.
- Android handles a post-send 429 by reconciling the same idempotency key; it never creates a second model call for a completed result and preserves pending/unknown ambiguity.
- Exact-head Backend CI [#46573431893](https://github.com/pitgpt/project-galaxy-android/actions/runs/46573431893) passed 1/1; exact-head Android CI [#46573431636](https://github.com/pitgpt/project-galaxy-android/actions/runs/46573431636) passed 7/7. PR remains OPEN / Draft, not merged into main.


## Назначение

Lila Core — provider-neutral identity, context and coordination layer shared by Galaxy Android, future Lila Desktop and other clients. It is not a particular LLM, UI application or separate persona. The same Core identity must survive model/provider and client changes.

The target architecture is described in docs/architecture/LILA_CORE_ARCHITECTURE.md. The implementation is currently being developed through open Draft PRs and must not be described as merged into main.

## Responsibility boundary

Lila Core is intended to own:
- canonical identity and identity revision;
- authenticated principal and tenant boundaries;
- conversation turn contracts;
- bounded context assembly;
- owner-scoped history and memory;
- provider-neutral ModelAdapter interfaces;
- model/provider routing and explicit fallback rules;
- durable task orchestration only after the separate Agentic Runtime implementation;
- security policy, action audit, verification and reflection proposal boundaries.

Clients render the results and expose user controls. Providers execute requests but do not own Lila identity, memory or policy.

## Current development slices

- PR #116 — foundational Lila Core contracts, ModelAdapter boundary and fake adapter.
- PR #118 — bounded context and memory reader contracts.
- PR #119–#121 — turn orchestration/service and authenticated turn API slices.
- PR #125 — durable owner-scoped history and memory.
- PR #126 — compose encrypted history with OpenAI-compatible model adapter.
- PR #127 — parallel authenticated Galaxy Android chat integration; retained OPEN/Draft, not canonical for the active product chain.
- PR #128–#129 — provider discovery, registry, egress validation and routing.
- PR #130 — canonical Android chat/provider configuration, selection UI and encrypted client-side integration for the active product chain.
- PR #145 — canonical versioned identity snapshot and common prompt envelope.

See each PR for actual branch/base, changed files, current head and exact-head CI. The PR numbers describe development slices, not main integration.

## Android chat branch selection — 2026-12-01

PR #127 and PR #130 are parallel, not ancestor/descendant. Live compare #127→#130 is diverged (116 ahead / 2 behind). The shared Android CI workflow and nine Kotlin source/test paths were compared at both branch heads. The #130 versions retain the inspected #127 chat/history API and test surface while adding provider configuration, encrypted client storage, pending-turn commit/status reconciliation and ambiguous-outcome coverage. #130 is therefore the canonical Android path for #129→#130→#132→#145. #127 remains OPEN/Draft and untouched. The two #127-only commits were reviewed: one changes only the Android CI branch filter; the other is a merge commit whose two docs are byte-identical on #130. The net branch-only delta contains no unique Kotlin/backend product code. See issue #144 comments [#7297075835](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297075835) and [#7297149159](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297149159).

## Context and memory

The Core context model separates:
- current conversation messages;
- retrieved relevant memories;
- canonical global Lila identity.

Owner-specific preferences, goals, memories and history must be scoped by principal derived from validated JWT. They are not global identity fields and must not leak between owners.

Context assembly is bounded: the code in the identity development branch limits history and memory counts and validates the context model. The canonical identity is loaded and digest-validated before owner history/memory is assembled. The provider connection test path now follows the same fail-closed rule and resolves identity before owner-scoped provider configuration or egress. Do not remove the required identity field to weaken the contract.

## Identity

Canonical identity is owned only by Lila Core:
- stable agent ID: lila.primary;
- schema version 1;
- display name/persona, communication principles and safety boundaries;
- optional opaque visual/voice reference IDs;
- SHA-256 digest of the normalized provider-neutral snapshot.

The snapshot is global. Owner-specific memories, project context, user goals and preferences stay in per-owner storage derived from validated JWT. Identity is digest-validated before owner history/memory is read; failure is explicit and fail-closed.

Draft PR #145 HEAD `ea0859f61892ebee09c9e92176888434d49616bb` implements the server snapshot, authenticated GET /v1/lila/identity, shared Core-authored prompt envelope, fail-closed provider connection path, server-owned canonical/legacy provenance, Android HttpLilaIdentityRepository, and agent_id / identity_revision validation on normal and completed idempotent turn responses.

The Core durable history stores identity revision in SQLite schema 7→8. Android persists each assistant message's revision in encrypted Room history (schema 6→7); additive migration preserves older rows as NULL. Legacy remote rows retain locally stored revisions instead of erasing them.

Exact-head Backend CI run #46326872686 passed. Android CI run #46326872679 passed 7/7 jobs, including Android instrumentation and live API 33 Android/Core E2E. The live E2E verified the same revision across Ollama, llama.cpp and explicit fallback, remote history, Room persistence, independent encrypted database reopen and same-conversation ComfyUI CPU image history.

The Android repository is exposed through GalaxyApplication. GalaxyHome now offers a read-only identity-profile screen backed by that repository; failed reads are visible/retryable and never substitute a local profile. Two Compose tests cover rendering and fail-closed error/redaction/retry. Physical-device verification is not claimed. This is Implemented + exact-head CI-tested in Draft PR #145, not merged into main.

## Model/provider routing

Model Router selects execution provider/model using task requirements, capabilities, privacy, latency, cost and availability. It does not change Lila identity and does not grant tool permissions.

Provider adapters should normalize requests and results. Current development includes:
- OpenAI-compatible HTTP endpoint adapter;
- native Ollama adapter;
- provider registry/configuration;
- local egress controls and allow-lists;
- model discovery/probe;
- per-conversation provider/model selection.

Provider fallback must be explicit, bounded and based on a safe failure category. Ambiguous failures after request transmission must not be retried blindly.

## What is not yet a general Agentic Runtime

Normal chat turns, avatar events and ComfyUI image-generation jobs do not create a general-purpose agent executor. The general task lifecycle, Tool Registry, Policy Gate, plan-bound approvals, bounded Execution Engine and Verification Engine are still planned architecture work under PR #143 / issue #144.

## Sources

- docs/architecture/LILA_CORE_ARCHITECTURE.md in main.
- Draft PR #116 and PR #118–#130 for Core slices.
- Draft PR #145 for identity snapshot implementation and its exact-head CI evidence.
- Draft PR #143 for future Agentic Runtime ownership boundaries.


## Live branch state — 2026-11-29 17:58 MSK

- Foundation PR #116: HEAD `48bf3daab5a7607cded35b0bd16f7c7fa576af72`, 14 ahead / 0 behind main; exact-head Android CI #46265042683 PASS (3/3).
- Context/memory PR #118: HEAD `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`, 6 ahead / 0 behind #116; exact-head Backend CI #46270245081 PASS.
- Turn-service PR #119: HEAD `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`, 8 ahead / 0 behind #118; exact-head Backend CI #46275718155 PASS (47 passed, 1 deprecation warning). The merge tree includes the current #118 documentation ancestry and preserves #119's five non-overlapping adapter/service/test paths.
- Authenticated API PR #121 is 6 ahead / 6 behind the new #119 base. Reconcile this immediate child before editing its implementation or propagating the stack further.
- All these changes remain in OPEN / Draft branches. No main integration, physical-device verification or user-Windows verification is claimed.

## Live branch state — 2026-11-29 19:03 MSK

- Foundation PR #116: HEAD `48bf3daab5a7607cded35b0bd16f7c7fa576af72`, 14 ahead / 0 behind main; exact-head Android CI #46265042683 PASS (3/3).
- Context/memory PR #118: HEAD `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`, 6 ahead / 0 behind #116; exact-head Backend CI #46270245081 PASS.
- Turn-service PR #119: HEAD `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`, 8 ahead / 0 behind #118; exact-head Backend CI #46275718155 PASS (47 passed, 1 warning).
- Authenticated API PR #121: HEAD `4456fc58f86781461f5e7a7b93763577a20a29d6`, 7 ahead / 0 behind #119; exact-head Backend CI #46282105699 PASS (64 passed, 1 warning). The branch includes the current #119 tree and preserves all five #121-owned backend paths.
- Durable history/memory PR #125: HEAD `465955cac881e83f7466bff4131b03c70976ef98`, 5 ahead / 7 behind new #121. Its API test fixture overlaps #121's test path and must be merged additively before synchronization.
- PR #121 is only the authenticated API boundary and per-user limiter. The production app composition root still does not inject a real persistent/model-powered Core service; the endpoint returns 503 when the service is absent. #125/#126 must close persistence and real-provider composition before P0-B can be accepted.
- PR #146 prior HEAD `e368152fae3857f64570c488a16fd8c94b1a06ce` passed exact-head Android CI #46275870423 (3/3) after a targeted unit-job retry. This appended Knowledge Base update is a new HEAD and is not yet CI-tested.
- These remain Draft-branch implementation/test states only. Nothing is integrated into main or verified on a physical Android/Windows target.


## Live branch state — 2026-11-29 20:07 MSK

- Authenticated API PR #121: HEAD `4456fc58f86781461f5e7a7b93763577a20a29d6`, 7 ahead / 0 behind #119; exact-head Backend CI #46282105699 PASS (64 passed, 1 warning).
- Durable history/memory PR #125: synchronized HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525`, 6 ahead / 0 behind #121. Two-parent merge preserves #121 as first parent and old #125 as second; API tests were merged additively. Exact-head Backend CI #46287711285 PASS (79 passed, 1 warning).
- #125's service now requires `ConversationHistoryWriter`; the store encrypts message/memory content with AES-GCM, uses owner/resource HMAC keys, WAL/FULL commits and atomic paired turn writes. Wrong key, ciphertext tampering, cross-owner access, concurrent appends and migration/index bounds have regression tests.
- Immediate child PR #126 remains at `fbb99039733d81299fa91bdce0737dccbb8e3f13` and is 38 ahead / 8 behind the new #125 HEAD. It is the next dependency; its model-composition changes must be preserved during forward synchronization.
- #121's API service remains optional injection by design. A production Core composition root is not proven by #121 or #125 alone; do not mark the authenticated endpoint ready solely from these slices.
- These are OPEN / Draft branch and exact-head CI states. No main integration, production deployment, physical-device or user-Windows verification is claimed.


## Live P0-B composition update — 2026-11-29

### OpenAI-compatible composition (Draft PR #126)

- Previous HEAD `fbb99039733d81299fa91bdce0737dccbb8e3f13` was forward-synchronized with current durable-history PR #125 HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525` using merge commit `f5e9e2a5981308d708ca1b94d0da45a5a4c29109` (base first parent, prior #126 HEAD second parent).
- Current #126 branch compare is 39 ahead / 0 behind its live #125 base. Only the two parent-side architecture/research documentation files were absent from the old #126 tree; the backend composition and test paths were preserved.
- Exact-head Backend CI [#46293330272](https://github.com/pitgpt/project-galaxy-android/actions/runs/46293330272) passed: **129 passed, 1 existing Starlette/AnyIO warning**. It validates Compose configuration, backend image build, named-volume persistence across container recreation and the full backend regression suite.
- The adapter uses HTTPX and the OpenAI Chat Completions-compatible request/response shape. FastAPI lifespan composes the Core context assembler, encrypted SQLite store and configured provider. The Docker backend runs as non-root with a private named local volume. Credentials are runtime-injected and masked in CI; no provider/storage key is committed.
- SQLite idempotency stores an encrypted replayable response and prevents duplicate provider execution. A pending reservation after an ambiguous provider outcome or process crash is intentionally not auto-replayed; stale-reservation reconciliation remains open.
- No live cloud/local model request, Android chat E2E, physical device, production deployment or horizontal multi-instance SQLite acceptance is claimed for this HEAD.

### Identity and client reconciliation still required

- The generic default prompt in #126 is not the canonical identity contract. PR #145 carries the server-owned `lila.primary` snapshot, digest validation, provider-neutral identity envelope, provenance and Android projection on a separate downstream stack. Its earlier E2E results must be rerun after the relevant ancestry is synchronized.
- Android authenticated chat consumer is in PR #127. Current #127 HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f` is 28 ahead / 0 behind live #126 HEAD `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`; exact-head push and PR Android CI runs #46298135533 and #46298140866 both passed 3/3 jobs.
- Provider discovery PR #128 is now HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63`, 4 ahead / 0 behind live #126, with exact-head Backend CI #46303867073 PASS (145 passed, 1 warning); tests are protocol mocks only. PR #129 is now synchronized at HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`, 58 ahead / 0 behind current #128; exact-head Backend CI #46309976608 passed (226 passed, 1 warning). PR #130 is the next blocker at 79 ahead / 11 behind the new #129 head. #130–#132–#145 remain aligned with immediate parents but inherit the old #128 ancestry.

Status: PR #126 Implemented + exact-head Backend CI-tested in Draft; not integrated into main and not target-environment verified.


## Live branch state — 2026-11-29 23:00 MSK

- #126 current HEAD `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`, exact Backend CI #46293330272 PASS (129 passed, 1 warning).
- #127 current HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f`, 28/0 over #126; exact push and PR Android CI #46298135533 / #46298140866 PASS, 3/3 each.
- #128 current HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63`, 4/0 over #126; exact Backend CI #46303867073 PASS (145 passed, 1 warning). The route is a bounded non-generative `/models` probe and its LM Studio/Ollama/llama.cpp contracts use MockTransport.
- #129 is 57/10 diverged from updated #128; do not treat its old run as validation against the new parent. Inspect its overlapping registry/egress paths before forward synchronization.
- #130 → #132 → #145 remain 79/0, 163/0 and 23/0 over their immediate parents respectively, with prior exact-head CI PASS. Their full identity/provider/image E2E must be rerun after the refreshed root is propagated.
- All implementation remains in OPEN / Draft branches; nothing is integrated into main. No physical-device or user-Windows verification is claimed.


## Live P0-C provider registry synchronization — 2026-11-30 00:04 MSK

- PR #129 HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541` is a normal two-parent merge: current #128 HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63` first, previous #129 HEAD `0cc2276b80eb1b51589b6c1b3340db938b0b778f` second. Live compare: **58 ahead / 0 behind** #128. The parent delta was limited to two non-overlapping architecture/research documents; provider registry implementation and tests were retained.
- Exact-head Backend CI [#46309976608](https://github.com/pitgpt/project-galaxy-android/actions/runs/46309976608) passed **226 tests**, one existing Starlette/AnyIO deprecation warning, Compose validation, backend image build, mounted-secret validation and named-volume recreation smoke.
- The owner-managed catalog stores provider endpoint/model/credential payloads under AES-GCM with owner/resource-bound HMAC indexes. Per-conversation selection is encrypted and owner-scoped. The resolver requires an explicit selection when an owner has managed providers; deleted/disabled selections fail closed and are never silently replaced.
- Outbound provider traffic uses a custom DNS-pinned transport: cloud DNS answers must all be globally routable; local providers are limited to loopback or the explicit `host.docker.internal` gateway and operator-allowed ports; proxy environment and redirects are disabled. The connection-test route is non-generative; the separate chat-test route is explicit, rate-limited and distinguishes safe pre-send connect failures from ambiguous post-send outcomes.
- Regression coverage includes owner isolation, restart persistence, ciphertext tampering, endpoint validation, mixed public/private DNS rejection, redirect/port controls, provider selection, idempotent replay, no-silent-fallback behavior and local loopback socket execution. This is Draft CI evidence, not live LM Studio/cloud endpoint acceptance.
- PR #130 is now **79 ahead / 11 behind** #129 (merge base old #129 HEAD); synchronize it next while preserving SQLCipher/Keystore/encrypted-media tests. #132 (163/0 over #130) and #145 (23/0 over #132) remain aligned only with their immediate parents and require sequential propagation plus new exact-head CI.

Status: PR #129 Implemented + exact-head Backend CI-tested in OPEN / Draft; not integrated into main and not target-runtime verified.


## Live exact-head validation — 2026-11-30 04:03 MSK

- PR #145 HEAD `ea0859f61892ebee09c9e92176888434d49616bb`, branch `feature/lila-core-identity-snapshot`, is 24 ahead / 0 behind current #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`. The merge base equals the current #132 head.
- Exact-head Backend CI [#46326872686](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872686): PASS.
- Exact-head Android CI [#46326872679](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872679): PASS, 7/7 jobs — backend tests, Android unit tests, instrumentation, Windows PowerShell 5.1/7 self-tests, authenticated ComfyUI CPU lifecycle, live Ollama + llama.cpp + ComfyUI Android/Core E2E, and Debug APK build.
- The Android workflow ran from 00:06:05Z to 00:28:36Z (22m31s), below the 30-minute delay threshold. No job remains queued or in progress.
- Live API 33 E2E is CI/emulator evidence only. It is not physical Android, user-Windows LM Studio, live cloud-provider, SDXL GPU or Desktop executable verification.
- Ambiguous provider outcomes remain at-most-once: the status API exposes `outcome_unknown`, the reservation is not automatically released, and Android surfaces the warning instead of retrying a potentially billable generation.
- PR #145 remains OPEN / Draft, not merged. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`.
