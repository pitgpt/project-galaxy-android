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
| [#145 identity snapshot](https://github.com/pitgpt/project-galaxy-android/pull/145) | backend/galaxy_backend/lila_core/identity.py, context.py, Core adapters/service and identity regressions | HEAD e60529d5…; Android CI run 1034 failed; Lila Core Backend CI run 157 failed |

Full SHA values and current blocker detail are maintained in PROJECT_STATE.md. If a PR head moves, refresh this register and the project snapshot.

## CI failure evidence — PR #145

Android CI run #1034 (workflow run 46174409691):
- live Ollama + llama.cpp + ComfyUI Android companion E2E failed;
- backend test job failed;
- Android unit/instrumentation jobs passed;
- ComfyUI production CPU smoke job passed;
- the context validation error reported missing required identity field.

Lila Core Backend CI run #157 (workflow run 46174409705):
- backend suite: 11 failed, 308 passed, 2 skipped;
- the failures include AssembledContext identity missing in several test paths and undefined PRIMARY_IDENTITY in provider registry test paths;
- this is consistent with incomplete identity-contract propagation through test fixtures/composition, not proof that the identity design itself is invalid.

Do not infer that the full issue is fixed from a passing unrelated branch or earlier parent run.

## Source maintenance

When adding a new subsystem:
1. Add its canonical design/source file here.
2. Record current branch/commit or PR.
3. Record exact-head CI results if a test claim is made.
4. Mark the source as Draft/approved/implemented as appropriate.
5. Remove obsolete entries only after the history is retained in CHANGELOG or ADR.
