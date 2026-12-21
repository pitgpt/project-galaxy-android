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


## Bounded provider model discovery — Core API increment

The existing authenticated Core composition exposes read-only `GET /v1/lila/models` for discovery against the operator-configured OpenAI-compatible endpoint. The endpoint does not accept a client-supplied provider URL, model endpoint, or credential. It uses the same server-held provider configuration and HTTP client as Core inference.

The response contains the non-secret configured provider ID and model IDs only, represented as `{"id": model_id}` objects to keep the catalog response extensible without exposing upstream metadata. Upstream metadata is discarded, duplicate IDs are removed, the result is capped at 100 entries, each ID is limited to 256 characters, and the decoded response is capped at 1 MiB. Authentication is required; absent Core provider configuration fails closed. Provider errors are mapped to stable sanitized API details, and redirects are not followed so bearer credentials cannot be forwarded to another origin.

This is discovery for the single configured endpoint, not a multi-provider CRUD registry or a model router. Persisted provider switching, client-selected model execution, endpoint probing across arbitrary user URLs, and per-provider credential storage remain outside this increment. The endpoint contract is compatible with OpenAI-style `/v1/models` responses and can be used by configured local OpenAI-compatible servers, but live Ollama/LM Studio/llama.cpp catalog behavior is not claimed until service-level E2E is run against each real server.


## Streaming completion integrity regression — 2026-12-04

The OpenAI-compatible SSE adapter must not treat a provider stream that emits partial assistant text and then closes without the protocol `[DONE]` marker as a completed model response. It raises the existing sanitized `ModelProviderUnavailable` path instead. A regression now asserts that provisional deltas may have been emitted, no successful final response is returned, and the HTTPX stream is closed. This preserves the Core's existing durable-turn/idempotency boundary: provisional UI text is not evidence that the assistant turn committed.

Test added in `backend/tests/test_lila_core_openai_compatible.py` on the existing streaming feature branch. Exact-head CI for the follow-up commit `646641ff1932ec9053d79196b98860e91281222d` completed successfully in Backend CI run [#47391020634](https://github.com/pitgpt/project-galaxy-android/actions/runs/47391020634). The earlier parent run #47301493068 is superseded as validation evidence. This verifies the current backend/Core workflow only; no Android or Windows client validation is claimed.


## Real local-provider service E2E — 2026-12-04

A backend integration test exercises the configured FastAPI lifespan composition root with a real loopback TCP HTTP server implementing the OpenAI Chat Completions-compatible SSE contract. The request travels through authenticated Core streaming, the production OpenAI-compatible adapter, and encrypted SQLite history. The test verifies provider/model identity, bearer-secret use only on the server-to-provider hop, completion ordering, durable user/assistant history, and cross-owner isolation after the request. The fixture uses Python's standard-library HTTP server; it introduces no runtime dependency and does not pretend to be a real Ollama, LM Studio, or llama.cpp installation. This closes the mocked-transport gap for the service boundary, while live-provider interoperability and physical-device acceptance remain separate.


### Backup destination publication hardening

The encrypted SQLite backup publisher uses a same-directory temporary snapshot and an atomic no-replace hard-link publication. A dangling symbolic link at the destination is still an occupied directory entry even though `Path.exists()` follows the link and reports false. The final `os.link` must therefore remain the authoritative no-replace operation; it must fail rather than follow or replace that dangling link.

A POSIX regression in `backend/tests/test_lila_core_sqlite_store.py` verifies that a dangling destination symlink is preserved, its target is not created, and the temporary backup is cleaned up. This is path-publication hardening only; it does not provide whole-store anti-rollback protection or an independent trusted checkpoint.

On Windows, run Core as the account that owns the storage directory, or provision it with SYSTEM or Administrators as owner and grant the Core account access. The store rejects other owners, broader allow entries, and reparse points at the objects it checks. Keep the database and backup directories under an administrator-controlled local NTFS path. The backup operation rechecks the source directory and file permissions each time and requires a private destination directory on a filesystem that supports hard links.

To validate recovery, copy the standalone snapshot into a separate private directory and open it with the same storage key. Check SQLite integrity and read known history, memory and idempotent replies with the expected owner. Keep the key available through the existing secret management process. Treat the live database and its SQLite sidecars as active files during backup.

Before publishing a new snapshot, Core checks the SQLite file and its foreign keys, verifies the storage key, and authenticates and decodes each encrypted record in the temporary copy. This covers messages, memories, completed turn responses, provider configurations and conversation model selections. A fault leaves the requested destination unpublished. The scan is proportional to the size of the snapshot and releases the source connection before validation. It cannot verify freshness against an independent checkpoint.

Local Windows verification detected six forms of corruption that produced SQLite `integrity_check = ok`. Core rejected all six and left the destination empty. The Windows restore test also recovered the provider credential and conversation model selection. The full local backend suite reported **272 passed, 6 skipped**.

The [offline backup verifier](../../backend/README.md#verify-a-backup-before-restore) runs the same checks against a finished snapshot under the current account. It opens the file read-only without initializing or migrating it, refuses SQLite sidecars, and reads the key through the same configuration as the service. Run it under the destination service account before starting a restore rehearsal.


## Exact-head backend CI refresh — 2026-12-05

- Draft PR #151 head `646641ff1932ec9053d79196b98860e91281222d`, base PR #126 head `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`.
- Backend CI run #47391020634: SUCCESS, completed 2026-12-04 17:49 UTC. The prior successful run at `b732516...` is not used as exact-head evidence for this revision.
- PR remains OPEN / Draft and is not merged. The successful workflow does not establish live Ollama, llama.cpp or LM Studio interoperability; its bounded local service fixture remains a protocol test, not a vendor runtime.
- Android and Windows client acceptance is DEFERRED / NOT TESTED by current development scope.


## Authenticated provider catalog through production composition — 2026-12-05

The existing service-level local HTTP provider E2E now verifies model discovery on the same FastAPI production composition root used for authenticated streaming turns. The loopback provider exposes a bounded OpenAI-compatible `GET /v1/models` fixture; the test proves unauthenticated Core discovery returns 401 without upstream egress, authenticated discovery returns only configured provider ID and model IDs, and the server-held provider credential is used only on the provider hop and is absent from the Core response. The same test then streams a turn through that provider and checks durable owner-scoped history. This adds coverage for the existing discovery contract; it does not introduce client-supplied endpoints, multi-provider routing, or new dependencies. The fixture is a protocol-level local HTTP service, not a live vendor server.


## Provider catalog error redaction regression — 2026-12-05

Added a service-level regression against the same production composition root using a loopback provider that responds to authenticated `GET /v1/models` with HTTP 400 and a deliberately sensitive upstream diagnostic. The Core must return its stable sanitized 502 response while the credential and upstream diagnostic remain absent from the client response. The test also confirms the request reaches only the configured catalog path with the server-held credential. This verifies the existing error-sanitization contract under an adversarial provider response; no new API, runtime dependency, or provider behavior was introduced.


## Authenticated per-turn model selection — 2026-12-05

Core turn requests accept an optional `model_id`. If omitted, the operator-configured default remains active. If supplied, the authenticated API fetches the bounded model catalog from the same configured OpenAI-compatible provider and rejects an ID absent from that catalog with HTTP 422 before inference. It then creates a request-scoped adapter using the existing server-held endpoint and credential, changing only the selected model ID. No client-supplied endpoint/provider URL/credential is accepted or persisted. Streaming and non-streaming requests use this resolution path and retain the existing durable commit/idempotency service. Service E2E covers successful alternate-model selection and invalid-model rejection before provider POST. This is selection within one configured provider, not multi-provider routing. Catalog lookup on selected turns adds one upstream request; no cache is introduced without a measured freshness/latency decision.


## Streaming composition lifecycle regression — 2026-12-05

The authenticated model-selection helper is a normal async function, not an async generator. Provider/store initialization and the FastAPI lifespan `yield`/resource cleanup remain owned by the lifespan context. Keep request-scoped adapter resolution outside the lifespan generator so Python can import the production composition root and backend tests can collect normally. Exact-head Backend CI on the preceding model-selection commit exposed this syntax regression during pytest collection; it was corrected in the same Draft branch. The corrected commit must receive its own terminal Backend CI before acceptance is claimed.


## Live local-provider E2E request accounting — 2026-12-05

Backend CI on HEAD `61eb82c4795abf0540347607b5226e063fb1ec7d` reached the full suite (147 passed, 1 skipped) but failed the authenticated production-composition E2E because it expected two upstream requests. The implemented model-selection contract intentionally validates the selected model against the configured catalog before inference, so this scenario performs three requests: initial authenticated catalog discovery, per-turn catalog validation, and streaming chat completion. The regression now asserts all three calls and separately checks the per-turn catalog GET before inspecting the final POST. This changes test accounting only; no caching behavior is added.

Research check against the official OpenAI Chat Completions streaming reference confirms SSE chunk objects carry incremental `choices[].delta` data, with optional empty choices for usage-only final chunks. This supports the current parser's delta-oriented design; it does not prove all OpenAI-compatible local servers implement identical edge cases. Keep compatibility covered with local protocol fixtures and avoid assuming vendor-specific extensions. Source: https://developers.openai.com/api/reference/resources/chat/subresources/completions/streaming-events/ . No SDK/dependency copied or added.


## JSON turn model-selection rejection regression — 2026-12-05

The service-level local-provider fixture also covers the non-streaming authenticated `POST /v1/lila/turns` route: an unknown requested `model_id` must return the stable 422 selection error after catalog GET and before any inference POST. This complements the streaming-route regression and prevents route-specific bypass or accidental inference on an invalid selection. It uses the existing configured provider endpoint and server-held credential only; no new API surface or dependency.



## JSON turn successful model-selection regression — 2026-12-05

The service-level local HTTP provider E2E now verifies the positive path for optional `model_id` on authenticated non-streaming `POST /v1/lila/turns`, complementing the existing invalid-model rejection test. Through the FastAPI production composition root it asserts catalog discovery, the selected model ID on the upstream inference request, the sanitized Core response, durable user/assistant history and cross-owner isolation. The fixture uses the existing loopback OpenAI-compatible SSE provider and server-held credential; it adds no runtime dependency and does not claim live LM Studio/Ollama/llama.cpp interoperability.



## Configured local-provider failure is fail-closed — 2026-12-05

A service-level regression uses the existing FastAPI production composition with a loopback OpenAI-compatible provider that returns HTTP 503 and a deliberately private diagnostic during inference. The authenticated Core returns its stable sanitized 503 response, does not expose the upstream diagnostic or server-held credential, and issues only the expected catalog GET plus one inference POST to the configured endpoint. The test records the provider request sequence to guard against accidental alternate-provider/cloud fallback or implicit retry. This proves the configured-endpoint failure boundary in the protocol fixture; it does not claim live LM Studio/Ollama/llama.cpp interoperability or inspect a user's external provider configuration. No runtime dependency or new routing behavior is introduced.



## Streaming model-selection idempotency replay regression — 2026-12-05

The authenticated production-composition E2E submits a streaming turn with an explicitly selected catalog model and repeats the same request using its original idempotency key. The replay returns the committed assistant response/model identity and must not trigger a second chat-completion inference or duplicate durable turn commit. Current route ordering performs selected-model catalog validation before the idempotency lookup, so a replay still issues a provider GET to refresh/validate the catalog; the expected request trace is GET (first turn catalog validation), POST (single inference), GET (replay catalog validation). The regression was corrected to assert exactly one inference POST and distinguish catalog reads from generation calls. This preserves current model-selection validation semantics while accurately testing retry cost. It is tested against the existing loopback OpenAI-compatible SSE fixture; it does not claim live LM Studio/Ollama/llama.cpp validation.


## Opt-in real local-runtime acceptance — 2026-12-05

The tests in `backend/tests/test_lila_core_configured_local_provider_e2e.py` accept an already-running local OpenAI-compatible runtime. Configure `LILA_LIVE_LOCAL_BASE_URL` (loopback HTTP only), `LILA_LIVE_LOCAL_MODEL_ID`, and optionally `LILA_LIVE_LOCAL_API_KEY` to run the two opt-in cases against it. From `backend`, run `python -m pytest -q tests/test_lila_core_configured_local_provider_e2e.py`. The two controlled TCP cases also run without an installed model.

The live tests check model discovery, explicit selection, streaming and history through the public API after Core restarts. A second owner sees an empty conversation. The cancellation test closes a real HTTP connection to Core after the first delta. Core cancels its upstream request and waits for cleanup even when the response scope has been cancelled. Neither client disconnect nor upstream read timeout publishes a partial turn. A cancelled request stays reserved because inference may already have run. Retrying its key does not start another generation.

The tests exercise the normal Core JWT verifier with ES256 tokens and an ephemeral loopback JWKS issuer. They use distinct signed owner subjects and assert that Core rejects a signed token with a different audience. Local acceptance on Windows with llama.cpp build b12631 and the installed Qwen 3.5 9B GGUF passed all four cases, including the two opt-in tests. The full backend run reported 159 passed and 1 skipped. The llama.cpp log confirmed cancellation and release of its generation slot. Ollama, LM Studio and the deployed identity provider require separate live runs.



## JSON selected-model idempotency replay regression — 2026-12-05

The authenticated non-streaming Core turn now has a service-level regression for replaying a committed request with its original idempotency key and explicit catalog model. Through the existing FastAPI production composition and a loopback OpenAI-compatible provider, the test asserts that both calls return the same committed response, catalog validation may run again, but exactly one inference POST occurs. It also checks the durable conversation contains exactly the user/assistant pair and remains inaccessible to another owner. This is a parity hardening of the existing JSON route contract; no API shape, provider routing, or dependency changes. Fixture limitation: this verifies the local protocol endpoint, not a live vendor runtime.


## Idempotency request binding includes model selection — 2026-12-05

A Core idempotency key is bound to the authenticated owner, conversation, user message, and optional explicitly selected model ID. Reusing the same key and message with a different model is a different request and returns HTTP 409 instead of replaying the prior model's response. The encrypted request digest uses the existing domain-separated owner/conversation HMAC material and adds a model-selection field (<configured-default> when no explicit model ID is supplied); raw identifiers and message text remain out of the index. Reservation, completion, and safe reservation release calculate the same digest, preserving atomic turn commit and retry behavior.

Databases written before model selection may contain idempotency rows signed without a model field. Core reads those rows in place for default-model retries with unambiguous message encoding. A completed row still returns its encrypted reply after restart, and a pending row remains pending. Explicit model requests never use the legacy match. Messages with an embedded NUL cannot safely use the legacy match because the old database does not record the encoding version. With the compatibility change, the local backend suite reported 157 passed and 3 skipped.

A service-level regression uses the existing production FastAPI composition and loopback OpenAI-compatible provider to verify that a second valid catalog model with the same idempotency key causes a sanitized 409, no second inference POST, one durable user/assistant pair, and owner isolation. Catalog validation still occurs before idempotency reservation on the API route, so the changed-model attempt performs a catalog GET; this increment does not remove that preflight request. No schema migration or new runtime dependency is needed because the digest is stored in the existing request row. Exact-head Backend CI must verify this change before acceptance is claimed.

### Replay while the provider is offline

Both turn routes now check for an existing explicitly selected request in SQLite before contacting the provider. A matching completed request returns its recorded model response even after Core restarts with the provider offline. A pending request stays pending, and a mismatched request fails with 409 before contacting the provider. A new request still validates its chosen model against the catalog and reserves its idempotency key before inference. The read-only replay check leaves missing keys unreserved.

The Core integration tests send a turn over the local provider connection, stop the provider, restart Core against the same encrypted database, and replay the response via JSON and SSE. The fixture records one catalog request and one inference request for each completed turn. The earlier descriptions of catalog refresh during replay refer to the prior route ordering.

The full backend suite with the real local Qwen runtime enabled reported 159 passed and 1 skipped on Windows. The llama.cpp log reported cancellation of the generation and release of its slot.

### Provider deadline

`LILA_PROVIDER_TIMEOUT_SECONDS` bounds each catalog request and each generation request from start through response consumption. Individual HTTP operations have the same limit. Regular SSE heartbeats or small response chunks do not extend the overall deadline. An expired request closes the upstream response and follows the existing sanitized unavailable path. Any provisional text stays out of durable history.

The deadline regressions exercise both catalog and chat responses that keep sending bytes past a one-second limit. The complete backend run on Windows with the real local Qwen runtime reported 161 passed and 1 skipped.

### Conversation and memory through a local model switch

Set `LILA_LIVE_LOCAL_SECOND_MODEL_ID` in addition to the live model settings to test two model IDs exposed by the same local catalog. The Windows acceptance run used llama.cpp b12631 in router mode with a one-model limit, Qwen 3.5 9B and Gemma 4 12B.

After a Qwen turn, the test writes two encrypted memory records with the same ID under different owners, restarts Core and selects Gemma for the same conversation. It inspects the actual upstream request to verify that Gemma receives the previous user and assistant messages and only the authenticated owner's memory excerpt. After another restart, public history returns both turns with their respective assistant model IDs. The full backend run reported **162 passed, 1 skipped**.

### Integrating streaming with the owner provider registry

The backend integration combines the tested streaming and persistence path from PR #151 with the encrypted registry from PR #129. Owner-managed turns resolve the conversation's selected provider and use its pinned egress client for the whole stream. Per-request model IDs are available for the operator catalog when the owner has no managed provider. Once the registry controls routing, the owner selects the provider and model on the conversation endpoint.

When a selected local provider cannot connect, the SSE request reports a safe retry and retains the prior history. The integration test checks the actual ordered provider requests when switching from cloud to local and when the local provider is unavailable. The provider connection test still asks for one regular JSON completion. For `localhost`, each approved loopback address gets part of the remaining connection budget so a slow IPv6 failure leaves time to try IPv4.

The opt-in acceptance suite also registers an actual local runtime when it is on one of the registry's supported loopback ports. It selects a model through the owner API, streams a turn with signed credentials, checks its provider and model IDs, then reads the committed response from history.

The integrated backend suite passed on local Windows with a real llama.cpp router serving Qwen and Gemma: **261 passed, 1 skipped**. This includes the live owner-managed route. The separate pinned-socket fixture binds its port exclusively so it can also run while the model server is active.

Native Ollama streams NDJSON from `/api/chat` through the same Core SSE endpoint. Core emits only assistant text and commits it after the provider's final `done: true` record. Truncation, provider errors, cancellation and expired deadlines never commit partial text. Catalog and chat requests have a total deadline. The JSON turn and connection check both retain Ollama's non-streaming request mode.

The native protocol and registry tests exercise early chunks, split UTF-8, cancellation, timeout, response size, truncated replies, durable completion and idempotent retry. The full local Windows backend run reported **265 passed, 5 skipped**. This uses controlled Ollama protocol responses. A live Ollama executable is still required for runtime acceptance.

An operator-configured provider on localhost, a literal private or loopback IP, or the Docker host gateway uses a direct HTTP client. The catalog, probe and both turn routes share this client. An ambient proxy setting cannot receive the local provider credential or chat payload. HTTPS still uses the configured CA trust. The regression runs separate loopback provider and proxy servers and verifies that the proxy sees no requests.

The local Windows run with real Qwen and Gemma via llama.cpp and the proxy regression reported **270 passed, 1 skipped**.

The Compose workflow also exercises production-mode Core with real Redis. After Core restarts against the same SQLite file and Redis service, an owner at the daily turn limit still receives 429 before any provider request. Their committed history remains accessible, a second signed owner has no access to it, and that owner's quota is independent. The test isolates these storage and rate-limit behaviors with a controlled model response and an ephemeral identity issuer.
