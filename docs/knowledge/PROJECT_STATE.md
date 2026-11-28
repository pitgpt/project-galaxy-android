# Project State

**Дата снимка:** 2026-11-28  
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
| [#145](https://github.com/pitgpt/project-galaxy-android/pull/145) | Core-owned versioned identity snapshot | e60529d565d83358fe5bfeaebffb84622834ae6c | Android CI #1034 and Lila Core Backend CI #157 failed |

### Current blockers and caveats

**P0-A — encrypted local persistence.** The current main Room database remains unencrypted. Encryption, migration/recovery, encrypted media and SQLCipher work is developed in the open PR #130 integration stack and descendants. Do not report P0-A complete until the relevant changes are integrated and verified on the final target stack.

**P0-B — real provider-neutral Lila Core identity and chat.** Several Core slices have passing exact-head CI in their own Draft PRs. However, the latest identity snapshot slice PR #145 currently has failing exact-head CI. Job logs show AssembledContext.identity missing in paths/tests that still build context without the new identity field, and PRIMARY_IDENTITY undefined in provider-registry test paths. This is an integration/test contract mismatch to resolve before the identity slice is considered tested.

**P0-C — provider selection and local/cloud routing.** Provider registry and Android provider settings are present in open PRs #129/#130 with successful CI for their recorded heads. Real provider/physical-device validation remains separate from CI evidence.

**P1 — image generation inside the same conversation.** PR #132 contains the ComfyUI integration, Core image-generation contracts, durable job/request correlation, Room/SQLCipher persistence and Android UI. Exact-head Android CI run #1028 completed successfully with 7/7 jobs passing, including production-authenticated ComfyUI CPU smoke and the Live Ollama + llama.cpp + ComfyUI Android companion E2E. Physical-device validation outside CI remains unclaimed.

**Agentic Runtime.** Architecture and staged implementation plan are recorded in Draft PR #143 and tracked by issue #144. No general Agent Task Store, Tool Registry, Policy Gate, Approval Workflow or Agent Execution Engine is claimed in main. Runtime implementation is explicitly subordinate to P0-A/P0-B/P0-C and P1.

**Lila Desktop.** Product/technical documents exist in Draft PR #117. No executable Desktop application is claimed. First milestone is a visual-only Windows shell and fixed approved Live2D appearance; framework selection still requires a Windows proof of concept.

## Ближайшая рекомендуемая последовательность

1. Довести PR #132 до terminal exact-head CI status и зафиксировать результат его Live E2E.
2. Исправить текущие #145 identity integration failures, затем повторно проверить обе backend/Android CI suites на exact HEAD.
3. Сверить базовые SHAs и зависимость веток #129 → #130 → #132 → #145; не допускать работы на устаревшем основании.
4. Продолжить P0-A/P0-B/P0-C и собрать отдельное доказательство реального Android/provider flow.
5. Только после готовности product prerequisites переходить к реализации Agentic Runtime по плану #143/#144.
6. Держать Desktop implementation после доказанной стабильности Core API и отдельной проверки Windows overlay.

## Как обновлять этот документ

Обновлять дату и базовый main SHA после каждого существенного изменения main. Состояние PR перепроверять по их текущим head SHA и связанным workflow runs. Не переписывать историю статусов: старые результаты оставлять в CHANGELOG или PR history, в актуальном разделе показывать только последний проверенный результат.


### Документальное расхождение в baseline README

В исходном README на baseline commit fa790c1 описывались backend и WebRTC как будущие интеграции, а rate limiter назывался process-local. Это было устаревшее/неполное описание относительно исходного кода: в main уже присутствуют FastAPI Realtime routes, RedisRateLimiter, RedisSessionRegistry и Android RealtimeWebRtcClient; backend/README описывает Redis-backed production configuration и in-memory development/test fallback. Этот Knowledge Base PR добавляет ссылку на wiki и уточняет эти формулировки в корневом README. До интеграции PR #146 исходный main README остаётся неизменённым.
