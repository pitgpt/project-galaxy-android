# Lila Core и Project Galaxy — архитектурная схема

> Ключевой принцип: **единая Лила, единая идентичность и общий контекст — несколько специализированных контуров и сменяемых моделей исполнения.** Локальная и облачная реализации являются разными способами предоставить возможности одной системы, а не отдельными персонами.

## 1. Уровни системы

### Project Galaxy — экосистема и платформа

Project Galaxy — верхний уровень проекта. Он объединяет приложения, инфраструктуру, интеграции, инструменты разработки и способы запуска Лилы.

В состав экосистемы входят:
- **Lila Core** — общее интеллектуальное и координационное ядро.
- **Lila Desktop** — настольная оболочка и рабочее пространство пользователя, подключающееся к Core.
- **Galaxy Android** — мобильное приложение и мобильный интерфейс доступа к возможностям Лилы.
- **Локальная и облачная инфраструктура** — вычислительные среды, модели, хранилища и внешние сервисы.

Galaxy — это платформа, в которой живёт и развивается Лила; Galaxy сам по себе не является ещё одной отдельной личностью.

### Lila Core — единое ядро Лилы

Lila Core отвечает за целостность системы: идентичность, контекст, память, выбор способа решения задач, координацию специализированных контуров и взаимодействие с инструментами.

Core не обязан быть одной конкретной языковой моделью или одним процессом. Он может использовать разные локальные и облачные модели, сохраняя общую идентичность и состояние.

## 2. Единая идентичность, контекст и память

Центральный слой **LILA** хранит и предоставляет всем контурам согласованную основу:
- идентичность и характер Лилы;
- пользовательские предпочтения и правила взаимодействия;
- историю диалога и рабочий контекст;
- долговременную память и знания;
- цели, активные проекты и состояние задач.

Все контуры обращаются к этому общему слою. Контекст не должен распадаться на независимые наборы воспоминаний для каждой модели или каждого клиентского приложения.

### Извлечение связанных воспоминаний

После первичного owner-scoped поиска Core выполняет ограниченное одношаговое раскрытие типизированных связей найденных записей. Каждая цель загружается повторно через API того же аутентифицированного владельца; идентификаторы памяти не передаются модели. В контекст добавляются только явно помеченные отношения и содержимое связанной записи. Связь `supersedes` не возвращает устаревшую запись в активный контекст, а записи со статусом `superseded` исключаются. Связи `contradicts` сохраняются как явное противоречие, а не сливаются в один факт.

Раскрытие ограничено фиксированным числом рёбер и одной глубиной, чтобы циклы и большие графы не раздували контекст. Все фрагменты и связи остаются недоверенными данными, отделёнными от системной идентичности и инструкций.

### Persistent semantic vectors

- Backend schema 9 adds `lila_memory_vectors` to the existing `SqliteLilaStore`; vectors are encrypted with the same AES-GCM key hierarchy as memory content. Owner, memory and profile identifiers are HMAC-derived. Provider/model identifiers, source text and vector values are not stored in plaintext.
- The profile namespace binds provider type, a one-way endpoint fingerprint, configured model ID and vector dimensions. A model or dimension change causes a cache miss and bounded re-embedding; at most four profiles are retained per memory.
- `SemanticMemorySearch` embeds the query on each request, loads matching encrypted vectors for the current bounded recent window (maximum 31 records), and lazily backfills only missing candidates. Existing candidate vectors are reused across requests and process restarts.
- Memory updates invalidate cached vectors. A backfill completed after a concurrent correction is rejected by comparing an owner-bound HMAC of the current source content. Superseding a memory removes its cached vector; deleting a memory cascades to its vector rows.
- Schema 8→9 is additive and preserves existing memories/history. This slice does not perform an unbounded historical backfill: semantic candidate discovery still begins with the 31 most recently updated owner-scoped memories. Broader indexed-history retrieval and consolidation remain future work.

### Безопасная консолидация долговременной памяти

Консолидация работает как review-only планировщик, а не как автоматическое переписывание памяти:

- Источник кандидатов — только уже проиндексированные записи текущего authenticated owner и точного embedding profile; один проход ограничен 128 записями.
- Точные дубликаты определяются после NFKC, casefold и нормализации пробелов. Семантическое перекрытие предлагается только при cosine similarity не ниже 0.985 по умолчанию.
- Сравниваются записи одного типа с пересекающимися интервалами валидности; superseded/future-valid записи и уже связанные пары исключаются.
- План содержит только идентификаторы, тип, score, причину и флаг усечения — без plaintext памяти, векторов и provider metadata.
- Planner не вызывает embedding provider, не создаёт связи, не исправляет, не объединяет и не удаляет записи. Каждое предложение требует явной проверки; дальнейшее изменение допускается только отдельным owner-authenticated действием через существующий MemoryWriter.correct_memory.

## 3. Функциональные контуры Lila Core

### Поиск и ранжирование памяти

- Полный типизированный объект памяти (тип, статус, confidence, importance, provenance, временная валидность и связи) хранится внутри аутентифицированного шифротекста.
- Для первичного лексического поиска используется owner-bound HMAC token index: индекс не хранит исходные слова и не позволяет одному владельцу искать по индексам другого.
- После дешифрования и повторной проверки лексического совпадения Core выполняет детерминированное metadata reranking. Лексическая релевантность остаётся главным сигналом; статус, confidence и importance влияют только на ограниченную долю итогового score.
- Записи с будущим `valid_from` не попадают в текущий контекст. Истёкшие записи остаются доступными для исторических запросов, но ранжируются ниже актуальных.
- В текущей реализации **не используется FTS5**: обычный plaintext FTS-индекс вынес бы поисковые слова за пределы шифротекста. Переход на FTS5 допустим только после отдельного privacy/performance review; предпочтительный вариант должен индексировать непрозрачные HMAC-токены, а не plaintext.
- Аутентифицированный `GET /v1/lila/memories/{memory_id}` возвращает владельцу полный типизированный объект, provenance, confidence, validity, связи и серверные timestamps создания/обновления. Для отсутствующей и чужой записи используется одинаковый 404; поисковый endpoint сохраняет прежнюю компактную проекцию.

## 3. Функциональные контуры Lila Core

Контуры — специализированные функциональные подсистемы. Они могут работать совместно и передавать задачи друг другу.

### Диалоговый контур
Быстрые ответы, естественное общение, ведение диалога и поддержание conversational context.

### Reasoning — контур рассуждений
Глубокий анализ, планирование, сравнение вариантов, решение сложных задач и проверка выводов. Для таких задач Router может выбирать более сильную или специализированную модель.

### Мультимодальный контур
Работа с изображениями, видео и аудио: восприятие входных материалов, извлечение содержания и передача результатов в общий контекст. Генерация мультимодального контента подключается как соответствующая способность/инструмент.

### Агентный контур
Работа с инструментами и внешними системами, выполнение многошаговых задач, управление действиями, автоматизация и контроль результата. Действия выполняются с учётом разрешений и подтверждений пользователя там, где они необходимы.

## 4. Model Router

**Model Router** — слой выбора исполнителя для конкретной задачи.

Он получает задачу и доступный контекст, после чего выбирает подходящую модель или комбинацию моделей с учётом:
- типа задачи и требуемого качества рассуждений;
- мультимодальных возможностей;
- доступности локального или облачного исполнения;
- задержки, стоимости и вычислительных ограничений;
- приватности и требований к автономности.

Router может направить простую реплику в быструю локальную модель, сложный анализ — в более мощную модель, а мультимодальную задачу — в модель с нужной поддержкой входных данных. Результат возвращается в общий контекст Лилы.

Router выбирает **модель-исполнитель**, но не подменяет идентичность Лилы.

## 5. Исполнительные среды: локальные и облачные модели

### Локальные модели
- автономность и возможность работы без постоянного подключения к сети;
- приватность и локальная обработка данных;
- использование доступных ресурсов устройства или собственного сервера;
- резервный режим при недоступности облачных провайдеров.

### Облачные модели
- доступ к дополнительной вычислительной мощности;
- использование моделей, превосходящих локальные ресурсы по отдельным задачам;
- специализированные возможности и масштабирование.

Локальные и облачные модели — взаимодополняемые исполнители. Ни одна из них не должна становиться единственным носителем идентичности или памяти Лилы.

### Серверная проверка реальных model providers

Dedicated Lila Core Backend CI проверяет production composition root независимо от Android/Windows клиентов:

- Реальный native Ollama endpoint проходит authenticated provider registration, model probe, per-conversation selection и model-powered turn.
- Реальный llama.cpp server проходит тот же Core API через OpenAI-compatible adapter (/v1/models, /v1/chat/completions).
- Оба сценария используют подписанный JWT/JWKS, owner-scoped encrypted SQLite, проверку истории после перезапуска приложения и изоляцию другого владельца.
- Проверка фиксирует только HTTP method, port, path и status code; prompts, response bodies, authorization headers и secrets не журналируются.
- Это подтверждает серверный контракт Ollama и OpenAI-compatible протокола. Реальный LM Studio на пользовательской Windows-среде остаётся отдельной, отложенной проверкой.

## 6. Клиентские приложения

Клиенты предоставляют пользователю интерфейс и доступ к возможностям Core:
- **Lila Desktop** — настольный интерфейс, рабочее пространство, управление подключениями и взаимодействие с локальной средой.
- **Galaxy Android** — мобильный интерфейс, голосовое и текстовое взаимодействие, мультимодальный ввод и доступ к функциям системы.

Клиенты не должны независимо определять личность Лилы или создавать несовместимые копии памяти. Они используют общий контракт Core и согласованные механизмы синхронизации контекста.

## 7. Поток обработки задачи

1. Пользователь обращается к Лиле через Desktop, Android или другой клиент.
2. Запрос и доступный контекст поступают в Lila Core.
3. Core определяет тип задачи и задействует нужные функциональные контуры.
4. Model Router выбирает подходящего локального или облачного исполнителя.
5. При необходимости агентный контур вызывает инструменты или внешние сервисы.
6. Результат проверяется, связывается с исходной задачей и возвращается в общий контекст и память по установленным правилам.
7. Клиент показывает ответ пользователю.

## 8. Схема связей

```mermaid
flowchart TB
    GALAXY["PROJECT GALAXY — экосистема и платформа"]

    subgraph CLIENTS["Клиентские приложения"]
      DESKTOP["Lila Desktop"]
      ANDROID["Galaxy Android"]
    end

    subgraph CORE["LILA CORE — единое ядро"]
      ID["LILA: единая идентичность, контекст и память"]
      subgraph LOOPS["Функциональные контуры"]
        DIALOG["Диалоговый контур"]
        REASON["Reasoning"]
        MULTI["Мультимодальность"]
        AGENT["Агентный контур"]
      end
      ROUTER["Model Router"]
    end

    subgraph EXEC["Исполнительные среды"]
      LOCAL["Локальные модели"]
      CLOUD["Облачные модели"]
      TOOLS["Инструменты и внешние сервисы"]
    end

    GALAXY --> CLIENTS
    GALAXY --> CORE
    DESKTOP <--> ID
    ANDROID <--> ID
    ID <--> LOOPS
    LOOPS <--> ROUTER
    ROUTER <--> LOCAL
    ROUTER <--> CLOUD
    AGENT <--> TOOLS
    LOCAL --> ROUTER
    CLOUD --> ROUTER
    ROUTER --> ID
```

## 9. Архитектурные инварианты

1. **Одна Лила:** локальный и облачный режимы — формы исполнения одной системы, а не отдельные личности.
2. **Единая память и контекст:** приложения и модели используют согласованный общий слой состояния.
3. **Модели сменяемы:** замена провайдера или локальной модели не должна менять идентичность Лилы.
4. **Маршрутизация по задаче:** исполнитель выбирается исходя из требований задачи и доступных ресурсов.
5. **Модульность контуров:** диалог, reasoning, мультимодальность и агентные действия развиваются независимо, сохраняя общий контракт.
6. **Автономность:** локальный режим должен обеспечивать максимально полезную работу без обязательной зависимости от облака.
7. **Контролируемые действия:** инструменты и автоматизация работают через явные интерфейсы, с проверкой результата и необходимыми разрешениями.

## 10. Что эта схема определяет — и чего пока не определяет

Документ фиксирует концептуальную архитектуру и отношения между уровнями системы. Он **не** задаёт окончательные технологии, протоколы, API, схемы базы данных, формат памяти, конкретные модели или распределение процессов по устройствам. Эти решения должны оформляться отдельно в технических спецификациях и ADR, не нарушая перечисленные архитектурные инварианты.


## Live LM Studio provider verification

The provider-neutral Core adapter is exercised against LM Studio's real headless `llmster` runtime in the Linux Backend CI. The runtime serves a bounded CPU GGUF model through the OpenAI-compatible `/v1/models` and `/v1/chat/completions` endpoints and is bound only to `127.0.0.1`. The authenticated E2E verifies provider discovery/selection, chat, durable AES-GCM-protected history after application recreation and owner isolation. This is service-level Linux verification, not Windows desktop or Android client verification; those remain deferred by user decision.


## Durable Core SQLite recovery boundary

The existing encrypted SqliteLilaStore exposes explicit operator-side create_backup() and restore_backup() operations.

1. Backup uses SQLite's online backup API so committed WAL transactions are captured consistently.
2. The snapshot is normalized to DELETE journal mode and published as one database file plus a bounded HMAC-authenticated manifest.
3. The manifest binds the exact file digest, byte size, schema version and creation time; the HMAC key is derived from the existing storage key and is never persisted.
4. Restore verifies manifest authentication, SHA-256, SQLite integrity_check, foreign-key consistency, schema version and the existing storage-key check before writing to a new destination.
5. Existing paths are never overwritten. The operator must stop the service before switching its configured database path to the restored file.

This is a backend recovery primitive, not a public HTTP route or scheduled backup service. It covers the Core SQLite database only; image/media storage and Redis operational state require separate backup policies. Off-site retention and a production restore drill remain unverified.


## Durable turn-provenance integrity — SQLite schema v11

Assistant-turn provider/model provenance is now cryptographically bound to its retained assistant message:

- lila_messages.turn_metadata_mac stores a 32-byte HMAC derived from the existing storage index key, with the separate lila-turn-metadata-v1 domain prefix.
- The canonical HMAC payload includes the owner HMAC key, conversation HMAC key, assistant sequence, provider ID, model ID, fallback source provider/model/reason and identity revision.
- The write path stores the message MAC and lila_turn_metadata row in the same SQLite transaction. The paginated history path verifies the MAC before exposing provenance. Backup/restore's full record-integrity sweep checks the same binding.
- The v10→v11 migration adds the message column and backfills existing provenance once. Older rows had no authenticator, so the migration authenticates the values present at upgrade time; it cannot establish pre-migration authenticity.
- A metadata row without a matching message MAC, or a message MAC without its metadata row, fails closed. This binds retained provenance but is not a full append-only audit chain and cannot independently detect deletion of the entire message plus metadata.
- Backend exact-head CI on code HEAD 063ebb08fbfabfdc9c8c59b7f83727cd8f3533a2 passed [#46916423884](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916423884) and [#46916416117](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916416117): 420 passed, 4 skipped, 1 warning; authenticated Ollama, llama.cpp and LM Studio E2E passed.



## P0 storage recovery — atomic no-replace publication

The Core SQLite backup and restore paths publish files with same-directory hard links and create-if-absent semantics; competing destinations are never overwritten and unsupported hard-link filesystems fail closed. After a destination may have been published, no pathname-based rollback deletion is attempted. See the following “SQLite backup publication and recovery semantics” section for uncertain outcomes, orphan handling and operator recovery.


## SQLite backup publication and recovery semantics

The Core SQLite backup adapter publishes a database and signed manifest as separate same-directory hard links with create-if-absent semantics. The manifest is the restore commit marker. A database-only artifact left by a manifest collision is not a valid backup and restore rejects it.

After a destination may have been published, the adapter must not attempt pathname-based rollback with a separate inode check and unlink: that sequence is not atomic and can delete a replacement. Post-link verification and directory-fsync failures surface as `LilaStorePublicationUncertainError`; the destination is preserved and must be inspected before retrying. This deliberately prefers a visible orphan/uncertain result over destructive cleanup.

This contract covers the Core SQLite file only. It does not imply off-site replication, media/Redis backup or a production restore drill.


## Authenticated transcript completeness (SQLite schema v12)

Conversation history is protected by a per-message HMAC chain and a per-conversation authenticated head. The message MAC binds owner and conversation indexes, sequence, role, timestamp, nonce/ciphertext digests, and the previous MAC. The head binds message count, last sequence, and final MAC. Reads, turn appends (including idempotent completion), backup, and restore verify the chain and head.

The v11→v12 migration backfills existing rows while preserving strictly increasing legacy sequence values. This detects message-row deletion, truncation, reordering, and modification while the authenticated seal remains present. It does not detect deletion of an entire conversation together with its seal or rollback of the complete database to an earlier valid snapshot; those require an external monotonic checkpoint or authenticated store-wide inventory. Memory-record deletion inventory remains separate work.
