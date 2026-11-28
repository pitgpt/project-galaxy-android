# Architecture Map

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
