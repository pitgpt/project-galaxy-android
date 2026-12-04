## SQLite backup/restore cleanup TOCTOU hardening — 2026-12-02

- Code commit [`53344d37`](https://github.com/pitgpt/project-galaxy-android/commit/53344d37a9110bea9fe9eacd8a16c5f5d2741680) in Draft PR #147 removes `_unlink_if_same_file` and all rollback deletion of published destination paths.
- The previous `lstat()` then `unlink()` sequence was not atomic. A same-directory replacement between the check and unlink could cause cleanup to delete a different file.
- The new behavior preserves any destination that may have been published. It raises `LilaStorePublicationUncertainError` when post-link verification or directory fsync cannot confirm the outcome. The caller must inspect the path before retrying.
- A database published without its signed manifest is an orphan and is not accepted by restore. The code deliberately does not auto-delete it; operator cleanup must be explicit after inspection.
- `backend/tests/test_lila_core_sqlite_store.py` adds a backup/restore race regression for replacement between publication and an injected directory-fsync failure, and updates the competing-manifest case.
- Parent exact-head Backend CI [#46929745744](https://github.com/pitgpt/project-galaxy-android/actions/runs/46929745744) PASS on parent SHA `da29d5a757d21470d0072518816f44e54306b97e`; this does not validate the new code commit. Exact-head Backend CI for the new final PR HEAD remains pending/not verified.
- No Android or Windows client tests were run. Both remain **DEFERRED / NOT TESTED**.

---

# Source Register

## Core SQLite backup/restore no-clobber publication — 2026-12-02

- PR #147, branch `feature/lila-memory-consolidation-review-api`: `backend/galaxy_backend/lila_core/sqlite_store.py` now publishes backup DB, signed manifest and restored DB via same-directory hard links with atomic create-if-absent semantics.
- `backend/tests/test_lila_core_sqlite_store.py` adds three race-injection regressions for destinations created after preflight. They assert the competing file is preserved and temporary files are removed.
- Previous exact-head Backend CI for SHA `3be98ab9f9b2d9780bdf3f8e5790889bfc93a6b8`: PR [#46918992052](https://github.com/pitgpt/project-galaxy-android/actions/runs/46918992052) and push [#46918975986](https://github.com/pitgpt/project-galaxy-android/actions/runs/46918975986) PASS; 420 passed, 4 skipped, 1 warning; authenticated live Ollama, llama.cpp and LM Studio E2E passed. These runs precede the current change.
- New exact-head Backend CI is pending. No Android/Windows test was started; both remain DEFERRED / NOT TESTED.


## Current exact-head Lila Core verification — 2026-12-02 18:24 MSK

| PR / branch | Verified code HEAD | Live compare | Exact-head Backend CI |
|---|---|---:|---|
| #145 Lila Core / Memory Engine | 571e19f814e35d606ab7698dc089a1aa55e3f398 | 74/0 over #132 f0fb9f74a7cc64759e54190c272946d3ad795e21 | Backend [#46856792961](https://github.com/pitgpt/project-galaxy-android/actions/runs/46856792961) PASS |
| #146 canonical Knowledge Base | 691c7021d89f1c7c5c44cc9b911821072cf8ec4d | 82/1 over current main | Existing docs branch remains OPEN / Draft |
| #147 Core integrity follow-up | 063ebb08fbfabfdc9c8c59b7f83727cd8f3533a2 | 13/0 over #145; merge base equals #145 HEAD | Backend PR [#46916423884](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916423884) PASS; push [#46916416117](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916416117) PASS |

Current main: 76d826d78bb0fa081bbb6aec015d6b3c3087e97a. PR #145/#146/#147 remain OPEN / Draft; none is merged. #146 metadata BASE SHA is stale relative to current main; the live compare is authoritative. The latest completed Galaxy Dev Audit #23 predates the current #147 code commit and reported an older #147 HEAD; the refs and runs above were checked directly.

### Turn-provenance integrity (schema v11)

- Code commit [063ebb08](https://github.com/pitgpt/project-galaxy-android/commit/063ebb08fbfabfdc9c8c59b7f83727cd8f3533a2) adds a message-bound HMAC for provider/model/fallback/identity provenance. It is verified on history reads and in backup/restore.
- New regressions cover tampering, deletion of the metadata row, v10 migration and restore rejection even after the test recomputes the outer backup manifest.
- The first attempt [01f38221](https://github.com/pitgpt/project-galaxy-android/commit/01f38221b7d61a4646caa9c47ab145b93e5f3e2e) failed 22 tests (398 passed, 4 skipped) because the verifier was attached to the wrong read path and legacy fixtures were not modeled as pre-v11 schemas. Commit 063ebb08 corrects those failures.
- Final exact-head regression suite: **420 passed, 4 skipped, 1 warning**. Ollama, llama.cpp and LM Studio authenticated service-level E2E each passed.
- The local provider tests do not establish live cloud OpenAI-compatible acceptance. SQLite backup does not include media or Redis, and no off-site retention or production restore drill is claimed.

**Verification boundary:** Android and Windows remain **DEFERRED / NOT TESTED** by explicit user decision. No client build, emulator/device test, instrumentation, Windows self-test or Desktop validation was started.


## LM Studio headless provider E2E — local model-key resolution — 2026-12-02

- Core integration scenario: `backend/tests/test_lila_live_llama_cpp_e2e.py` (parameterized for llama.cpp and LM Studio).
- CI-only resolver: `backend/scripts/resolve_lmstudio_model_key.py`; regression coverage: `backend/tests/test_resolve_lmstudio_model_key.py`.
- Workflow: `.github/workflows/lila-core-backend-ci.yml`; failed predecessor exact-head run [#46873078540](https://github.com/pitgpt/project-galaxy-android/actions/runs/46873078540), HEAD `1bec48fcbe8ab10b9fa70ab4f31ffae67da9b8c9`.
- Official LM Studio references: [`lms ls --json`](https://lmstudio.ai/docs/cli/local-models/ls), [`lms load <model_key>`](https://lmstudio.ai/docs/cli/local-models/load), [`lms import --user-repo`](https://lmstudio.ai/docs/cli/local-models/import), and [headless llmster](https://lmstudio.ai/docs/developer/core/headless).
- Pinned GGUF: [Qwen2.5-0.5B-Instruct-Q4_K_M.gguf](https://huggingface.co/lmstudio-community/Qwen2.5-0.5B-Instruct-GGUF/blob/d8dc53377e0d212b0f11bcdd11a887f2d5a441f7/Qwen2.5-0.5B-Instruct-Q4_K_M.gguf); SHA-256 `4ab6ab538aa4b9c9e4acab5795eb3c0c9e4453a775af740f57b985c79a5ed95f`.
- Root cause: `lms import` copied the GGUF successfully, but the workflow passed the repository slug to `lms load`. The CLI expects a local model key, available from `lms ls`; the slug caused an interactive model picker and timeout.
- The corrected workflow resolves one exact path from `lms ls --json`, uses its `modelKey`, and preserves a stable API identifier. Missing or ambiguous matches fail closed. The new exact-head Backend CI remains the acceptance gate; no LM Studio pass is claimed yet.
- Android/Windows client tests remain DEFERRED / NOT TESTED.


## Current canonical branch and CI snapshot — 2026-12-02 11:35 MSK

| PR / branch | Exact HEAD | Live compare | Exact-head CI |
|---|---|---:|---|
| #126 Core composition | `f5e9e2a5981308d708ca1b94d0da45a5a4c29109` | parent of #128 | Backend [#46293330272](https://github.com/pitgpt/project-galaxy-android/actions/runs/46293330272) PASS |
| #128 model discovery | `f96f9704c317c4d6bc7758b35391d6076f424a63` | 4/0 over #126 | Backend [#46303867073](https://github.com/pitgpt/project-galaxy-android/actions/runs/46303867073) PASS |
| #129 encrypted provider registry | `080eddbe7cdb1973a002bbc52bdb4785ef1f3541` | 58/0 over #128 | Backend [#46309976608](https://github.com/pitgpt/project-galaxy-android/actions/runs/46309976608) PASS |
| #130 Android provider/settings | `8867113c754c9b02187e56339608a66206ac832c` | 80/0 over #129 | Android [#46314995483](https://github.com/pitgpt/project-galaxy-android/actions/runs/46314995483) PASS |
| #132 ComfyUI integration | `f0fb9f74a7cc64759e54190c272946d3ad795e21` | 164/0 over #130 | Android [#46320982330](https://github.com/pitgpt/project-galaxy-android/actions/runs/46320982330) PASS |
| #145 Lila Core / Memory Engine | `9f3cfb5d330943590926c8d525ffe9e82432b65f` | 71/0 over #132 | Backend [#46843821691](https://github.com/pitgpt/project-galaxy-android/actions/runs/46843821691) PASS; Android [#46843821692](https://github.com/pitgpt/project-galaxy-android/actions/runs/46843821692) IN PROGRESS |
| #146 Knowledge Base | `cd8d96515c2a436fe22708791d683d3690ea8bc6` | 81/0 over main | Android [#46834755565](https://github.com/pitgpt/project-galaxy-android/actions/runs/46834755565) PASS (3/3); this documentation commit requires fresh CI |

The #145 metadata BASE SHA `cb790efdbff1f23a66ef9cb4dbcc75fbf09587bc` is stale; live compare confirms merge base equals current #132 HEAD. Parent exact-head workflows are terminal PASS; only the new #145 Android workflow is still active at this snapshot. Current main is `fa790c1cfb30111463d469b00d056f107b448db2`.

Audit #23 (02.12.2026 10:13–10:19 MSK) enumerated 129 OPEN / Draft PRs, 130/130 workflow PASS at its cutoff, 27 stale BASE SHA values, 20 mergeability confirmations and 109 NOT VERIFIED. It inspected 82 jobs across 20 runs / 19 PRs; the remaining workflow-level PASS results are not full job-step verification. This source register is a curated engineering index, not a complete list of all 129 PRs.

## Review-only Memory Engine consolidation — 2026-12-02

Commit [`9f3cfb5`](https://github.com/pitgpt/project-galaxy-android/commit/9f3cfb5d330943590926c8d525ffe9e82432b65f) adds immutable review-only consolidation proposals to the existing owner-scoped encrypted Memory Engine. It scans at most 128 already-indexed records for the exact embedding profile, performs no provider request or storage mutation, and requires review for every candidate. Exact-head Backend CI passed 391 tests; Android CI is still in progress. No merge or main change occurred.

## Latest durable backfill evidence — 2026-12-01

| PR / branch | Exact HEAD | Live compare | Exact-head CI |
|---|---|---:|---|
| #145 Lila Core | `54d36206b31770c559c0a6644e505eae3c62e23a` | 52/0 over #132 `f0fb9f74a7cc64759e54190c272946d3ad795e21` | Backend [#46718605659](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718605659) PASS (375 passed, 2 skipped, 1 warning); Android [#46718606156](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718606156) PENDING at documentation time |
| #146 Knowledge Base, pre-refresh | `259ec64bd6ef16ee4a5b47e2d1aedfe690e7c5e9` | 56/0 over main | Android [#46710858688](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710858688) PASS (3/3); this documentation commit supersedes that HEAD |

The #145 backfill implementation adds schema v10 durable HMAC checkpoints, a five-minute lease, keyset progress and an explicit 16-record maintenance operation. Tests cover restart, owner isolation, lease expiry, mutation invalidation, encrypted persistence and schema migration. No real-provider backfill or automatic scheduling is claimed.

## Latest exact-head evidence — 2026-12-01 bounded keyset semantic retrieval

| PR / branch | Exact HEAD | Live compare | Exact-head CI |
|---|---|---:|---|
| #128 provider discovery | f96f9704c317c4d6bc7758b35391d6076f424a63 | 4/0 over #126 | Backend [#46303867073](https://github.com/pitgpt/project-galaxy-android/actions/runs/46303867073) PASS |
| #129 provider registry | 080eddbe7cdb1973a002bbc52bdb4785ef1f3541 | 58/0 over #128 | Backend [#46309976608](https://github.com/pitgpt/project-galaxy-android/actions/runs/46309976608) PASS |
| #130 Android provider/settings + SQLCipher | 8867113c754c9b02187e56339608a66206ac832c | 80/0 over #129 | Android [#46314995483](https://github.com/pitgpt/project-galaxy-android/actions/runs/46314995483) PASS (5/5) |
| #132 ComfyUI integration | f0fb9f74a7cc64759e54190c272946d3ad795e21 | 164/0 over #130 | Android [#46320982330](https://github.com/pitgpt/project-galaxy-android/actions/runs/46320982330) PASS (7/7) |
| #145 Lila Core + keyset historical vectors | 13846aee6f3bf8f9dfc1f73cf63ede68632f5d74 | 50/0 over #132 | Backend [#46710079174](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079174) PASS (371 passed, 2 skipped, 1 warning); Android [#46710079171](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079171) PENDING |
| #146 Knowledge Base (pre-refresh HEAD) | 15e0a7b9d518d0b2fd3f8118613eade871d8ae93 | 55/0 over main | Android [#46690188100](https://github.com/pitgpt/project-galaxy-android/actions/runs/46690188100) PASS (3/3); this refresh requires its own exact-head run |

PR #145 now follows up to three keyset pages of already-indexed historical vectors, each bounded at 128 records. Cursor scope is tied to the authenticated owner and exact embedding profile through HMAC-derived keys. Each page is validated by the existing encrypted store; the query remains capped at 384 historical candidates plus the recent 31-record window. It does not backfill unindexed memories or scan the entire history.

Audit #19 reported one pending exact-head workflow at its cutoff; that run was #145 Android CI #46678230178 and has since completed PASS 7/7. The new #145 HEAD 13846aee has its own Backend PASS but Android CI is still in progress. PR #145 metadata base SHA remains stale; live compare is authoritative.

All PRs remain OPEN / Draft. Main remains fa790c1cfb30111463d469b00d056f107b448db2. No physical Android, user-Windows, live LM Studio/cloud-provider or SDXL GPU verification is implied.

## Базовый срез main

**Commit:** fa790c1cfb30111463d469b00d056f107b448db2  
**Дата среза:** 2026-11-28

### Канонические документы main

| Источник | Для чего используется |
|---|---|
| README.md | Bootstrap overview, build, privacy и ссылки на основные компоненты; baseline wording о backend/voice/rate limiter было частично устаревшим и уточняется в PR #146 |
| docs/architecture/LILA_CORE_ARCHITECTURE.md | Целевая экосистемная схема Galaxy/Lila Core/clients, основные инварианты |
| docs/architecture/realtime-session-security.md | Realtime credential security boundary и API contract |
| docs/architecture/realtime-session-lifecycle.md | Redis lease policy, lifecycle и concurrency model |
| .github/workflows/android-ci.yml | Точный состав CI в main baseline |
| backend/README.md | Backend setup, environment, production hardening caveats |

### Основные файлы Android

- app/src/main/java/com/pitgpt/galaxy/GalaxyApplication.kt
- app/src/main/java/com/pitgpt/galaxy/MainActivity.kt
- app/src/main/java/com/pitgpt/galaxy/core/model/
- app/src/main/java/com/pitgpt/galaxy/core/repository/
- app/src/main/java/com/pitgpt/galaxy/core/usecase/
- app/src/main/java/com/pitgpt/galaxy/data/auth/AndroidKeystoreSessionManager.kt
- app/src/main/java/com/pitgpt/galaxy/data/local/GalaxyDatabase.kt
- app/src/main/java/com/pitgpt/galaxy/data/local/GalaxyDatabaseFactory.kt
- app/src/main/java/com/pitgpt/galaxy/data/voice/RealtimeWebRtcClient.kt
- app/src/main/java/com/pitgpt/galaxy/ui/GalaxyHome.kt

### Основные файлы backend

- backend/galaxy_backend/main.py
- backend/galaxy_backend/config.py
- backend/galaxy_backend/security.py
- backend/galaxy_backend/session_registry.py
- backend/Dockerfile
- backend/docker-compose.yml

## Открытые PR и проверочные источники

Статусы в этой таблице относятся к указанным exact HEAD SHA на момент создания снимка.

| PR / тема | Документы и код | Проверка |
|---|---|---|
| [#116 Core foundation](https://github.com/pitgpt/project-galaxy-android/pull/116) | docs/LILA_CORE_FOUNDATION.md, docs/PROJECT_GALAXY_LILA_ARCHITECTURE.md, docs/research/EMERGENT_FUNCTIONAL_PERSONHOOD.md | HEAD 48bf3daa…; Android CI run #46265042683 PASS (3/3) |
| [#118 context/memory](https://github.com/pitgpt/project-galaxy-android/pull/118) | backend/galaxy_backend/lila_core/context.py, memory.py and test_lila_core_context.py | HEAD 401b8221…; run #44848770732 passed on pre-sync code HEAD b195796; current docs-only merge HEAD has no exact-head CI |
| [#117 Desktop foundation](https://github.com/pitgpt/project-galaxy-android/pull/117) | docs/LILA_DESKTOP_MVP.md, docs/LILA_DESKTOP_SCOPE_DECISIONS.md | HEAD 9dd629fb…; Android CI run 577 success; no Windows runtime verification |
| [#126 OpenAI-compatible Core composition](https://github.com/pitgpt/project-galaxy-android/pull/126) | HTTPX model adapter, FastAPI lifespan composition, encrypted history and persistent-volume deployment | HEAD `f5e9e2a5…`; Backend CI #46293330272 PASS (129 passed, 1 warning) |
| [#127 Android Core chat](https://github.com/pitgpt/project-galaxy-android/pull/127) | Parallel HttpLilaTurnProvider, RoomConversationRepository and GalaxyHome integration; not canonical for active chain | HEAD `da66e03a…`; Android CI #46298140866 PASS (3/3); retained OPEN/Draft; compared against #130, no automatic merge |
| [#128 model discovery](https://github.com/pitgpt/project-galaxy-android/pull/128) | Bounded authenticated `/models` probe, non-secret response contract and HTTPX MockTransport tests | HEAD `f96f9704…`; Backend CI #46303867073 PASS (145 passed, 1 warning); no live runtime verification |
| [#129 provider registry](https://github.com/pitgpt/project-galaxy-android/pull/129) | backend/galaxy_backend/lila_core/provider_registry.py, provider_routing.py, provider_egress.py and tests | HEAD `080eddbe…`; 58/0 over #128; exact Backend CI #46309976608 PASS (226 passed, 1 warning); no live user runtime/cloud verification |
| [#130 Android provider/settings + storage](https://github.com/pitgpt/project-galaxy-android/pull/130) | Canonical Android chat/provider UI, encrypted database/media and pending-turn reconciliation | HEAD `8867113c…`; exact-head Android CI #46314995483 PASS (5/5); 80/0 over #129 |
| [#132 ComfyUI integration](https://github.com/pitgpt/project-galaxy-android/pull/132) | ComfyUI runtime, image-generation API/contracts, encrypted media, Room stores, image panel and live E2E scripts | HEAD `f0fb9f74…`; exact-head Android CI #46320982330 PASS (7/7); 164/0 over #130 |
| [#143 Agentic Runtime](https://github.com/pitgpt/project-galaxy-android/pull/143) | docs/architecture/LILA_AGENTIC_RUNTIME.md; dated design review and implementation plan | HEAD 6695505d…; Android CI run 1025 success; docs/design only |
| [#145 identity + Android projection](https://github.com/pitgpt/project-galaxy-android/pull/145) | Core identity/provenance, SQLite/Room revision persistence, GalaxyHome identity screen and Compose instrumentation | HEAD `ea0859f6…`; Backend CI #46326872686 PASS + Android CI #46326872679 PASS (7/7); 24/0 over #132 |
| [#146 Knowledge Base](https://github.com/pitgpt/project-galaxy-android/pull/146) | Versioned project state, feature matrix, component records, ADRs and source register | Pre-refresh HEAD `548ca181…`; Android CI #46333072223 PASS (3/3); 46/0 over main; this refresh requires new exact-head CI |

Full SHA values and current blocker detail are maintained in PROJECT_STATE.md. If a PR head moves, refresh this register and the project snapshot.

## Historical superseded CI failures — PR #145

- Android CI #1034 / run 46174409691 and Backend CI #157 / run 46174409705 failed on superseded HEADs e60529d / c6e33a5.
- The failures were caused by incomplete propagation of the required identity field into provider-connection context/test fixtures and missing test metadata/imports.
- They are historical evidence only; do not use them to describe the current PR head.

## Current exact-head evidence — PR #145

- Current HEAD: `065d2cdb79686d30e201d7d26000cb622754b253`; base #132 HEAD `74f0b4ba3e1aa2eef8027dc6803f44948100e0ac`; exact compare: **22 ahead / 0 behind**.
- Android UI sources: `app/src/main/java/com/pitgpt/galaxy/ui/LilaIdentityScreen.kt`, `app/src/androidTest/java/com/pitgpt/galaxy/ui/LilaIdentityScreenTest.kt`, and the GalaxyHome route/button in `app/src/main/java/com/pitgpt/galaxy/ui/GalaxyHome.kt`. Local CharacterProfile text is presentation metadata, not canonical identity.
- Backend CI run #46254913849 / run [46254913849](https://github.com/pitgpt/project-galaxy-android/actions/runs/46254913849): PASS — 325 passed, 2 skipped, 1 Starlette/AnyIO deprecation warning.
- Android CI run #46254913865 / run [46254913865](https://github.com/pitgpt/project-galaxy-android/actions/runs/46254913865): **7/7 jobs PASS** — backend tests, Android unit tests, instrumentation, Windows PowerShell 5.1/7 self-tests, production ComfyUI CPU lifecycle, Live Android/Core E2E and APK build.
- The identity screen is read-only and obtains the canonical snapshot through the existing authenticated repository. It has no local/bundled persona fallback; its two Compose tests cover successful rendering and failure/redaction/retry.
- Live API 33 E2E: Ollama native inference, llama.cpp OpenAI-compatible inference, same identity revision across provider switching and explicit fallback, durable fallback disclosure/idempotent replay, same-conversation ComfyUI CPU image job, per-message Room identity revision, SQLCipher/WAL integrity and encrypted media readback after independent database reopen.
- Image regression tests in Backend CI cover queued-only cancellation, ambiguous post-send non-retry, duplicate idempotency, service-restart recovery and encrypted result history.
- ComfyUI live workflow is deterministic EmptyImage → SaveImage at 64×64. It does not prove SDXL or GPU inference. Galaxy settings includes a validated `lila.sdxl.v1` workflow builder; the Windows script can require an exact checkpoint name.
- Observed Android workflow execution span: approximately 34m22s; Live Android/Core E2E job: approximately 32m25s. Both exceeded the 30-minute threshold but completed successfully; no job remains pending or stuck.
- APK artifact [#15301435032](https://github.com/pitgpt/project-galaxy-android/actions/runs/46254913865/artifacts/15301435032): 40,294,401 bytes; GitHub-reported digest `sha256:f30b7df5695e5323a66a0eb922fdbd7886cd28fc369b8ae45b41cdc3d85f77b8`; expires 2026-12-13 07:31:49 UTC. Artifact was not downloaded or locally re-hashed in this run.

This evidence applies to the Draft branch only. It does not claim merge into main, physical Android verification, live LM Studio on the user's Windows machine, SDXL GPU inference or a Desktop executable.

## Latest exact-head evidence — 2026-12-01 04:03 MSK

- Latest standalone audit at 00:58 MSK: 129 OPEN/Draft PRs, 129/129 commit-scoped workflow conclusions PASS; step-level details covered 36 runs / 122 jobs, while 94 PRs remain NOT VERIFIED at step level.
- Active branch comparisons rechecked: #126→#127 28/0; #128→#129 58/0; #129→#130 80/0; #130→#132 164/0; #132→#145 24/0; #146→main 46/0.
- Current exact-head workflow runs: #127 #46298140866 PASS (3/3); #128 #46303867073 PASS; #129 #46309976608 PASS; #130 #46314995483 PASS (5/5); #132 #46320982330 PASS (7/7); #145 #46326872686 Backend PASS and #46326872679 Android PASS (7/7); #146 #46333072223 PASS (3/3).
- #127→#130 is diverged (116 ahead / 2 behind). #130 is selected as canonical for the active product chain; #127 remains OPEN/Draft and untouched. The two #127-only commits were reviewed: one is a CI branch-filter change, the other a merge commit; the two docs in its net delta are byte-identical on #130, and no unique Kotlin/backend product code remains. Decision/review: issue #144 comments [#7297075835](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297075835) and [#7297149159](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297149159).
- No product PR was merged. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`. Physical Android, live Windows LM Studio/cloud and SDXL GPU acceptance remain open.

## Source maintenance

When adding a new subsystem:
1. Add its canonical design/source file here.
2. Record current branch/commit or PR.
3. Record exact-head CI results if a test claim is made.
4. Mark the source as Draft/approved/implemented as appropriate.
5. Remove obsolete entries only after the history is retained in CHANGELOG or ADR.


## Current branch synchronization evidence — 2026-11-29 17:58 MSK

- PR #116 HEAD `48bf3daab5a7607cded35b0bd16f7c7fa576af72`; base main `fa790c1cfb30111463d469b00d056f107b448db2`; compare 14 ahead / 0 behind; exact-head Android CI [#46265042683](https://github.com/pitgpt/project-galaxy-android/actions/runs/46265042683) PASS, 3/3.
- PR #118 HEAD `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`; base #116 HEAD `48bf3daab5a7607cded35b0bd16f7c7fa576af72`; compare 6 ahead / 0 behind; exact-head Backend CI [#46270245081](https://github.com/pitgpt/project-galaxy-android/actions/runs/46270245081) PASS.
- PR #119 HEAD `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`; base #118 HEAD `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`; compare 8 ahead / 0 behind; exact-head Backend CI [#46275718155](https://github.com/pitgpt/project-galaxy-android/actions/runs/46275718155) PASS, 47 passed / 1 warning. The proper merge tree preserves five #119 backend adapter/service/test paths and inherits the two non-overlapping #118 parent documentation files.
- PR #121 current head `e33ea90baee5efa523a98cd6b6ec691ba955e2dc` compares 6 ahead / 6 behind the new #119 base. It is the next dependency to reconcile; no descendant was changed.
- PR #146 previous HEAD `78dc8ccd272e78a4df0cf1610bb55bd5d7431ebc` exact-head Android CI [#46270429013](https://github.com/pitgpt/project-galaxy-android/actions/runs/46270429013) PASS, 3/3. The current refresh will require its own exact-head CI.
- All product PRs remain Draft. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`; no target-environment verification is inferred from CI.

## Current branch synchronization evidence — 2026-11-29 19:03 MSK

- PR #121 HEAD `4456fc58f86781461f5e7a7b93763577a20a29d6`; live base ref #119 HEAD `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`; compare **7 ahead / 0 behind**.
- The forward-only merge commit preserves the current #119 tree and #121's five backend paths: `config.py`, `main.py`, `security.py`, `test_lila_core_api.py`, and `test_lila_turn_rate_limiter.py`. Parent documentation files `docs/architecture/LILA_CORE_ARCHITECTURE.md` and `docs/research/EMERGENT_FUNCTIONAL_PERSONHOOD.md` remain present.
- Exact-head Lila Core Backend CI [#46282105699](https://github.com/pitgpt/project-galaxy-android/actions/runs/46282105699): **PASS — 64 passed, 1 existing Starlette/AnyIO deprecation warning**.
- #121 implements authenticated route and per-user rate limiting, but its service is still injected optionally. The default app has no production Core composition root; a request without injection fails closed with 503. Do not mark model-powered chat ready.
- Immediate child #125 is 5 ahead / 7 behind and has an additive overlap in `backend/tests/test_lila_core_api.py`; inspect and merge that test change deliberately before updating its branch.
- PR #146 prior HEAD `e368152fae3857f64570c488a16fd8c94b1a06ce` passed Android CI [#46275870423](https://github.com/pitgpt/project-galaxy-android/actions/runs/46275870423), 3/3 jobs, after retrying only the failed unit-test job. Debug APK artifact #15318347474 was uploaded. New docs HEAD requires new exact-head CI.
- Main remains `fa790c1cfb30111463d469b00d056f107b448db2`. No PR merge, base change, force-push or target-environment verification is claimed.


## Current exact-head evidence — durable history synchronization, 2026-11-29 20:07 MSK

- PR #125 HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525`; base branch #121 HEAD `4456fc58f86781461f5e7a7b93763577a20a29d6`; live compare **6 ahead / 0 behind**.
- Merge commit [57e1fbe](https://github.com/pitgpt/project-galaxy-android/commit/57e1fbe9f91d951e5763fbd9f75d683865bb9525) has parents [#121 HEAD](https://github.com/pitgpt/project-galaxy-android/commit/4456fc58f86781461f5e7a7b93763577a20a29d6) and prior #125 HEAD [465955c](https://github.com/pitgpt/project-galaxy-android/commit/465955cac881e83f7466bff4131b03c70976ef98). The tree uses the current #121 tree plus five existing #125 implementation/test paths and an additive API fixture retaining both PRs' assertions.
- Backend CI [#46287711285](https://github.com/pitgpt/project-galaxy-android/actions/runs/46287711285): **PASS — 79 passed, 1 Starlette/AnyIO deprecation warning** on the exact new HEAD.
- PR #125 remains OPEN / Draft; no merge into main, base change or target-environment verification.
- Next edge: PR #126 HEAD `fbb99039733d81299fa91bdce0737dccbb8e3f13` is **38 ahead / 8 behind** the new #125 base and requires forward synchronization plus exact-head CI.


## Current exact-head evidence — PR #126 model composition synchronization — 2026-11-29

- PR #126: [OpenAI-compatible Core composition](https://github.com/pitgpt/project-galaxy-android/pull/126), branch `feature/lila-core-openai-compatible-composition`.
- New HEAD / merge commit: `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`; current base #125 HEAD: `57e1fbe9f91d951e5763fbd9f75d683865bb9525`; branch compare: **39 ahead / 0 behind**.
- Merge parents: current #125 HEAD first, prior #126 HEAD `fbb99039733d81299fa91bdce0737dccbb8e3f13` second. Parent-side delta was limited to `docs/architecture/LILA_CORE_ARCHITECTURE.md` and `docs/research/EMERGENT_FUNCTIONAL_PERSONHOOD.md`; no #126 backend source path was replaced.
- Changed implementation/test paths retained: `.github/workflows/lila-core-backend-ci.yml`, backend config/Docker Compose, `lila_core/adapters.py`, `contracts.py`, `memory.py`, `openai_compatible.py`, `service.py`, `sqlite_store.py`, `main.py`, and the corresponding API/composition/provider/service/store/deployment tests.
- Exact-head Backend CI [#46293330272](https://github.com/pitgpt/project-galaxy-android/actions/runs/46293330272): **PASS — 129 passed, 1 existing Starlette/AnyIO deprecation warning**. Compose validation, image build and named-volume recreation smoke also passed.
- Status: Implemented + exact-head CI-tested in OPEN / Draft; not main-integrated, not live-provider/device/production verified.

### Next downstream sources

- PR #127 [Galaxy authenticated chat client](https://github.com/pitgpt/project-galaxy-android/pull/127): current HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f`, 28 ahead / 0 behind live #126; exact push and PR CI #46298135533/#46298140866 both PASS.
- PR #128 [OpenAI-compatible model discovery](https://github.com/pitgpt/project-galaxy-android/pull/128): current HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63`, 4 ahead / 0 behind live #126; exact Backend CI #46303867073 PASS (145 passed, 1 warning). MockTransport only.
- PR #129 provider registry is now 57 ahead / 10 behind the updated #128 head; its previous exact-head CI does not validate the new parent ancestry.


## Current exact-head evidence — PR #127 and #128 — 2026-11-29 23:00 MSK

- #127 HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f`, current #126 base branch head `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`, compare 28 ahead / 0 behind. Push CI #46298135533 and PR CI #46298140866 both passed 3/3 jobs; backend 129 passed / 1 warning, Android unit tests and debug APK build/upload passed. Artifact #15324728128, 35,664,091 bytes, uploaded ZIP digest `2f1d1c7939e5950c41986ca92f03d965c80797111f5952d7f8b235252e232663`.
- #128 HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63`, current #126 base branch head `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`, compare 4 ahead / 0 behind. Exact-head Backend CI #46303867073 passed Compose validation, image build, named-volume recreation and 145 backend tests / 1 warning.
- #128 only verifies the non-generative `/models` discovery route. No live LM Studio, Ollama, llama.cpp, cloud provider or chat-completion request was executed.
- #129 is 57 ahead / 10 behind the new #128 branch; sequential forward synchronization and exact-head CI are required through #129 → #130 → #132 → #145.


## P0-C provider registry synchronization — 2026-11-30 00:04 MSK

- PR #129 current branch `feature/lila-encrypted-provider-registry`: HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`; parents current #128 `f96f9704c317c4d6bc7758b35391d6076f424a63` first and prior #129 `0cc2276b80eb1b51589b6c1b3340db938b0b778f` second; compare 58 ahead / 0 behind.
- Changed implementation/test paths preserved: provider registry, DNS-pinned egress transport, model routing, encrypted SQLite provider/selection records, authenticated CRUD/probe/test-chat routes and regression tests. Parent-side delta was limited to two documentation files from #128.
- Exact-head Backend CI [#46309976608](https://github.com/pitgpt/project-galaxy-android/actions/runs/46309976608): PASS — 226 passed, 1 existing deprecation warning; Compose, image build, mounted secret and named-volume checks passed.
- Secret-log scan: ephemeral CI storage key is masked before export; no provider test credential or unmasked storage-key value was found in the job log.
- Next source: PR #130 at `29f4c9ebe94a0cddc8523f65ac454252b8109416`, 79 ahead / 11 behind new #129; its old exact-head Android CI does not validate the updated parent. #132 and #145 follow after #130.


## Knowledge Base current HEAD — 2026-11-30 00:09 MSK

- Existing Draft PR #146, branch `docs/galaxy-knowledge-base`: HEAD `3bfa1365aaf27e073005c58838aec86a357f909b`; live compare with main `fa790c1cfb30111463d469b00d056f107b448db2`: **37 ahead / 0 behind**.
- Exact-head Android CI [#46310244082](https://github.com/pitgpt/project-galaxy-android/actions/runs/46310244082): **3/3 PASS** — backend 22 passed / 1 warning, Android unit tests passed, Debug APK assembled and uploaded.
- Artifact [#15329836932](https://github.com/pitgpt/project-galaxy-android/actions/runs/46310244082/artifacts/15329836932): 35,629,018 bytes; GitHub archive digest `sha256:c5d06de153bfe958d8ab5b9c5599d0ee84a265ec960882c3ba78478e91777344`.
- The artifact is a CI build only; no physical-device validation is implied. PR #146 remains OPEN / Draft and is not integrated into main.


## 2026-11-30 04:03 MSK — P0-B identity synchronization and exact-head evidence

- PR #145: [Core-owned versioned Lila identity](https://github.com/pitgpt/project-galaxy-android/pull/145), branch `feature/lila-core-identity-snapshot`, HEAD `ea0859f61892ebee09c9e92176888434d49616bb`, base #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`; live compare 24 ahead / 0 behind.
- Backend CI [#46326872686](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872686): PASS on exact HEAD.
- Android CI [#46326872679](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872679): PASS 7/7 on exact HEAD; Android run duration 22m31s. Jobs include backend tests, Android unit/instrumentation, Windows PowerShell 5.1/7 self-tests, authenticated ComfyUI CPU lifecycle, live Ollama + llama.cpp + ComfyUI Android/Core E2E and Debug APK build.
- APK artifact [#15337176281](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872679/artifacts/15337176281): 40,294,188 bytes; archive digest `sha256:94c60eb0b2d6fdfd700e8603e5183b2c335b9086a2c96487cfde7b98d7940492`; expires 2026-12-14 00:28:30 UTC.
- Current stack edges: #130→#129 80/0; #132→#130 164/0; #145→#132 24/0. PR #146 before this refresh was HEAD `28aec0e7c75ab6fec684b175538eea237aa60cc2`, 38/0 over main, with exact-head Android CI #46310601661 PASS 3/3.
- Evidence boundary: Draft/emulator CI only. No physical Android, user-Windows LM Studio, live cloud provider, SDXL GPU or Desktop executable verification. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`.
## Latest durable backfill evidence — 2026-12-01

| PR / branch | Exact HEAD | Live compare | Exact-head CI |
|---|---|---:|---|
| #145 Lila Core | `54d36206b31770c559c0a6644e505eae3c62e23a` | 52/0 over #132 `f0fb9f74a7cc64759e54190c272946d3ad795e21` | Backend [#46718605659](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718605659) PASS (375 passed, 2 skipped, 1 warning); Android [#46718606156](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718606156) PENDING at documentation time |
| #146 Knowledge Base, pre-refresh | `259ec64bd6ef16ee4a5b47e2d1aedfe690e7c5e9` | 56/0 over main | Android [#46710858688](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710858688) PASS (3/3); this documentation commit supersedes that HEAD |

The #145 backfill implementation adds schema v10 durable HMAC checkpoints, a five-minute lease, keyset progress and an explicit 16-record maintenance operation. Tests cover restart, owner isolation, lease expiry, mutation invalidation, encrypted persistence and schema migration. No real-provider backfill or automatic scheduling is claimed.

## Latest exact-head evidence — 2026-12-01 bounded keyset semantic retrieval

| PR / branch | Exact HEAD | Live compare | Exact-head CI |
|---|---|---:|---|
| #128 provider discovery | f96f9704c317c4d6bc7758b35391d6076f424a63 | 4/0 over #126 | Backend [#46303867073](https://github.com/pitgpt/project-galaxy-android/actions/runs/46303867073) PASS |
| #129 provider registry | 080eddbe7cdb1973a002bbc52bdb4785ef1f3541 | 58/0 over #128 | Backend [#46309976608](https://github.com/pitgpt/project-galaxy-android/actions/runs/46309976608) PASS |
| #130 Android provider/settings + SQLCipher | 8867113c754c9b02187e56339608a66206ac832c | 80/0 over #129 | Android [#46314995483](https://github.com/pitgpt/project-galaxy-android/actions/runs/46314995483) PASS (5/5) |
| #132 ComfyUI integration | f0fb9f74a7cc64759e54190c272946d3ad795e21 | 164/0 over #130 | Android [#46320982330](https://github.com/pitgpt/project-galaxy-android/actions/runs/46320982330) PASS (7/7) |
| #145 Lila Core + keyset historical vectors | 13846aee6f3bf8f9dfc1f73cf63ede68632f5d74 | 50/0 over #132 | Backend [#46710079174](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079174) PASS (371 passed, 2 skipped, 1 warning); Android [#46710079171](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079171) PENDING |
| #146 Knowledge Base (pre-refresh HEAD) | 15e0a7b9d518d0b2fd3f8118613eade871d8ae93 | 55/0 over main | Android [#46690188100](https://github.com/pitgpt/project-galaxy-android/actions/runs/46690188100) PASS (3/3); this refresh requires its own exact-head run |

PR #145 now follows up to three keyset pages of already-indexed historical vectors, each bounded at 128 records. Cursor scope is tied to the authenticated owner and exact embedding profile through HMAC-derived keys. Each page is validated by the existing encrypted store; the query remains capped at 384 historical candidates plus the recent 31-record window. It does not backfill unindexed memories or scan the entire history.

Audit #19 reported one pending exact-head workflow at its cutoff; that run was #145 Android CI #46678230178 and has since completed PASS 7/7. The new #145 HEAD 13846aee has its own Backend PASS but Android CI is still in progress. PR #145 metadata base SHA remains stale; live compare is authoritative.

All PRs remain OPEN / Draft. Main remains fa790c1cfb30111463d469b00d056f107b448db2. No physical Android, user-Windows, live LM Studio/cloud-provider or SDXL GPU verification is implied.

## Базовый срез main

**Commit:** fa790c1cfb30111463d469b00d056f107b448db2  
**Дата среза:** 2026-11-28

### Канонические документы main

| Источник | Для чего используется |
|---|---|
| README.md | Bootstrap overview, build, privacy и ссылки на основные компоненты; baseline wording о backend/voice/rate limiter было частично устаревшим и уточняется в PR #146 |
| docs/architecture/LILA_CORE_ARCHITECTURE.md | Целевая экосистемная схема Galaxy/Lila Core/clients, основные инварианты |
| docs/architecture/realtime-session-security.md | Realtime credential security boundary и API contract |
| docs/architecture/realtime-session-lifecycle.md | Redis lease policy, lifecycle и concurrency model |
| .github/workflows/android-ci.yml | Точный состав CI в main baseline |
| backend/README.md | Backend setup, environment, production hardening caveats |

### Основные файлы Android

- app/src/main/java/com/pitgpt/galaxy/GalaxyApplication.kt
- app/src/main/java/com/pitgpt/galaxy/MainActivity.kt
- app/src/main/java/com/pitgpt/galaxy/core/model/
- app/src/main/java/com/pitgpt/galaxy/core/repository/
- app/src/main/java/com/pitgpt/galaxy/core/usecase/
- app/src/main/java/com/pitgpt/galaxy/data/auth/AndroidKeystoreSessionManager.kt
- app/src/main/java/com/pitgpt/galaxy/data/local/GalaxyDatabase.kt
- app/src/main/java/com/pitgpt/galaxy/data/local/GalaxyDatabaseFactory.kt
- app/src/main/java/com/pitgpt/galaxy/data/voice/RealtimeWebRtcClient.kt
- app/src/main/java/com/pitgpt/galaxy/ui/GalaxyHome.kt

### Основные файлы backend

- backend/galaxy_backend/main.py
- backend/galaxy_backend/config.py
- backend/galaxy_backend/security.py
- backend/galaxy_backend/session_registry.py
- backend/Dockerfile
- backend/docker-compose.yml

## Открытые PR и проверочные источники

Статусы в этой таблице относятся к указанным exact HEAD SHA на момент создания снимка.

| PR / тема | Документы и код | Проверка |
|---|---|---|
| [#116 Core foundation](https://github.com/pitgpt/project-galaxy-android/pull/116) | docs/LILA_CORE_FOUNDATION.md, docs/PROJECT_GALAXY_LILA_ARCHITECTURE.md, docs/research/EMERGENT_FUNCTIONAL_PERSONHOOD.md | HEAD 48bf3daa…; Android CI run #46265042683 PASS (3/3) |
| [#118 context/memory](https://github.com/pitgpt/project-galaxy-android/pull/118) | backend/galaxy_backend/lila_core/context.py, memory.py and test_lila_core_context.py | HEAD 401b8221…; run #44848770732 passed on pre-sync code HEAD b195796; current docs-only merge HEAD has no exact-head CI |
| [#117 Desktop foundation](https://github.com/pitgpt/project-galaxy-android/pull/117) | docs/LILA_DESKTOP_MVP.md, docs/LILA_DESKTOP_SCOPE_DECISIONS.md | HEAD 9dd629fb…; Android CI run 577 success; no Windows runtime verification |
| [#126 OpenAI-compatible Core composition](https://github.com/pitgpt/project-galaxy-android/pull/126) | HTTPX model adapter, FastAPI lifespan composition, encrypted history and persistent-volume deployment | HEAD `f5e9e2a5…`; Backend CI #46293330272 PASS (129 passed, 1 warning) |
| [#127 Android Core chat](https://github.com/pitgpt/project-galaxy-android/pull/127) | Parallel HttpLilaTurnProvider, RoomConversationRepository and GalaxyHome integration; not canonical for active chain | HEAD `da66e03a…`; Android CI #46298140866 PASS (3/3); retained OPEN/Draft; compared against #130, no automatic merge |
| [#128 model discovery](https://github.com/pitgpt/project-galaxy-android/pull/128) | Bounded authenticated `/models` probe, non-secret response contract and HTTPX MockTransport tests | HEAD `f96f9704…`; Backend CI #46303867073 PASS (145 passed, 1 warning); no live runtime verification |
| [#129 provider registry](https://github.com/pitgpt/project-galaxy-android/pull/129) | backend/galaxy_backend/lila_core/provider_registry.py, provider_routing.py, provider_egress.py and tests | HEAD `080eddbe…`; 58/0 over #128; exact Backend CI #46309976608 PASS (226 passed, 1 warning); no live user runtime/cloud verification |
| [#130 Android provider/settings + storage](https://github.com/pitgpt/project-galaxy-android/pull/130) | Canonical Android chat/provider UI, encrypted database/media and pending-turn reconciliation | HEAD `8867113c…`; exact-head Android CI #46314995483 PASS (5/5); 80/0 over #129 |
| [#132 ComfyUI integration](https://github.com/pitgpt/project-galaxy-android/pull/132) | ComfyUI runtime, image-generation API/contracts, encrypted media, Room stores, image panel and live E2E scripts | HEAD `f0fb9f74…`; exact-head Android CI #46320982330 PASS (7/7); 164/0 over #130 |
| [#143 Agentic Runtime](https://github.com/pitgpt/project-galaxy-android/pull/143) | docs/architecture/LILA_AGENTIC_RUNTIME.md; dated design review and implementation plan | HEAD 6695505d…; Android CI run 1025 success; docs/design only |
| [#145 identity + Android projection](https://github.com/pitgpt/project-galaxy-android/pull/145) | Core identity/provenance, SQLite/Room revision persistence, GalaxyHome identity screen and Compose instrumentation | HEAD `ea0859f6…`; Backend CI #46326872686 PASS + Android CI #46326872679 PASS (7/7); 24/0 over #132 |
| [#146 Knowledge Base](https://github.com/pitgpt/project-galaxy-android/pull/146) | Versioned project state, feature matrix, component records, ADRs and source register | Pre-refresh HEAD `548ca181…`; Android CI #46333072223 PASS (3/3); 46/0 over main; this refresh requires new exact-head CI |

Full SHA values and current blocker detail are maintained in PROJECT_STATE.md. If a PR head moves, refresh this register and the project snapshot.

## Historical superseded CI failures — PR #145

- Android CI #1034 / run 46174409691 and Backend CI #157 / run 46174409705 failed on superseded HEADs e60529d / c6e33a5.
- The failures were caused by incomplete propagation of the required identity field into provider-connection context/test fixtures and missing test metadata/imports.
- They are historical evidence only; do not use them to describe the current PR head.

## Current exact-head evidence — PR #145

- Current HEAD: `065d2cdb79686d30e201d7d26000cb622754b253`; base #132 HEAD `74f0b4ba3e1aa2eef8027dc6803f44948100e0ac`; exact compare: **22 ahead / 0 behind**.
- Android UI sources: `app/src/main/java/com/pitgpt/galaxy/ui/LilaIdentityScreen.kt`, `app/src/androidTest/java/com/pitgpt/galaxy/ui/LilaIdentityScreenTest.kt`, and the GalaxyHome route/button in `app/src/main/java/com/pitgpt/galaxy/ui/GalaxyHome.kt`. Local CharacterProfile text is presentation metadata, not canonical identity.
- Backend CI run #46254913849 / run [46254913849](https://github.com/pitgpt/project-galaxy-android/actions/runs/46254913849): PASS — 325 passed, 2 skipped, 1 Starlette/AnyIO deprecation warning.
- Android CI run #46254913865 / run [46254913865](https://github.com/pitgpt/project-galaxy-android/actions/runs/46254913865): **7/7 jobs PASS** — backend tests, Android unit tests, instrumentation, Windows PowerShell 5.1/7 self-tests, production ComfyUI CPU lifecycle, Live Android/Core E2E and APK build.
- The identity screen is read-only and obtains the canonical snapshot through the existing authenticated repository. It has no local/bundled persona fallback; its two Compose tests cover successful rendering and failure/redaction/retry.
- Live API 33 E2E: Ollama native inference, llama.cpp OpenAI-compatible inference, same identity revision across provider switching and explicit fallback, durable fallback disclosure/idempotent replay, same-conversation ComfyUI CPU image job, per-message Room identity revision, SQLCipher/WAL integrity and encrypted media readback after independent database reopen.
- Image regression tests in Backend CI cover queued-only cancellation, ambiguous post-send non-retry, duplicate idempotency, service-restart recovery and encrypted result history.
- ComfyUI live workflow is deterministic EmptyImage → SaveImage at 64×64. It does not prove SDXL or GPU inference. Galaxy settings includes a validated `lila.sdxl.v1` workflow builder; the Windows script can require an exact checkpoint name.
- Observed Android workflow execution span: approximately 34m22s; Live Android/Core E2E job: approximately 32m25s. Both exceeded the 30-minute threshold but completed successfully; no job remains pending or stuck.
- APK artifact [#15301435032](https://github.com/pitgpt/project-galaxy-android/actions/runs/46254913865/artifacts/15301435032): 40,294,401 bytes; GitHub-reported digest `sha256:f30b7df5695e5323a66a0eb922fdbd7886cd28fc369b8ae45b41cdc3d85f77b8`; expires 2026-12-13 07:31:49 UTC. Artifact was not downloaded or locally re-hashed in this run.

This evidence applies to the Draft branch only. It does not claim merge into main, physical Android verification, live LM Studio on the user's Windows machine, SDXL GPU inference or a Desktop executable.

## Latest exact-head evidence — 2026-12-01 04:03 MSK

- Latest standalone audit at 00:58 MSK: 129 OPEN/Draft PRs, 129/129 commit-scoped workflow conclusions PASS; step-level details covered 36 runs / 122 jobs, while 94 PRs remain NOT VERIFIED at step level.
- Active branch comparisons rechecked: #126→#127 28/0; #128→#129 58/0; #129→#130 80/0; #130→#132 164/0; #132→#145 24/0; #146→main 46/0.
- Current exact-head workflow runs: #127 #46298140866 PASS (3/3); #128 #46303867073 PASS; #129 #46309976608 PASS; #130 #46314995483 PASS (5/5); #132 #46320982330 PASS (7/7); #145 #46326872686 Backend PASS and #46326872679 Android PASS (7/7); #146 #46333072223 PASS (3/3).
- #127→#130 is diverged (116 ahead / 2 behind). #130 is selected as canonical for the active product chain; #127 remains OPEN/Draft and untouched. The two #127-only commits were reviewed: one is a CI branch-filter change, the other a merge commit; the two docs in its net delta are byte-identical on #130, and no unique Kotlin/backend product code remains. Decision/review: issue #144 comments [#7297075835](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297075835) and [#7297149159](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297149159).
- No product PR was merged. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`. Physical Android, live Windows LM Studio/cloud and SDXL GPU acceptance remain open.

## Source maintenance

When adding a new subsystem:
1. Add its canonical design/source file here.
2. Record current branch/commit or PR.
3. Record exact-head CI results if a test claim is made.
4. Mark the source as Draft/approved/implemented as appropriate.
5. Remove obsolete entries only after the history is retained in CHANGELOG or ADR.


## Current branch synchronization evidence — 2026-11-29 17:58 MSK

- PR #116 HEAD `48bf3daab5a7607cded35b0bd16f7c7fa576af72`; base main `fa790c1cfb30111463d469b00d056f107b448db2`; compare 14 ahead / 0 behind; exact-head Android CI [#46265042683](https://github.com/pitgpt/project-galaxy-android/actions/runs/46265042683) PASS, 3/3.
- PR #118 HEAD `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`; base #116 HEAD `48bf3daab5a7607cded35b0bd16f7c7fa576af72`; compare 6 ahead / 0 behind; exact-head Backend CI [#46270245081](https://github.com/pitgpt/project-galaxy-android/actions/runs/46270245081) PASS.
- PR #119 HEAD `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`; base #118 HEAD `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`; compare 8 ahead / 0 behind; exact-head Backend CI [#46275718155](https://github.com/pitgpt/project-galaxy-android/actions/runs/46275718155) PASS, 47 passed / 1 warning. The proper merge tree preserves five #119 backend adapter/service/test paths and inherits the two non-overlapping #118 parent documentation files.
- PR #121 current head `e33ea90baee5efa523a98cd6b6ec691ba955e2dc` compares 6 ahead / 6 behind the new #119 base. It is the next dependency to reconcile; no descendant was changed.
- PR #146 previous HEAD `78dc8ccd272e78a4df0cf1610bb55bd5d7431ebc` exact-head Android CI [#46270429013](https://github.com/pitgpt/project-galaxy-android/actions/runs/46270429013) PASS, 3/3. The current refresh will require its own exact-head CI.
- All product PRs remain Draft. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`; no target-environment verification is inferred from CI.

## Current branch synchronization evidence — 2026-11-29 19:03 MSK

- PR #121 HEAD `4456fc58f86781461f5e7a7b93763577a20a29d6`; live base ref #119 HEAD `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`; compare **7 ahead / 0 behind**.
- The forward-only merge commit preserves the current #119 tree and #121's five backend paths: `config.py`, `main.py`, `security.py`, `test_lila_core_api.py`, and `test_lila_turn_rate_limiter.py`. Parent documentation files `docs/architecture/LILA_CORE_ARCHITECTURE.md` and `docs/research/EMERGENT_FUNCTIONAL_PERSONHOOD.md` remain present.
- Exact-head Lila Core Backend CI [#46282105699](https://github.com/pitgpt/project-galaxy-android/actions/runs/46282105699): **PASS — 64 passed, 1 existing Starlette/AnyIO deprecation warning**.
- #121 implements authenticated route and per-user rate limiting, but its service is still injected optionally. The default app has no production Core composition root; a request without injection fails closed with 503. Do not mark model-powered chat ready.
- Immediate child #125 is 5 ahead / 7 behind and has an additive overlap in `backend/tests/test_lila_core_api.py`; inspect and merge that test change deliberately before updating its branch.
- PR #146 prior HEAD `e368152fae3857f64570c488a16fd8c94b1a06ce` passed Android CI [#46275870423](https://github.com/pitgpt/project-galaxy-android/actions/runs/46275870423), 3/3 jobs, after retrying only the failed unit-test job. Debug APK artifact #15318347474 was uploaded. New docs HEAD requires new exact-head CI.
- Main remains `fa790c1cfb30111463d469b00d056f107b448db2`. No PR merge, base change, force-push or target-environment verification is claimed.


## Current exact-head evidence — durable history synchronization, 2026-11-29 20:07 MSK

- PR #125 HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525`; base branch #121 HEAD `4456fc58f86781461f5e7a7b93763577a20a29d6`; live compare **6 ahead / 0 behind**.
- Merge commit [57e1fbe](https://github.com/pitgpt/project-galaxy-android/commit/57e1fbe9f91d951e5763fbd9f75d683865bb9525) has parents [#121 HEAD](https://github.com/pitgpt/project-galaxy-android/commit/4456fc58f86781461f5e7a7b93763577a20a29d6) and prior #125 HEAD [465955c](https://github.com/pitgpt/project-galaxy-android/commit/465955cac881e83f7466bff4131b03c70976ef98). The tree uses the current #121 tree plus five existing #125 implementation/test paths and an additive API fixture retaining both PRs' assertions.
- Backend CI [#46287711285](https://github.com/pitgpt/project-galaxy-android/actions/runs/46287711285): **PASS — 79 passed, 1 Starlette/AnyIO deprecation warning** on the exact new HEAD.
- PR #125 remains OPEN / Draft; no merge into main, base change or target-environment verification.
- Next edge: PR #126 HEAD `fbb99039733d81299fa91bdce0737dccbb8e3f13` is **38 ahead / 8 behind** the new #125 base and requires forward synchronization plus exact-head CI.


## Current exact-head evidence — PR #126 model composition synchronization — 2026-11-29

- PR #126: [OpenAI-compatible Core composition](https://github.com/pitgpt/project-galaxy-android/pull/126), branch `feature/lila-core-openai-compatible-composition`.
- New HEAD / merge commit: `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`; current base #125 HEAD: `57e1fbe9f91d951e5763fbd9f75d683865bb9525`; branch compare: **39 ahead / 0 behind**.
- Merge parents: current #125 HEAD first, prior #126 HEAD `fbb99039733d81299fa91bdce0737dccbb8e3f13` second. Parent-side delta was limited to `docs/architecture/LILA_CORE_ARCHITECTURE.md` and `docs/research/EMERGENT_FUNCTIONAL_PERSONHOOD.md`; no #126 backend source path was replaced.
- Changed implementation/test paths retained: `.github/workflows/lila-core-backend-ci.yml`, backend config/Docker Compose, `lila_core/adapters.py`, `contracts.py`, `memory.py`, `openai_compatible.py`, `service.py`, `sqlite_store.py`, `main.py`, and the corresponding API/composition/provider/service/store/deployment tests.
- Exact-head Backend CI [#46293330272](https://github.com/pitgpt/project-galaxy-android/actions/runs/46293330272): **PASS — 129 passed, 1 existing Starlette/AnyIO deprecation warning**. Compose validation, image build and named-volume recreation smoke also passed.
- Status: Implemented + exact-head CI-tested in OPEN / Draft; not main-integrated, not live-provider/device/production verified.

### Next downstream sources

- PR #127 [Galaxy authenticated chat client](https://github.com/pitgpt/project-galaxy-android/pull/127): current HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f`, 28 ahead / 0 behind live #126; exact push and PR CI #46298135533/#46298140866 both PASS.
- PR #128 [OpenAI-compatible model discovery](https://github.com/pitgpt/project-galaxy-android/pull/128): current HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63`, 4 ahead / 0 behind live #126; exact Backend CI #46303867073 PASS (145 passed, 1 warning). MockTransport only.
- PR #129 provider registry is now 57 ahead / 10 behind the updated #128 head; its previous exact-head CI does not validate the new parent ancestry.


## Current exact-head evidence — PR #127 and #128 — 2026-11-29 23:00 MSK

- #127 HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f`, current #126 base branch head `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`, compare 28 ahead / 0 behind. Push CI #46298135533 and PR CI #46298140866 both passed 3/3 jobs; backend 129 passed / 1 warning, Android unit tests and debug APK build/upload passed. Artifact #15324728128, 35,664,091 bytes, uploaded ZIP digest `2f1d1c7939e5950c41986ca92f03d965c80797111f5952d7f8b235252e232663`.
- #128 HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63`, current #126 base branch head `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`, compare 4 ahead / 0 behind. Exact-head Backend CI #46303867073 passed Compose validation, image build, named-volume recreation and 145 backend tests / 1 warning.
- #128 only verifies the non-generative `/models` discovery route. No live LM Studio, Ollama, llama.cpp, cloud provider or chat-completion request was executed.
- #129 is 57 ahead / 10 behind the new #128 branch; sequential forward synchronization and exact-head CI are required through #129 → #130 → #132 → #145.


## P0-C provider registry synchronization — 2026-11-30 00:04 MSK

- PR #129 current branch `feature/lila-encrypted-provider-registry`: HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`; parents current #128 `f96f9704c317c4d6bc7758b35391d6076f424a63` first and prior #129 `0cc2276b80eb1b51589b6c1b3340db938b0b778f` second; compare 58 ahead / 0 behind.
- Changed implementation/test paths preserved: provider registry, DNS-pinned egress transport, model routing, encrypted SQLite provider/selection records, authenticated CRUD/probe/test-chat routes and regression tests. Parent-side delta was limited to two documentation files from #128.
- Exact-head Backend CI [#46309976608](https://github.com/pitgpt/project-galaxy-android/actions/runs/46309976608): PASS — 226 passed, 1 existing deprecation warning; Compose, image build, mounted secret and named-volume checks passed.
- Secret-log scan: ephemeral CI storage key is masked before export; no provider test credential or unmasked storage-key value was found in the job log.
- Next source: PR #130 at `29f4c9ebe94a0cddc8523f65ac454252b8109416`, 79 ahead / 11 behind new #129; its old exact-head Android CI does not validate the updated parent. #132 and #145 follow after #130.


## Knowledge Base current HEAD — 2026-11-30 00:09 MSK

- Existing Draft PR #146, branch `docs/galaxy-knowledge-base`: HEAD `3bfa1365aaf27e073005c58838aec86a357f909b`; live compare with main `fa790c1cfb30111463d469b00d056f107b448db2`: **37 ahead / 0 behind**.
- Exact-head Android CI [#46310244082](https://github.com/pitgpt/project-galaxy-android/actions/runs/46310244082): **3/3 PASS** — backend 22 passed / 1 warning, Android unit tests passed, Debug APK assembled and uploaded.
- Artifact [#15329836932](https://github.com/pitgpt/project-galaxy-android/actions/runs/46310244082/artifacts/15329836932): 35,629,018 bytes; GitHub archive digest `sha256:c5d06de153bfe958d8ab5b9c5599d0ee84a265ec960882c3ba78478e91777344`.
- The artifact is a CI build only; no physical-device validation is implied. PR #146 remains OPEN / Draft and is not integrated into main.


## 2026-11-30 04:03 MSK — P0-B identity synchronization and exact-head evidence

- PR #145: [Core-owned versioned Lila identity](https://github.com/pitgpt/project-galaxy-android/pull/145), branch `feature/lila-core-identity-snapshot`, HEAD `ea0859f61892ebee09c9e92176888434d49616bb`, base #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`; live compare 24 ahead / 0 behind.
- Backend CI [#46326872686](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872686): PASS on exact HEAD.
- Android CI [#46326872679](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872679): PASS 7/7 on exact HEAD; Android run duration 22m31s. Jobs include backend tests, Android unit/instrumentation, Windows PowerShell 5.1/7 self-tests, authenticated ComfyUI CPU lifecycle, live Ollama + llama.cpp + ComfyUI Android/Core E2E and Debug APK build.
- APK artifact [#15337176281](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872679/artifacts/15337176281): 40,294,188 bytes; archive digest `sha256:94c60eb0b2d6fdfd700e8603e5183b2c335b9086a2c96487cfde7b98d7940492`; expires 2026-12-14 00:28:30 UTC.
- Current stack edges: #130→#129 80/0; #132→#130 164/0; #145→#132 24/0. PR #146 before this refresh was HEAD `28aec0e7c75ab6fec684b175538eea237aa60cc2`, 38/0 over main, with exact-head Android CI #46310601661 PASS 3/3.
- Evidence boundary: Draft/emulator CI only. No physical Android, user-Windows LM Studio, live cloud provider, SDXL GPU or Desktop executable verification. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`.


## Live source update — 2026-12-02 09:31 MSK

- PR #145, branch `feature/lila-core-identity-snapshot`, HEAD `dc4594229e0edc261c8d3fb2f72359183a71c512`, OPEN / Draft, 68 ahead / 0 behind #132. Exact-head Backend CI #46824898258 PASS (387 passed, 2 skipped, 1 existing warning); Android CI #46824898213 IN PROGRESS. The current code slice adds installed-APK backup exclusion instrumentation and a merged-manifest verifier with regression tests.
- PR #146, branch `docs/galaxy-knowledge-base`, HEAD `0a8873c2cf7a3b11b4222e1cbd7fff0444be07e5`, OPEN / Draft, 76 ahead / 0 behind main. Exact-head Android CI #46808412163 PASS, 3/3 jobs.
- Audit source: Galaxy Dev Audit #23 (2026-12-02 08:35:24–08:41:06 MSK), 129 OPEN/Draft PRs, 133/133 exact-head workflow PASS at its cutoff; it predates #145 HEAD `dc459422`.


- The Lila Core Backend CI push trigger explicitly includes `feature/lila-memory-consolidation-review-api`; its pull-request path filter also watches `.github/workflows/lila-core-backend-ci.yml`. This does not alter client workflow triggers.


## 2026-12-02 — authenticated Core SQLite backup and restore

- Implementation: backend/galaxy_backend/lila_core/sqlite_store.py — SqliteLilaStore.create_backup() and SqliteLilaStore.restore_backup().
- Regression coverage: backend/tests/test_lila_core_sqlite_store.py — encrypted history/memory recovery, owner isolation, committed-WAL snapshot, private file permissions, wrong-key and manifest/database tampering rejection, no-overwrite and insecure-directory checks.
- Operator contract: backend/README.md; architecture boundary: docs/architecture/LILA_CORE_ARCHITECTURE.md.
- The first exact-head run for the slice, #46895936231, reported 402 passed / 4 skipped and one test-only NameError caused by a missing os import in the new tamper test. The import is corrected in the follow-up revision. That failed run validates only its superseded SHA; check the current #147 HEAD for fresh exact-head evidence.
- No automatic backup schedule, off-site replication, production restore drill, image/media backup, Redis backup or main integration is claimed.



## 2026-12-03 transcript integrity sources

- `backend/galaxy_backend/lila_core/sqlite_store.py` — schema v12, per-message transcript HMAC chain, authenticated conversation seal, history/append/backup/restore verification, and v11 migration.
- `backend/tests/test_lila_core_sqlite_store.py` — deletion/truncation, missing-seal, and v11 migration regression coverage.
- Implementation commit: [`dc07dd4476b7`](https://github.com/pitgpt/project-galaxy-android/commit/dc07dd4476b7a91aec9ff1c5fa10682c395b90e2).
- Exact-head Backend CI: [run #46975672977](https://github.com/pitgpt/project-galaxy-android/actions/runs/46975672977) — in progress at the time of this source-register update; inspect the run before claiming full acceptance.


## Legacy v11 backup restore migration invocation fix — 2026-12-03

- Draft PR #147: `backend/galaxy_backend/lila_core/sqlite_store.py`, commit [`1e21ed3`](https://github.com/pitgpt/project-galaxy-android/commit/1e21ed326590ad5fb211e534328ea308b2d3c0c4).
- Exact-head regression failure evidence: Backend CI [#47048698769](https://github.com/pitgpt/project-galaxy-android/actions/runs/47048698769), 430 passed / 4 skipped / 1 failed. Failure was `test_restore_authenticated_v11_backup_migrates_isolated_copy_to_v12`: async `initialize()` was called synchronously, so migration never executed.
- Fix calls `_ensure_initialized_sync()` within the existing restore worker, avoiding an un-awaited coroutine and preserving the fail-closed post-migration schema, AEAD and transcript-seal checks.
- New exact-head CI must run before this fix is accepted. No Android or Windows tests.
