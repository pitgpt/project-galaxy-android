# Development Guide for Project Galaxy

Этот документ — обязательная инструкция для каждой инженерной итерации, автоматизации, исследовательского аудита и нового участника разработки.

## 1. Перед началом задачи

1. Прочитать этот документ, README.md и PROJECT_STATE.md.
2. Установить актуальный main SHA и проверить, не изменился ли он после снимка.
3. Проверить Galaxy Dev Audit, открытые PR, точные head/base SHA, dependency chain и GitHub Actions runs.
4. Найти существующий код, тесты, архитектурные документы и ADR по затрагиваемой области.
5. Сверить статус функции: main, Draft PR, tested, integrated или verified.
6. Сформулировать минимальную вертикальную задачу и её acceptance criteria.
7. Не создавать повторную реализацию, если нужный контракт или компонент уже существует в ветке-родителе.

## 2. Проверка PR и CI

- CI относится только к commit SHA, на котором он был запущен. При каждом новом commit предыдущий зелёный статус не подтверждает новый HEAD.
- Перед работой с зависимой feature branch проверить актуальный HEAD родительского PR и точный base SHA.
- Не начинать несвязанную новую задачу, пока предыдущая обязательная CI-проверка не достигла terminal status или не зафиксирован конкретный внешний блокер.
- In-progress CI дольше 30 минут считать подозрительной задержкой: проверить workflow/job, не запускать дублирующий pipeline без причины.
- Failed CI требует чтения job logs и определения root cause. Не лечить только симптомы и не ослаблять обязательные тесты, чтобы получить зелёный статус.
- Статусы branch mergeability не заменяют сравнение SHA и не доказывают отсутствие divergence.
- Если parent branch изменился, оценить необходимость безопасного forward synchronization. Не переписывать историю.

## 3. Правила feature-разработки

- Работать в отдельной feature branch.
- Предпочитать один небольшой завершённый vertical slice на PR.
- Переиспользовать существующие контракты, storage и adapters.
- Добавлять unit, integration и instrumentation coverage, соответствующее риску.
- Для новых архитектурных границ сначала описывать контракт и ADR, затем реализацию.
- Для security/data changes добавлять fail-closed, owner-isolation, recovery и negative tests.
- Все внешние действия должны иметь проверяемый результат и ясную политику повторной попытки.
- Не добавлять generated user media, secrets или личные данные в репозиторий.

## 4. Обновление Knowledge Base

Документация должна изменяться вместе с кодом и не оставаться задачей "на потом".

После каждого значимого изменения:
1. Обновить соответствующий компонентный документ.
2. Обновить FEATURES_STATUS.md, если изменился статус/объём возможности.
3. Обновить ARCHITECTURE_MAP.md, если изменились границы, потоки или владельцы данных.
4. Создать новый ADR при существенном архитектурном решении; прежний ADR пометить Superseded, не удалять историю.
5. Обновить PROJECT_STATE.md после значимого сдвига main/PR chain/CI/blocker.
6. Добавить краткую запись в CHANGELOG.md.
7. Обновить SOURCE_REGISTER.md, если появились новые канонические источники.
8. Проверить все внутренние ссылки и отсутствие утверждений, которые опережают код.

Для docs-only PR можно обновить несколько файлов одним согласованным набором; не разбивать его на искусственные PR.

## 5. Формат доказательств

Каждый statement о реализации должен иметь:
- точный branch/ref или commit SHA;
- релевантные пути к файлам;
- точный test/CI run, если заявляется проверка;
- границу доказательства (например, emulator test ≠ physical device test).

Рекомендуемый шаблон:
- **Implemented:** ветка и SHA; файлы: …
- **Tested:** workflow/run …; conclusion …
- **Integrated:** target branch + merge commit SHA …
- **Verified:** environment/device/provider + date + observed result …

Не называть CI build production deployment. Не называть mocked/local test реальным провайдером или устройством.

## 6. Архитектурные и продуктовые ограничения

- Один Lila Core, одна каноническая identity и одна согласованная memory model.
- Не добавлять второй Core, второй источник identity или независимую память в Desktop/Android/provider adapter.
- Core provider-neutral; модели сменяемы.
- Principal определяется на сервере через проверенный JWT; клиент не задаёт себе owner ID.
- Секреты не помещать в prompts, source code, logs, Room plaintext или публичные артефакты.
- Agent plans/tool outputs — недоверенные данные. Полномочия выдаёт отдельный server-side policy boundary.
- Не смешивать image-generation job lifecycle с универсальным agent task lifecycle.
- Desktop avatar renderer получает только валидированные versioned events и allow-listed asset refs.

## 7. Полномочия и безопасные границы

В рамках разрешённого процесса допускаются обратимые изменения в feature branches, тесты, коммиты и Draft PR.

Без отдельного разрешения запрещено:
- изменять main;
- вливать или закрывать чужой/существующий PR;
- менять base веток PR;
- force-push или переписывать историю;
- удалять ветки/данные;
- изменять secrets, tokens, permissions, branch protection или repository settings;
- выполнять deployment, release или необратимую миграцию данных.

Перед внешним или необратимым действием проверять полномочия и получать явное подтверждение пользователя.

## 8. Завершение итерации

Итерация считается завершённой только после:
- конкретного изменения кода/документов или зафиксированного доказанного blocker;
- тестов и exact-head CI, где применимо;
- актуальных документов;
- Draft PR с кратким описанием и ограничениями;
- сообщения пользователю с точными SHA, ссылкой, результатами проверок и оставшимися рисками.

Не создавать commit ради видимости активности. Если полезной безопасной задачи нет, сообщить почему и не симулировать прогресс.


## 8. Backend live local-provider E2E

- The Lila Core Backend CI owns service-level provider acceptance. It runs authenticated production-composition scenarios against Ollama, a pinned llama.cpp server and LM Studio's headless llmster runtime.
- LM Studio CI binds the server only to loopback, uses a bounded CPU model and verifies the OpenAI-compatible `/v1/models` and `/v1/chat/completions` paths. The test also checks durable history after application recreation and owner isolation.
- Do not interpret the Linux llmster job as validation of the Windows desktop application or a user's local LM Studio configuration. Android and Windows client tests remain deferred until the Core MVP gate is explicitly met and separately authorized.


The Lila Core Backend CI explicitly includes `feature/lila-memory-consolidation-review-api` in its push triggers. This is a backend-only verification trigger; it does not modify or suppress Android/Windows workflow triggers.
