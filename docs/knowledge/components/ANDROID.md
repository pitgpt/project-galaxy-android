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

### PR #145 — Core identity contract (server-side)

PR #145 HEAD `f8538ff8ac6ade188be8b11b9e6971a0f6d4b313` has exact-head backend CI #159 PASS and Android CI #1040 7/7 PASS. The server now owns and returns the canonical identity snapshot, but the Android client does not yet consume it:
- `GalaxyApplication.kt` creates `HttpLilaTurnProvider`, `HttpLilaProviderCatalog` and `HttpLilaMemoryClient`; no remote identity repository is wired.
- `HttpLilaTurnProvider.LilaTurnResult` currently parses conversation/model/fallback fields but ignores `agent_id` and `identity_revision`.
- No `LilaIdentitySnapshot`, `LilaIdentityRepository` or `HttpLilaIdentityRepository` exists in the current integration branch.

Next client slice: add an authenticated remote identity repository using the existing `HttpLilaProviderCatalog.requestJson` transport, expose it from `GalaxyApplication`, and strictly parse identity metadata on normal turns and idempotent replay. Do not add a competing bundled persona authority.

The Live E2E job in Android CI #1040 exercised Ollama only; llama.cpp, ComfyUI and live Android/Core steps in that job were skipped. A separate ComfyUI CPU lifecycle job passed. Do not overstate this as live Android identity parity.

## Обязательные правила

1. UI не должен владеть канонической identity или самостоятельно выбирать произвольный provider.
2. Owner identity определяется сервером из authenticated session.
3. Realtime client secrets и provider credentials не сохраняются в открытом виде.
4. Локальная история и Core history должны иметь явные правила синхронизации, conflict handling и owner scope.
5. Все изменения Room schema сопровождаются migration tests и recovery tests.
6. В документах различать JVM unit tests, emulator instrumentation и физическое устройство.
