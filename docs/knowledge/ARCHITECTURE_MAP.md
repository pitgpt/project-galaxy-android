# Architecture Map

## Memory backfill control flow and quota isolation — 2026-12-01

The backfill control surface is part of the existing Lila Core backend; it does not create an independent memory service:

1. Android or another authorized client calls the authenticated Core API with its existing Bearer JWT.
2. Core derives the principal from JWT validation. The client cannot choose an owner ID or embedding profile.
3. GET and POST first use a separate owner-keyed API/control budget (30 requests/minute, 1,440/day). Production Redis keys use the namespace `galaxy:lila:memory-backfill-api`; this limiter is independent of normal chat-turn and memory CRUD/search quotas.
4. GET reads the existing SQLite checkpoint and counts remaining unindexed records for that owner and exact HMAC-scoped embedding profile. It performs no provider egress.
5. POST validates a batch size of 1–16. If the profile is neither busy nor complete, it also checks the provider-egress budget (1 batch/minute, 32/day; Redis namespace `galaxy:lila:memory-backfill`) and invokes exactly one existing `SemanticMemorySearch.backfill_once` operation. Busy/complete POST responses consume only the API/control budget, not the embedding-batch budget.
6. The existing store claims a five-minute lease, decrypts owner-scoped records, calls the configured provider-neutral embedding adapter, persists AES-GCM vectors, and advances the HMAC checkpoint with lease compare-and-set.
7. A later explicit POST resumes from the durable cursor. Active leases return busy; completed profiles return complete without another provider request or batch-budget charge.

API/control rate-limit errors are redacted and fail closed on Redis errors. The exact vector dimension is an operator setting, `LILA_MEMORY_EMBEDDING_DIMENSIONS`; no model-specific dimension is guessed. Status responses contain only state/count/timestamp fields. No background worker, automatic scheduler, Android-side provider credential or second database is introduced.

8. The existing Android `LilaMemorySettingsScreen` reads this status through `HttpLilaMemoryClient` and the existing authenticated provider-catalog transport. It displays the Core-owned checkpoint and exposes one explicit batch action (1–16 records) per user tap.
9. Android validates the status/batch response shape and count consistency, but never chooses the owner/profile or stores cursor/lease/provider secrets. The screen refreshes status on entry and after a memory mutation; Core remains the durable checkpoint authority.
10. No Android worker, periodic job or automatic provider call is created. Closing/reopening the screen only reads status; embedding work occurs only after an explicit POST.

## 1. Системная модель

Project Galaxy — экосистема и продуктовая платформа. Lila Core — единое интеллектуальное ядро. Galaxy Android и будущий Lila Desktop — клиентские приложения. Локальные/облачные LLM и мультимодальные сервисы — заменяемые исполнители и инструменты, а не отдельные владельцы личности.

Концептуальная архитектура описана в [LILA_CORE_ARCHITECTURE.md](../architecture/LILA_CORE_ARCHITECTURE.md). Этот документ дополняет её снимком фактической реализации и открытых интеграционных PR.

## 2. Слои и владение

### Project Galaxy — платформа

Объединяет:
- Android-приложение;
- Lila Core backend;
- будущий Windows Desktop;
- локальные и облачные модели;
- аудио/видео/изображения и внешние сервисы;
- инфраструктуру хранения, безопасности и доставки.

Galaxy не является отдельной личностью поверх Лилы.

### Lila Core — единый источник идентичности и координации

Целевая ответственность Core:
- каноническая идентичность Лилы и её revision;
- сбор контекста диалога;
- owner-scoped history и memory;
- Model Router и provider selection;
- управление задачами и инструментами (после отдельной реализации Agentic Runtime);
- аудит, проверка результата и policy boundaries.

В открытых Draft PR Core развивается внутри существующего backend/galaxy_backend/lila_core. В main на базовом commit этот пакет ещё не был представлен.

### Galaxy Android — мобильный клиент

Отвечает за:
- UI и действия пользователя;
- мобильную аутентификацию;
- локальную историю/кеш и UX восстановления;
- запросы к Core API;
- WebRTC transport;
- presentation avatar и UI генерации изображений.

Android не должен владеть канонической личностью или provider API secrets.

### Lila Desktop — будущий Windows-клиент

Предполагаемая роль:
- chat client и desktop shell;
- Avatar Engine;
- отдельный локальный executor только после реализации Core authorization model и paired workspace boundary.

Desktop не должен становиться вторым Core или отдельным источником памяти. Документы и scope решения находятся в [Draft PR #117](https://github.com/pitgpt/project-galaxy-android/pull/117); исполняемого приложения ещё нет.

### Исполнители и сервисы

- Cloud models: выполняют выбранные Core запросы.
- Local models: локальные OpenAI-compatible/Ollama/llama.cpp endpoints.
- ComfyUI: отдельный image-generation provider/runtime.
- OpenAI Realtime: provider voice session, доступ к которому идёт через ephemeral credential от Galaxy backend.

## 3. Поток текстового диалога — целевое состояние

1. Android или Desktop отправляет запрос в authenticated Core API.
2. Core определяет principal из проверенного сервером JWT, а не из клиентского поля.
3. ContextAssembler загружает каноническую identity, историю этой беседы и релевантную память данного владельца.
4. Model Router разрешает выбранную конфигурацию провайдера и модель.
5. Provider adapter выполняет запрос и возвращает нормализованный ответ.
6. Core проверяет формат и метаданные ответа.
7. История пользователя и ассистента записывается атомарно/идемпотентно в owner-scoped storage.
8. Ответ и метаданные возвращаются клиенту.

Состояние: этот поток реализуется в открытой цепочке #116–#145. Он не должен описываться как интегрированный в main до слияния и проверки.

## 4. Поток голоса — существующая граница main

1. Android получает валидную Galaxy user session.
2. Android обращается к POST /v1/realtime/sessions.
3. Backend проверяет JWT, allow-listed character/voice и quotas.
4. Backend резервирует session lease и создаёт краткоживущий Realtime client secret серверным API key.
5. Android получает только short-lived credential и session metadata.
6. WebRTC client устанавливает аудиосессию и renews lease heartbeat-ами.
7. При закрытии клиент освобождает lease; при аварии lease истекает.

Подробности: [realtime-session-security.md](../architecture/realtime-session-security.md) и [realtime-session-lifecycle.md](../architecture/realtime-session-lifecycle.md).

## 5. Поток генерации изображений — целевая интеграция

1. Пользователь отправляет image request в контексте беседы.
2. Android передаёт запрос Core image-generation API.
3. Core проверяет владельца, выбранный image provider и ограничения задания.
4. ComfyUI adapter отправляет workflow на runtime.
5. Durable request/job store связывает запрос Galaxy с prompt/job ID ComfyUI.
6. Результат изображения сохраняется через encrypted media store; метаданные попадают в историю той же беседы.
7. UI получает состояние queued/running/completed/failed/cancelled и показывает результат в диалоге.

Этот поток находится в Draft PR #132. Не приравнивать специализированный image job к универсальной задаче Agentic Runtime.

## 6. Поток Agentic Runtime — проектное решение, не текущая реализация

Планируемый поток:
- Goal Interpreter → Planner → typed Plan/Steps → server-side Policy Gate → plan-bound approval → bounded Execution Engine → Verification Engine → durable Task Store/Audit → допустимая memory/reflection proposal.

Модель и tool output являются недоверенными данными. Модель не может сама дать себе разрешение; каждый вызов инструмента должен пройти независимую серверную проверку. Согласованный дизайн — расширять текущий Core, а не добавлять второй orchestrator/core.

Подробный design и implementation plan находятся в [Draft PR #143](https://github.com/pitgpt/project-galaxy-android/pull/143), issue #144. Реализация зависит от P0/P1 prerequisites.

## 7. Схема владения данными

| Данные | Канонический владелец | Ограничение |
|---|---|---|
| Global Lila identity | Lila Core | Одна identity для всех моделей/клиентов |
| User preferences, goals, memories | Core storage с owner scope | Не включать в глобальный identity snapshot |
| Conversation history | Core owner-scoped store; local cache в клиенте | Изоляция principal + conversation |
| Provider credentials | Серверная защищённая конфигурация / encrypted provider store | Не логировать и не передавать в prompt |
| Realtime client secret | Android memory for one session | Short-lived, не сохранять в Room/Preferences |
| Image bytes | Encrypted media store (в интеграционном PR) | Не коммитить пользовательские изображения в Git |
| Avatar assets | Client-side versioned asset bundle | Core отправляет только allow-listed events/opaque refs |
| Agent task/approval | Core task store (будущая реализация) | Owner-scoped, audit, expiry, policy gate |

## 8. Инварианты взаимодействия

1. Клиенты не подменяют identity, principal, system instructions или permissions.
2. Owner ID поступает только из аутентифицированного server context.
3. Model adapters используют общий provider-neutral Core contract.
4. Ошибка загрузки канонической identity не должна незаметно заменяться случайной persona.
5. Provider fallback допускается только по явной политике и однозначно безопасной причине.
6. Неоднозначные side effects не повторяются автоматически.
7. Результат считается завершённым после проверяемого подтверждения, а не по заявлению модели.
8. Любой agent tool execution проходит Policy Gate независимо от модельного плана.
