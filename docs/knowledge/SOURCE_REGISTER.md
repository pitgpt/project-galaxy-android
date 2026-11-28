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
| [#116 Core foundation](https://github.com/pitgpt/project-galaxy-android/pull/116) | docs/LILA_CORE_FOUNDATION.md, docs/PROJECT_GALAXY_LILA_ARCHITECTURE.md, docs/research/EMERGENT_FUNCTIONAL_PERSONHOOD.md | HEAD e330e119…; Android CI run 1022 success |
| [#117 Desktop foundation](https://github.com/pitgpt/project-galaxy-android/pull/117) | docs/LILA_DESKTOP_MVP.md, docs/LILA_DESKTOP_SCOPE_DECISIONS.md | HEAD 9dd629fb…; Android CI run 577 success; no Windows runtime verification |
| [#127 Android Core chat](https://github.com/pitgpt/project-galaxy-android/pull/127) | HttpLilaTurnProvider, RoomConversationRepository and GalaxyHome integration | HEAD 3507a8b3…; Android CI run 894 success |
| [#129 provider registry](https://github.com/pitgpt/project-galaxy-android/pull/129) | backend/galaxy_backend/lila_core/provider_registry.py, provider_routing.py, provider_egress.py and tests | HEAD 0cc2276b…; Lila Core Backend CI run 150 success |
| [#130 Android provider/settings + storage](https://github.com/pitgpt/project-galaxy-android/pull/130) | EncryptedDatabaseKeyStore, GalaxyDatabaseFactory, SQLCipher helper, encrypted media, provider UI and Core clients | HEAD 31efded…; Android CI run 715 success |
| [#132 ComfyUI integration](https://github.com/pitgpt/project-galaxy-android/pull/132) | ComfyUI runtime, image-generation API/contracts, encrypted media, Room stores, image panel and live E2E scripts | HEAD 74f0b4ba…; Android CI run 1028; 7/7 jobs PASS, including production ComfyUI CPU smoke and Live Android/Core companion E2E |
| [#143 Agentic Runtime](https://github.com/pitgpt/project-galaxy-android/pull/143) | docs/architecture/LILA_AGENTIC_RUNTIME.md; dated design review and implementation plan | HEAD 6695505d…; Android CI run 1025 success; docs/design only |
| [#145 identity + Android projection](https://github.com/pitgpt/project-galaxy-android/pull/145) | backend/galaxy_backend/lila_core/identity.py, context.py, main.py; Android LilaIdentitySnapshot, HttpLilaIdentityRepository, HttpLilaTurnProvider and live instrumentation | HEAD c3114fe…; Backend CI #161 PASS; Android CI #1042 7/7 PASS, incl. live Android/Core E2E |

Full SHA values and current blocker detail are maintained in PROJECT_STATE.md. If a PR head moves, refresh this register and the project snapshot.

## Historical superseded CI failures — PR #145

- Android CI #1034 / run 46174409691 and Backend CI #157 / run 46174409705 failed on superseded HEADs e60529d / c6e33a5.
- The failures were caused by incomplete propagation of the required identity field into provider-connection context/test fixtures and missing test metadata/imports.
- They are historical evidence only; do not use them to describe the current PR head.

## Current exact-head evidence — PR #145

- Current HEAD: c3114feadd7884911fca5cb8c794fb63e5255d04; base #132 HEAD 74f0b4ba3e1aa2eef8027dc6803f44948100e0ac; 11 ahead / 0 behind.
- Backend CI #161 / run 46184777304: PASS — 320 passed, 2 skipped, 1 Starlette/AnyIO deprecation warning.
- Android CI #1042 / run 46184777288: 7/7 jobs PASS — backend tests, unit tests, instrumentation, Windows PowerShell 5.1/7 self-tests, production ComfyUI CPU lifecycle, Live Android/Core E2E and APK build.
- Live API 33 E2E: authenticated Core identity snapshot; Ollama native inference; llama.cpp OpenAI-compatible inference; same identity revision across provider switching; explicit fallback with durable disclosure and idempotent replay; same-conversation ComfyUI CPU image job; SQLCipher/WAL integrity and encrypted media readback after independent database reopen.
- ComfyUI workflow is deterministic EmptyImage → SaveImage at 64×64. It does not prove SDXL or GPU inference.
- APK artifact #15280520748: 40,277,635 bytes, archive SHA-256 4353ca5f2da84f6845803ecf3820546a7a45173ee36ff037fe3ae5c188690375, expires 2026-12-12 20:42:13 UTC.
- CI duration was 34m10s, over the 30-minute threshold by 4m10s. The long live E2E completed successfully; the final APK build took 55 seconds and passed. No job remains pending.

This evidence applies to the Draft branch only. It does not claim merge into main, physical Android verification, live LM Studio on the user's Windows machine, SDXL GPU inference or a Desktop executable.

## Source maintenance

When adding a new subsystem:
1. Add its canonical design/source file here.
2. Record current branch/commit or PR.
3. Record exact-head CI results if a test claim is made.
4. Mark the source as Draft/approved/implemented as appropriate.
5. Remove obsolete entries only after the history is retained in CHANGELOG or ADR.
