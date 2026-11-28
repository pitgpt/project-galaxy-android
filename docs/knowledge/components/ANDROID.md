# Component: Galaxy Android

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

### PR #145 — canonical identity projection

PR #145 HEAD c3114feadd7884911fca5cb8c794fb63e5255d04 adds:
- LilaIdentitySnapshot and the read-only LilaIdentityRepository contract;
- HttpLilaIdentityRepository using the existing authenticated HttpLilaProviderCatalog transport, with no second HTTP client, bundled persona fallback or local identity authority;
- composition-root exposure through GalaxyApplication;
- strict validation of the snapshot schema, exact field set, lila.primary ID, supported schema version, bounded values and canonical SHA-256 revision;
- agentId and identityRevision in LilaTurnResult, required on normal responses and completed idempotent replay.

Exact-head Android CI #1042 passed 7/7 jobs. The live API 33 emulator E2E fetched the canonical snapshot, sent a real authenticated turn through Ollama, switched the same conversation to llama.cpp, and asserted the same identity revision across both providers and the explicitly selected fallback. Fallback disclosure was reconstructed from remote history and survived idempotent replay.

The same test generated a deterministic 64×64 EmptyImage → SaveImage ComfyUI CPU result in that conversation and verified SQLCipher/WAL integrity, independent Room/SQLCipher reopen and encrypted media readback. This is emulator CI, not a physical Android device or SDXL/GPU test.

The identity revision is carried in the turn result but is not yet stored as per-message Room metadata; no dedicated identity-profile UI consumer is claimed. PR #145 remains Draft and is not in main.


## Обязательные правила

1. UI не должен владеть канонической identity или самостоятельно выбирать произвольный provider.
2. Owner identity определяется сервером из authenticated session.
3. Realtime client secrets и provider credentials не сохраняются в открытом виде.
4. Локальная история и Core history должны иметь явные правила синхронизации, conflict handling и owner scope.
5. Все изменения Room schema сопровождаются migration tests и recovery tests.
6. В документах различать JVM unit tests, emulator instrumentation и физическое устройство.
