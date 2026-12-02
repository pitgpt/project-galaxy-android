## Latest exact-head update — 2026-12-02

PR #145 current HEAD `069da4e14dd9adac9a4900c92e6697eaa50527e3` retains Android as the authenticated Lila Core client. This increment corrects the live memory-screen Compose lifecycle test only.

- The previous exact-head Android CI [#46792389928](https://github.com/pitgpt/project-galaxy-android/actions/runs/46792389928) failed in Live Android/Core E2E with `IllegalStateException: Cannot call setContent twice per test!`. The instrumentation job and all other pre-build jobs passed; the build job was skipped after the live job failure.
- The defect was the cleanup call `composeRule.setContent { }` in `verifyAuthenticatedMemoryBackfill` after the same test had already installed its content root.
- Commit [`069da4e`](https://github.com/pitgpt/project-galaxy-android/commit/069da4e14dd9adac9a4900c92e6697eaa50527e3) keeps one content root and hides the screen through its existing `screenVisible` state in `finally`, then waits for idle. It does not replace the root.
- The UI instrumentation regression test now verifies this same safe unmount path after screen recreation. The live scenario still checks explicit one-batch behavior and restoration without a second POST.
- New exact-head Android CI [#46808059861](https://github.com/pitgpt/project-galaxy-android/actions/runs/46808059861) and Backend CI [#46808059947](https://github.com/pitgpt/project-galaxy-android/actions/runs/46808059947) are IN PROGRESS; no new-head instrumentation or Live E2E PASS is claimed.
- PR #145 remains OPEN / Draft. CI/emulator evidence is not physical Android verification; the user's Windows machine is not verified.

## Назначение

Galaxy Android — мобильный клиент Project Galaxy. Он предоставляет основной пользовательский интерфейс, аутентификацию, локальную историю/кеш, доступ к голосовому транспорту и UI мультимодальных функций. Каноническая идентичность и маршрутизация моделей принадлежат Lila Core, а не Android UI.

## Фактическая структура в main

Путь пакета: app/src/main/java/com/pitgpt/galaxy/.

- GalaxyApplication.kt — создание application-level зависимостей.
- MainActivity.kt — Android entry point и настройка окна.
- core/model — CharacterProfile, ConversationMessage, MemoryItem, RealtimeSessionCredential и связанные доменные структуры.
- core/repository — абстракции CharacterRepository, ConversationRepository, MemoryRepository, RealtimeSessionProvider.
- core/usecase — InitializeGalaxy, SendMessage, CreateRealtimeSession и RealtimeSessionLease.
- data/auth — SupabaseAuthService, SupabaseClientFactory, AndroidKeystoreSessionManager.
- data/local — GalaxyDatabase, GalaxyDatabaseFactory, Room entities и DAO.
- data/repository — Room-backed реализации репозиториев.
- data/remote — GalaxyAccessTokenProvider и HttpRealtimeSessionProvider.
- data/voice — RealtimeWebRtcClient.
- ui — GalaxyHome, GalaxyAuthGate, AvatarPortrait и UI-компоненты.

Main остаётся одним Gradle application module. Разделение пакетов существует, но не следует объявлять отдельные Gradle-модули уже созданными.

## Локальные данные в main

Room database:
- schema version 2;
- таблицы CharacterEntity, ConversationMessageEntity, MemoryEntity;
- migration 1→2 добавляет avatarImageUri к character_profiles;
- exportSchema=false;
- README main указывает, что database ещё не encrypted.

MemoryItem имеет scope USER, CHARACTER или SHARED, но сама модель не доказывает наличие законченной системы автоматического извлечения памяти, user review, export или deletion.

В открытом PR #130 и последующих integration branches добавляется SQLCipher, Android Keystore database key, миграция plaintext→encrypted и encrypted media. Эти изменения не являются частью базового main до интеграции.

## Аутентификация

Supabase client используется для login/session management. AndroidKeystoreSessionManager сохраняет Supabase UserSession как AES-GCM ciphertext в SharedPreferences с неэкспортируемым Android Keystore key. Ciphertext preferences исключены из backup/device transfer согласно backup rules. Если Keystore key потерян или недоступен, ciphertext не восстанавливается как действующая сессия.

Не путать шифрование auth session с шифрованием всей Room database.

## Голосовой транспорт

RealtimeWebRtcClient:
- использует native WebRTC stack;
- получает уже авторизованный краткоживущий credential;
- требует RECORD_AUDIO permission;
- управляет PeerConnection, audio tracks и data channel;
- не должен сохранять raw audio или долгоживущий provider key.

Credential minting и session lease принадлежат backend, не Android. Подробный поток описан в architecture docs.

Наличие WebRTC класса в main не подтверждает физическую проверку на устройстве, стабильность reconnect или полную live voice UX acceptance. Такие результаты отмечать отдельно.

## Открытые интеграционные PR

### PR #127 — Core chat client

Содержит authenticated Android chat adapter, remote turn provider, local Room history reconciliation и chat UI wiring. Exact-head Android CI run #894 passed на SHA 3507a8b35d8006febffd0e72bd81812633dd1ac0. PR остаётся Draft.

### PR #130 — Provider settings and encrypted storage

Добавляет backend config storage, Android provider catalog UI, per-conversation model selection и SQLCipher/encrypted-media foundation. Exact-head Android CI run #715 passed на SHA 31efdeddf71a8582ac9b50c9b5ceb41168f099d9. Это CI ветки PR, не main и не физическое устройство.

### PR #132 — ComfyUI integration

Добавляет image-generation UI в текущую беседу, Core image client, Room/SQLCipher request/job storage, encrypted media integration и instrumentation coverage. Exact-head Android CI run #1028 завершился 7/7 PASS, включая instrumentation, production-authenticated ComfyUI CPU lifecycle и build. Это не физическое устройство и не SDXL inference.

### PR #145 — canonical identity projection and read-only identity screen

The canonical identity projection originated in earlier PR #145 commit `47ecaf36fe0fd0698be40f71458fbf4bbcfc4265` and is retained at current HEAD `aad7485a9349ff6fc310662e202f0799d4a7bf22`. It adds:
- LilaIdentitySnapshot and the read-only LilaIdentityRepository contract;
- HttpLilaIdentityRepository using the existing authenticated HttpLilaProviderCatalog transport, with no second HTTP client, bundled persona fallback or local identity authority;
- strict validation of snapshot schema, exact field set, lila.primary ID, supported schema version, bounded values and canonical SHA-256 revision;
- agentId and identityRevision in LilaTurnResult, required on normal responses and completed idempotent replay;
- encrypted Room persistence of each assistant message's identity revision (Room schema 6→7), preserving legacy rows as NULL;
- remote-history reconciliation that retains a locally stored revision when a legacy remote row has no revision;
- a read-only `LilaIdentityScreen` reachable from GalaxyHome, displaying Core-owned identity, principles, safety boundaries and revision; errors are visible/retryable and never fall back to local CharacterProfile;
- wording that separates local character/avatar presentation metadata from canonical identity and model instructions.

Two Compose instrumentation tests cover successful snapshot rendering and fail-closed error handling, diagnostic redaction and retry. Backend CI #170 passed (325 passed, 2 skipped, 1 warning); exact-head Android CI #1060 passed 7/7 jobs, including the instrumentation job and live API 33 Android/Core E2E. The live E2E fetched the canonical snapshot, sent real authenticated turns through Ollama and llama.cpp, exercised explicit fallback, and asserted the same revision across remote history, Room persistence and independent SQLCipher reopen. The same conversation completed a ComfyUI CPU image job and verified encrypted image readback.

The cited identity-screen instrumentation and API 33 E2E are historical Draft-stack emulator evidence for the earlier identity slice. The new current HEAD `aad7485a` has its own queued exact-head CI. No physical-device verification, live LM Studio on the user's Windows machine, SDXL GPU inference or Desktop executable is claimed. PR #145 remains Draft and is not in main.


## Обязательные правила

1. UI не должен владеть канонической identity или самостоятельно выбирать произвольный provider.
2. Owner identity определяется сервером из authenticated session.
3. Realtime client secrets и provider credentials не сохраняются в открытом виде.
4. Локальная история и Core history должны иметь явные правила синхронизации, conflict handling и owner scope.
5. Все изменения Room schema сопровождаются migration tests и recovery tests.
6. В документах различать JVM unit tests, emulator instrumentation и физическое устройство.


## Latest exact-head verification — 2026-11-30 04:03 MSK

- Current identity/client integration HEAD: PR #145 `ea0859f61892ebee09c9e92176888434d49616bb`; compare with #132 `f0fb9f74a7cc64759e54190c272946d3ad795e21`: 24 ahead / 0 behind.
- Android CI [#46326872679](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872679) passed 7/7 jobs, including instrumentation, live Android/Core E2E, ComfyUI CPU lifecycle and APK build. Backend CI [#46326872686](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872686) passed on the same HEAD.
- Debug APK artifact [#15337176281](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872679/artifacts/15337176281): 40,294,188 bytes; GitHub archive digest `sha256:94c60eb0b2d6fdfd700e8603e5183b2c335b9086a2c96487cfde7b98d7940492`; expires 2026-12-14 00:28:30 UTC.
- This remains Draft-stack emulator CI, not a physical Android verification. SQLCipher migration/recovery, hardware Keystore, backup/restore, live LM Studio on user Windows, cloud provider, SDXL GPU and Desktop executable acceptance remain open.
## Назначение

Galaxy Android — мобильный клиент Project Galaxy. Он предоставляет основной пользовательский интерфейс, аутентификацию, локальную историю/кеш, доступ к голосовому транспорту и UI мультимодальных функций. Каноническая идентичность и маршрутизация моделей принадлежат Lila Core, а не Android UI.

## Фактическая структура в main

Путь пакета: app/src/main/java/com/pitgpt/galaxy/.

- GalaxyApplication.kt — создание application-level зависимостей.
- MainActivity.kt — Android entry point и настройка окна.
- core/model — CharacterProfile, ConversationMessage, MemoryItem, RealtimeSessionCredential и связанные доменные структуры.
- core/repository — абстракции CharacterRepository, ConversationRepository, MemoryRepository, RealtimeSessionProvider.
- core/usecase — InitializeGalaxy, SendMessage, CreateRealtimeSession и RealtimeSessionLease.
- data/auth — SupabaseAuthService, SupabaseClientFactory, AndroidKeystoreSessionManager.
- data/local — GalaxyDatabase, GalaxyDatabaseFactory, Room entities и DAO.
- data/repository — Room-backed реализации репозиториев.
- data/remote — GalaxyAccessTokenProvider и HttpRealtimeSessionProvider.
- data/voice — RealtimeWebRtcClient.
- ui — GalaxyHome, GalaxyAuthGate, AvatarPortrait и UI-компоненты.

Main остаётся одним Gradle application module. Разделение пакетов существует, но не следует объявлять отдельные Gradle-модули уже созданными.

## Локальные данные в main

Room database:
- schema version 2;
- таблицы CharacterEntity, ConversationMessageEntity, MemoryEntity;
- migration 1→2 добавляет avatarImageUri к character_profiles;
- exportSchema=false;
- README main указывает, что database ещё не encrypted.

MemoryItem имеет scope USER, CHARACTER или SHARED, но сама модель не доказывает наличие законченной системы автоматического извлечения памяти, user review, export или deletion.

В открытом PR #130 и последующих integration branches добавляется SQLCipher, Android Keystore database key, миграция plaintext→encrypted и encrypted media. Эти изменения не являются частью базового main до интеграции.

## Аутентификация

Supabase client используется для login/session management. AndroidKeystoreSessionManager сохраняет Supabase UserSession как AES-GCM ciphertext в SharedPreferences с неэкспортируемым Android Keystore key. Ciphertext preferences исключены из backup/device transfer согласно backup rules. Если Keystore key потерян или недоступен, ciphertext не восстанавливается как действующая сессия.

Не путать шифрование auth session с шифрованием всей Room database.

## Голосовой транспорт

RealtimeWebRtcClient:
- использует native WebRTC stack;
- получает уже авторизованный краткоживущий credential;
- требует RECORD_AUDIO permission;
- управляет PeerConnection, audio tracks и data channel;
- не должен сохранять raw audio или долгоживущий provider key.

Credential minting и session lease принадлежат backend, не Android. Подробный поток описан в architecture docs.

Наличие WebRTC класса в main не подтверждает физическую проверку на устройстве, стабильность reconnect или полную live voice UX acceptance. Такие результаты отмечать отдельно.

## Открытые интеграционные PR

### PR #127 — Core chat client

Содержит authenticated Android chat adapter, remote turn provider, local Room history reconciliation и chat UI wiring. Exact-head Android CI run #894 passed на SHA 3507a8b35d8006febffd0e72bd81812633dd1ac0. PR остаётся Draft.

### PR #130 — Provider settings and encrypted storage

Добавляет backend config storage, Android provider catalog UI, per-conversation model selection и SQLCipher/encrypted-media foundation. Exact-head Android CI run #715 passed на SHA 31efdeddf71a8582ac9b50c9b5ceb41168f099d9. Это CI ветки PR, не main и не физическое устройство.

### PR #132 — ComfyUI integration

Добавляет image-generation UI в текущую беседу, Core image client, Room/SQLCipher request/job storage, encrypted media integration и instrumentation coverage. Exact-head Android CI run #1028 завершился 7/7 PASS, включая instrumentation, production-authenticated ComfyUI CPU lifecycle и build. Это не физическое устройство и не SDXL inference.

### PR #145 — canonical identity projection and read-only identity screen

The canonical identity projection originated in earlier PR #145 commit `47ecaf36fe0fd0698be40f71458fbf4bbcfc4265` and is retained at current HEAD `aad7485a9349ff6fc310662e202f0799d4a7bf22`. It adds:
- LilaIdentitySnapshot and the read-only LilaIdentityRepository contract;
- HttpLilaIdentityRepository using the existing authenticated HttpLilaProviderCatalog transport, with no second HTTP client, bundled persona fallback or local identity authority;
- strict validation of snapshot schema, exact field set, lila.primary ID, supported schema version, bounded values and canonical SHA-256 revision;
- agentId and identityRevision in LilaTurnResult, required on normal responses and completed idempotent replay;
- encrypted Room persistence of each assistant message's identity revision (Room schema 6→7), preserving legacy rows as NULL;
- remote-history reconciliation that retains a locally stored revision when a legacy remote row has no revision;
- a read-only `LilaIdentityScreen` reachable from GalaxyHome, displaying Core-owned identity, principles, safety boundaries and revision; errors are visible/retryable and never fall back to local CharacterProfile;
- wording that separates local character/avatar presentation metadata from canonical identity and model instructions.

Two Compose instrumentation tests cover successful snapshot rendering and fail-closed error handling, diagnostic redaction and retry. Backend CI #170 passed (325 passed, 2 skipped, 1 warning); exact-head Android CI #1060 passed 7/7 jobs, including the instrumentation job and live API 33 Android/Core E2E. The live E2E fetched the canonical snapshot, sent real authenticated turns through Ollama and llama.cpp, exercised explicit fallback, and asserted the same revision across remote history, Room persistence and independent SQLCipher reopen. The same conversation completed a ComfyUI CPU image job and verified encrypted image readback.

The cited identity-screen instrumentation and API 33 E2E are historical Draft-stack emulator evidence for the earlier identity slice. The new current HEAD `aad7485a` has its own queued exact-head CI. No physical-device verification, live LM Studio on the user's Windows machine, SDXL GPU inference or Desktop executable is claimed. PR #145 remains Draft and is not in main.


## Обязательные правила

1. UI не должен владеть канонической identity или самостоятельно выбирать произвольный provider.
2. Owner identity определяется сервером из authenticated session.
3. Realtime client secrets и provider credentials не сохраняются в открытом виде.
4. Локальная история и Core history должны иметь явные правила синхронизации, conflict handling и owner scope.
5. Все изменения Room schema сопровождаются migration tests и recovery tests.
6. В документах различать JVM unit tests, emulator instrumentation и физическое устройство.


## Latest exact-head verification — 2026-11-30 04:03 MSK

- Current identity/client integration HEAD: PR #145 `ea0859f61892ebee09c9e92176888434d49616bb`; compare with #132 `f0fb9f74a7cc64759e54190c272946d3ad795e21`: 24 ahead / 0 behind.
- Android CI [#46326872679](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872679) passed 7/7 jobs, including instrumentation, live Android/Core E2E, ComfyUI CPU lifecycle and APK build. Backend CI [#46326872686](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872686) passed on the same HEAD.
- Debug APK artifact [#15337176281](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872679/artifacts/15337176281): 40,294,188 bytes; GitHub archive digest `sha256:94c60eb0b2d6fdfd700e8603e5183b2c335b9086a2c96487cfde7b98d7940492`; expires 2026-12-14 00:28:30 UTC.
- This remains Draft-stack emulator CI, not a physical Android verification. SQLCipher migration/recovery, hardware Keystore, backup/restore, live LM Studio on user Windows, cloud provider, SDXL GPU and Desktop executable acceptance remain open.


## Installed-APK backup policy verification — 2026-12-02

Draft PR #145 adds `MediaBackupExclusionsInstrumentedTest` to validate the installed app's public `FLAG_ALLOW_BACKUP` and the packaged legacy/cloud/device-transfer exclusion XML resources. The test deliberately does not access `ApplicationInfo.fullBackupContent` or `dataExtractionRules`: those resource-ID fields are hidden from the public Android SDK and caused the first instrumentation compile failure.

The merged-manifest attributes are verified by `scripts/verify-android-backup-manifest.py`, run after the emulator instrumentation task. Its regression tests cover valid wiring, missing legacy rules, missing Android 12+ rules and backup disabled without the expected policy.

Exact-head evidence:
- #145 HEAD `dc4594229e0edc261c8d3fb2f72359183a71c512`.
- Backend CI #46824898258 PASS (387 passed, 2 skipped, 1 existing warning).
- Android CI #46824898213 IN PROGRESS at the snapshot: verifier self-tests, backend, Windows and ComfyUI CPU jobs PASS; Android unit tests, instrumentation and live E2E pending.

This is packaged-configuration evidence only. No real Android Backup Transport restore, physical-device migration, hardware Keystore invalidation or user-device verification is claimed.
