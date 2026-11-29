# Source Register

Назначение реестра — показывать, откуда взяты архитектурные и статусные утверждения. Сводные документы Knowledge Base не заменяют исходные документы, код или проверочные логи.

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
| [#127 Android Core chat](https://github.com/pitgpt/project-galaxy-android/pull/127) | HttpLilaTurnProvider, RoomConversationRepository and GalaxyHome integration | HEAD 3507a8b3…; Android CI run 894 success |
| [#129 provider registry](https://github.com/pitgpt/project-galaxy-android/pull/129) | backend/galaxy_backend/lila_core/provider_registry.py, provider_routing.py, provider_egress.py and tests | HEAD 0cc2276b…; Lila Core Backend CI run 150 success |
| [#130 Android provider/settings + storage](https://github.com/pitgpt/project-galaxy-android/pull/130) | EncryptedDatabaseKeyStore, GalaxyDatabaseFactory, SQLCipher helper, encrypted media, provider UI and Core clients | HEAD 31efded…; Android CI run 715 success |
| [#132 ComfyUI integration](https://github.com/pitgpt/project-galaxy-android/pull/132) | ComfyUI runtime, image-generation API/contracts, encrypted media, Room stores, image panel and live E2E scripts | HEAD 74f0b4ba…; Android CI run 1028; 7/7 jobs PASS, including production ComfyUI CPU smoke and Live Android/Core companion E2E |
| [#143 Agentic Runtime](https://github.com/pitgpt/project-galaxy-android/pull/143) | docs/architecture/LILA_AGENTIC_RUNTIME.md; dated design review and implementation plan | HEAD 6695505d…; Android CI run 1025 success; docs/design only |
| [#145 identity + Android projection](https://github.com/pitgpt/project-galaxy-android/pull/145) | Core identity/provenance, SQLite/Room revision persistence, GalaxyHome identity screen and Compose instrumentation | HEAD 47ecaf36…; Backend CI run #46254913849 PASS (325 passed); Android CI run #46254913865 7/7 PASS, incl. instrumentation and live Android/Core E2E |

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

## Source maintenance

When adding a new subsystem:
1. Add its canonical design/source file here.
2. Record current branch/commit or PR.
3. Record exact-head CI results if a test claim is made.
4. Mark the source as Draft/approved/implemented as appropriate.
5. Remove obsolete entries only after the history is retained in CHANGELOG or ADR.


## Current branch synchronization evidence — 2026-11-29 16:56 MSK

- PR #116 HEAD `48bf3daab5a7607cded35b0bd16f7c7fa576af72`; base main `fa790c1cfb30111463d469b00d056f107b448db2`; compare 14 ahead / 0 behind; exact-head Android CI [#46265042683](https://github.com/pitgpt/project-galaxy-android/actions/runs/46265042683) PASS, 3/3 jobs.
- PR #118 HEAD `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`; base #116 HEAD `48bf3daab5a7607cded35b0bd16f7c7fa576af72`; compare 6 ahead / 0 behind. Merge commit parents are previous #118 HEAD `b195796cd6ca1cb42c217bfaf5dba6aaeb04c3a3` and current #116 HEAD. Only parent docs files were added; #118 backend files remain unchanged.
- Backend run [#44848770732](https://github.com/pitgpt/project-galaxy-android/actions/runs/44848770732) passed on pre-sync code HEAD `b195796cd6ca1cb42c217bfaf5dba6aaeb04c3a3`. The current #118 merge HEAD has no exact-head CI because the backend workflow path filter requires `backend/**` and Android CI only targets PRs to main. Do not claim exact-head validation for `401b8221...`.
- PR #119 remains at HEAD `2394ee99fa1007dfe28e57d879efc21a01d2a838`; compare against new #118 HEAD is 7 ahead / 5 behind. It is the next branch dependency requiring controlled forward synchronization.
- These states are Draft-only. No merge into main or target-environment verification is claimed.
