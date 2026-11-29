# Project State

**Дата снимка:** 2026-11-29 07:04 MSK  
**Репозиторий:** pitgpt/project-galaxy-android  
**Основной commit:** fa790c1cfb30111463d469b00d056f107b448db2  
**Default branch:** main  
**Статус снимка:** проверен по GitHub tree, README, architecture docs, исходному коду и выбранным открытым PR.

## Резюме

Project Galaxy — Android companion platform. В main существует базовая Android-реализация и FastAPI backend для аутентифицированной выдачи короткоживущих Realtime credentials и управления сессиями.

Большая часть следующего поколения Lila Core — provider-neutral turn processing, долговременная owner-scoped history/memory, registry локальных/облачных провайдеров, Core identity snapshot и ComfyUI integration — развивается в открытых Draft PR. Эти изменения нельзя считать частью main, пока они не интегрированы.

## Состояние main

### Android

- Один Gradle-модуль: app; Kotlin/Jetpack Compose.
- MainActivity — entry point; GalaxyHome — основной экран.
- Domain contracts для character, conversation, memory и realtime session расположены под core/model, core/repository и core/usecase.
- Room database находится в data/local, содержит CharacterEntity, ConversationMessageEntity и MemoryEntity.
- GalaxyDatabase имеет schema version 2, exportSchema=false. GalaxyDatabaseFactory использует Room databaseBuilder и migration 1→2.
- README main прямо указывает, что текущая Room database не зашифрована.
- Supabase authentication присутствует. AndroidKeystoreSessionManager шифрует сохранённую Supabase session через AES-GCM с ключом Android Keystore.
- RealtimeWebRtcClient содержит WebRTC transport для уже выданного краткоживущего client secret.
- Минимальная версия Android, указанная README: API 26; bytecode target: Java/Kotlin 17.

### Backend

- Отдельный FastAPI сервис в backend/galaxy_backend.
- JWT проверяется через JWKS; конфигурация задаёт issuer и audience. Код допускает RS256 и ES256.
- Долгоживущий OPENAI_API_KEY используется на серверной стороне; клиент получает short-lived Realtime client secret.
- Realtime endpoint: POST /v1/realtime/sessions.
- В main есть Redis-backed rate limiting и session registry для production-конфигурации; development/test использует in-memory fallback.
- Realtime session leases: максимум 2 активные сессии по умолчанию, срок lease 90 секунд, Android heartbeat каждые 30 секунд согласно architecture doc.
- Backend и Redis описаны Docker-конфигурацией.
- Production deployment и полноценная production identity-provider configuration в документации main не подтверждены.

### CI и сборка main

Workflow .github/workflows/android-ci.yml в main выполняет:
- gradle testDebugUnitTest;
- backend pytest;
- gradle assembleDebug;
- загрузку debug APK artifact.

В main не найден Gradle Wrapper (gradlew / gradle/wrapper отсутствуют в дереве на базовом commit). README также называет wrapper будущим улучшением. Инструментальные Android emulator tests не входят в этот workflow main на базовом commit.

## Важные открытые Draft PR

Ниже — выборка PR, непосредственно влияющих на целевую архитектуру. Статусы привязаны к проверенным SHA и не означают, что изменения включены в main.

| PR | Направление | HEAD SHA | Проверенный статус на момент снимка |
|---|---|---|---|
| [#116](https://github.com/pitgpt/project-galaxy-android/pull/116) | Lila Core foundation: provider-neutral contracts | e330e11911e33168fcd8d152f5e9ac26fdd84e6a | Android CI #1022 success |
| [#117](https://github.com/pitgpt/project-galaxy-android/pull/117) | Lila Desktop: visual-first product/design foundation | 9dd629fb020f30491278638daebcdf66121b9d53 | Android CI #577 success; Desktop executable not present |
| [#127](https://github.com/pitgpt/project-galaxy-android/pull/127) | Authenticated Android chat client for Lila Core | 3507a8b35d8006febffd0e72bd81812633dd1ac0 | Android CI #894 success |
| [#129](https://github.com/pitgpt/project-galaxy-android/pull/129) | Lila Core encrypted provider registry and model routing | 0cc2276b80eb1b51589b6c1b3340db938b0b778f | Lila Core Backend CI #150 success |
| [#130](https://github.com/pitgpt/project-galaxy-android/pull/130) | Android provider/model settings, Core chat wiring and encrypted local storage stack | 31efdeddf71a8582ac9b50c9b5ceb41168f099d9 | Android CI #715 success |
| [#132](https://github.com/pitgpt/project-galaxy-android/pull/132) | Full ComfyUI image-generation integration with Core chat | 74f0b4ba3e1aa2eef8027dc6803f44948100e0ac | Android CI run #1028: 7/7 jobs passed, including live Ollama + llama.cpp + ComfyUI Android companion E2E, production ComfyUI CPU smoke, instrumentation, tests and build |
| [#143](https://github.com/pitgpt/project-galaxy-android/pull/143) | Agentic Runtime architecture and staged implementation plan | 6695505db3349a719150085fc140976188a15e84 | Android CI #1025 success; documentation/design only |
| [#145](https://github.com/pitgpt/project-galaxy-android/pull/145) | Core-owned versioned identity snapshot + Android Room identity revision persistence | 941ca2d42ada829a3fe54d2836dbbb61d5c2f87c | Backend CI #168 PASS (325 passed, 2 skipped); Android CI #1050 7/7 PASS incl. live Android/Core, Ollama, llama.cpp and ComfyUI CPU E2E |

### Current blockers and caveats

**P0-A — encrypted local persistence.** The main baseline still has an unencrypted Room database. SQLCipher, WAL, Keystore fail-closed, plaintext migration/recovery, backup exclusions and AES-GCM media are developed in the open #130/#132/#145 stack. Exact-head Android CI #1050 passed 66 instrumentation tests; the live API 33 E2E verified SQLCipher integrity, WAL mode, independent Room/SQLCipher reopen with Keystore unwrap, and encrypted image readback. This remains Draft-stack emulator evidence, not physical-device backup/restore, hardware Keystore invalidation or power-loss acceptance.

**P0-B — real provider-neutral Lila Core identity and chat.** PR #145 HEAD `941ca2d42ada829a3fe54d2836dbbb61d5c2f87c` implements the canonical `lila.primary` snapshot, digest validation, authenticated identity endpoint, fail-closed context assembly, provider-neutral prompt envelope, server-owned canonical/legacy provenance, durable Core identity revision and Android per-assistant-message Room identity revision (Room schema 6→7; Core SQLite schema 7→8). Backend CI #168 passed (325 passed, 2 skipped, 1 deprecation warning); Android CI #1050 passed 7/7 jobs. The live API 33 E2E confirmed the same identity revision across Ollama, llama.cpp and explicit fallback, remote history, Room persistence and independent encrypted database reopen. A dedicated identity-profile UI consumer and physical-device acceptance are not claimed. PR #145 remains Draft and is not merged into main.

**P0-C — provider selection and local/cloud routing.** The authenticated Android/Core E2E on PR #145 HEAD `941ca2d42ada829a3fe54d2836dbbb61d5c2f87c` exercised native Ollama and the OpenAI-compatible llama.cpp server, including per-conversation switching and an explicitly configured fallback with durable disclosure/idempotent replay. LM Studio uses the shared generic OpenAI-compatible adapter and has local-runtime discovery/chat contract tests; `scripts/galaxy-live-e2e.ps1` provides a Windows live-validation path, but no live run on the user's Windows machine or live cloud-provider acceptance is claimed.

**P1 — image generation inside the same conversation.** PR #145 exact-head Android CI #1050 passed the authenticated Android → Core → ComfyUI v0.46.0 CPU job in the same conversation as text turns. The deterministic EmptyImage → SaveImage job at 64×64 verified durable job/history correlation, PNG dimensions and SHA-256, encrypted media, SQLCipher integrity/WAL and independent database reopen. Backend CI #168 also passed targeted regression tests for queued-only cancellation, ambiguous submission non-retry, idempotent duplicate handling and service-restart recovery. The live CPU job is not SDXL text-to-image inference or RTX 5060 Ti performance. Physical Android and user-Windows acceptance remain open; the Android settings UI already provides the `lila.sdxl.v1` workflow builder and the Windows live script can validate a named checkpoint.

**Agentic Runtime.** Architecture and staged implementation plan remain in Draft PR #143 and issue #144. No Agent Task Store, Tool Registry, Policy Gate, Approval Workflow or Agent Execution Engine is implemented. Phase 1 remains gated by remaining P0/P1 acceptance.

**Lila Desktop.** Product/technical documents exist in Draft PR #117. No executable Desktop application is claimed. A separate Windows proof of concept and repository boundary remain future work.

### Latest exact-head validation — 2026-11-29 06:01 MSK

- PR #145 remains OPEN / Draft at HEAD `941ca2d42ada829a3fe54d2836dbbb61d5c2f87c`, base PR #132 HEAD `74f0b4ba3e1aa2eef8027dc6803f44948100e0ac`; live compare: **20 ahead / 0 behind**.
- Lila Core Backend CI #168, run [46213665973](https://github.com/pitgpt/project-galaxy-android/actions/runs/46213665973): **PASS — 325 passed, 2 skipped, 1 existing Starlette/AnyIO deprecation warning**.
- Android CI #1050, run [46213665978](https://github.com/pitgpt/project-galaxy-android/actions/runs/46213665978): **7/7 jobs PASS** — backend-test, Android unit tests, 66 instrumentation tests, Windows PowerShell 5.1/7 self-tests, production ComfyUI CPU lifecycle, Live Android/Core E2E and debug APK build.
- Live API 33 E2E: authenticated Core identity snapshot; real Ollama native inference; llama.cpp OpenAI-compatible inference; same identity revision across provider switching and explicit fallback; durable fallback disclosure/idempotent replay; same-conversation ComfyUI CPU image job; per-message Room identity revision, SQLCipher/WAL integrity, independent encrypted database reopen and AES-GCM image readback.
- The ComfyUI live workflow is deterministic EmptyImage → SaveImage at 64×64. It proves API/job/history/persistence, not SDXL inference or GPU performance. The SDXL preset builder is present in Galaxy settings; no real checkpoint inference is claimed.
- Android CI total duration was **34m55s**; Live Android/Core E2E took **33m17s**, exceeding the 30-minute threshold. The long job completed successfully, final APK build passed, and no workflow/job remains pending or stuck.
- Debug APK artifact [#15292290228](https://github.com/pitgpt/project-galaxy-android/actions/runs/46213665978/artifacts/15292290228): 40,277,163 bytes; archive SHA-256 `08dc2f4c2850e45b52915a2a1e1f226b73189c107a8ef11186607e705887a149`; expires 2026-12-13 02:34:14 UTC.
- These results apply to the Draft integration stack only. No merge into main, physical-device verification, live LM Studio on user Windows, SDXL GPU inference or Desktop executable is claimed.

## Ближайшая рекомендуемая последовательность

1. На физическом Android выполнить приёмку SQLCipher plaintext→encrypted migration/recovery, Keystore fail-closed и key invalidation, backup/restore, полный authenticated chat, model switch и inline image history. Не запускать миграцию на единственной копии пользовательской базы; сначала использовать отдельный тестовый профиль/устройство.
2. На Windows выполнить `scripts/galaxy-live-e2e.ps1` против LM Studio (по умолчанию `http://host.docker.internal:1234/v1` из backend Docker), проверить discovery, реальный chat turn, сохранение истории и отсутствие ключа в выводе/логах.
3. На Windows с ComfyUI Portable выполнить `scripts/lila-comfyui-live-e2e.ps1` с `-RequiredWorkflowId lila.sdxl.v1 -RequiredCheckpointName <точное-имя-файла>` и реальным checkpoint на RTX 5060 Ti; зафиксировать checkpoint, разрешение, VRAM, время и SHA-256 результата. CPU EmptyImage smoke не считать SDXL.
4. Обновить статусы по exact SHA и целевым средам. Не начинать Agentic Runtime Phase 1, пока остаются P0/P1 acceptance gaps.
5. После закрытия P0/P1 вернуться к плану PR #143 / issue #144: Agent Protocol/Task Store, затем Policy Gate и digest-bound approvals. Desktop остаётся отдельным последующим Windows-проектом; не добавлять его в Android Gradle module.

## Как обновлять этот документ

Обновлять дату и базовый main SHA после каждого существенного изменения main. Состояние PR перепроверять по их текущим head SHA и связанным workflow runs. Не переписывать историю статусов: старые результаты оставлять в CHANGELOG или PR history, в актуальном разделе показывать только последний проверенный результат.


### Документальное расхождение в baseline README

В исходном README на baseline commit fa790c1 описывались backend и WebRTC как будущие интеграции, а rate limiter назывался process-local. Это было устаревшее/неполное описание относительно исходного кода: в main уже присутствуют FastAPI Realtime routes, RedisRateLimiter, RedisSessionRegistry и Android RealtimeWebRtcClient; backend/README описывает Redis-backed production configuration и in-memory development/test fallback. Этот Knowledge Base PR добавляет ссылку на wiki и уточняет эти формулировки в корневом README. До интеграции PR #146 исходный main README остаётся неизменённым.


### Live branch-topology audit — 2026-11-29 07:04 MSK

Проверены текущие PR metadata, HEAD/base refs, compare results и exact-head workflow runs. **main остаётся** `fa790c1cfb30111463d469b00d056f107b448db2`; PR #146 и #143 по-прежнему основаны на этом SHA. Ни один PR не слит, base не менялся, ветки не синхронизировались.

| PR / edge | Ahead / behind | Текущее наблюдение |
|---|---:|---|
| #145 over #132 | 20 / 0 | Active P0-B identity slice |
| #132 over #130 | 162 / 0 | Active ComfyUI integration |
| #130 over #129 | 78 / 0 | Provider UI / encrypted Android stack |
| #129 over #128 | 57 / 0 | Encrypted provider registry |
| #128 over #126 | 3 / 0 | Discovery/API adapter |
| #126 over #125 | 38 / 0 | OpenAI-compatible Core composition |
| #125 over #121 | 5 / 0 | Durable history/memory |
| #121 over #119 | 6 / 0 | Authenticated API |
| #119 over #118 | 7 / 0 | Turn service |
| #118 over #116 | 5 / 2 | **Diverged**: parent foundation advanced after #118 branched |
| #116 over main | 13 / 1 | **Diverged**: main has one additional architecture-doc commit |
| #117 over main | 6 / 1 | **Diverged**: same main-only architecture-doc commit |
| #124 over #123 | 5 / 8 | **Diverged**: old SQLCipher migration-test branch behind its current parent |
| #123 over #122 | 3 / 0 | DNS-rebinding hardening |
| #122 over #120 | 7 / 0 | Database-open recovery / backup-manifest regression |
| #120 over #94 | 9 / 0 | Encrypted-media promotion/zeroization regression |
| #95 over #94 | 3 / 0 | Backup exclusion manifest regression |
| #146 over main | 22 / 0 | Knowledge Base branch |
| #143 over main | 5 / 0 | Agentic Runtime architecture only |

#### Divergence disposition

- **#116 / #117:** the main-only commit adds `docs/architecture/LILA_CORE_ARCHITECTURE.md`. Neither PR's changed-file list overlaps that path. The branches remain open and are not automatically synchronized.
- **#118:** current parent #116 is two commits ahead of the base SHA recorded when #118 was created. #118 changes only `lila_core/context.py`, `lila_core/memory.py` and `test_lila_core_context.py`; #116's changed paths are separate. Do not merge the parent forward without revalidating the downstream #119→#145 stack, because those children are based on the existing #118 head.
- **#124:** current parent #123 advanced eight commits after #124 branched. #124 changes two Android instrumentation files; #123 changes `ComfyUiConnection.kt` and its unit test, with no path overlap. The process-death test file is byte-identical between #124 and #130, while the Keystore instrumentation file has a different blob in #130. Treat #124 as an older, partially superseded branch; do not merge or synchronize it automatically. It is not in the active #130→#132→#145 product chain.
- The previous issue note that reported #124 as 5 ahead / 0 behind is superseded by this live comparison: the current result is **5 ahead / 8 behind**.

#### Exact-head CI recheck

All reviewed workflow runs are terminal and successful on their respective exact HEADs:

- #145: Backend CI #168 / run [46213665973](https://github.com/pitgpt/project-galaxy-android/actions/runs/46213665973); Android CI #1050 / run [46213665978](https://github.com/pitgpt/project-galaxy-android/actions/runs/46213665978).
- #146: Android CI run [46218869640](https://github.com/pitgpt/project-galaxy-android/actions/runs/46218869640), 3/3 jobs.
- #132: Android CI run [46174284158](https://github.com/pitgpt/project-galaxy-android/actions/runs/46174284158).
- #143: Android CI run [46168858468](https://github.com/pitgpt/project-galaxy-android/actions/runs/46168858468).
- Earlier stack heads also have terminal exact-head success: #116 run 46053908200; #117 run 44547152684; #118 run 44848770732; #119 run 44848782916; #121 run 44848790977; #125 run 44848797012; #126 run 44848810839; #128 run 44848844035; #129 run 45087112853; #130 run 45128415009; #124 run 44759038442; #123 run 45717597960; #122 run 45708850378; #120 run 45699815038; #94 run 45649917064; #95 run 45659651724.

No reviewed workflow remains queued or in progress. A green run on a divergent branch does not resolve its base divergence. No implementation status was promoted to Integrated or Verified; the physical-device, user-Windows LM Studio and RTX 5060 Ti SDXL gates remain open.
