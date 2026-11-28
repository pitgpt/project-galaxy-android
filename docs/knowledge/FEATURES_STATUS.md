# Features Status

**Срез:** 2026-11-28. Для обновления статуса см. [DEVELOPMENT_GUIDE.md](DEVELOPMENT_GUIDE.md).

## Как читать таблицу

- **В main** — код/документ присутствует в базовой ветке; это не равнозначно production verification.
- **Draft PR** — работа находится в открытом Pull Request и не считается интегрированной.
- **CI passed** — workflow завершён успешно именно на указанном HEAD SHA.
- **CI failed / running** — точное состояние, зафиксированное при последней проверке; перед новой задачей перепроверить.
- **Verified** — только при наличии доказанной проверки целевой среды.

## Основные продуктовые области

| Область | Main | Разработка в Draft PR | Следующая проверка |
|---|---|---|---|
| Android Compose shell | Реализован базовый app, MainActivity, GalaxyHome | UI расширен в #127/#130/#132 | Физическое устройство и полный user flow |
| Characters / chat model / local Room | Domain модели, Room DAO/repositories, DB v2 | Encrypted database + Core sync в #130/#132 | Миграция, recovery и exact-head instrumentation на интегрированной ветке |
| Supabase auth | Клиентская интеграция и Keystore-backed encrypted session | Дополнительное encrypted backend configuration в #130 | Реальный identity provider и восстановление сессии на устройстве |
| Room/SQLCipher | В main Room не зашифрована | Encryption, migration/recovery, zeroizing helper в #130 и последующих ветках | Exact-head instrumentation, backup/restore и device validation |
| FastAPI / Realtime credentials | Реализованы JWT validation, ephemeral token issuance, quota/session boundaries | Core API развивается рядом, оставаясь отдельной областью | Deployment, production identity provider, HTTPS, observability |
| Realtime voice | Есть credential API, session leases и Android WebRTC transport code | Интеграции/проверки расширяются отдельно | Физическое устройство, microphone permissions, connect/disconnect/reconnect |
| Lila Core contracts | Отсутствуют в main baseline | Foundation PR #116; Android chat #127 | Полный authenticated turn flow |
| Context / history / memory | В main только локальные Room memory records и чат | Core context/memory/history slices #118–#126 | Cross-owner isolation, persistence, retention/export/delete |
| Provider registry / model routing | В main отсутствует Core provider catalog | #128/#129; Android UI #130 | Local Ollama/LM Studio/llama.cpp и cloud provider live tests |
| Canonical Lila identity | В main нет серверного snapshot | Server snapshot, authenticated endpoint и provider-neutral prompt в Draft #145 HEAD f8538ff8…; Backend CI #159 PASS (320 passed, 2 skipped), Android CI #1040 PASS (7/7) | Android remote identity repository, строгий разбор agent_id/identity_revision, parity при смене модели и физическая приёмка |
| ComfyUI image generation | В main отсутствует end-to-end feature | Large integration PR #132 | Finish live Android/Core E2E, migrations, job recovery and device run |
| Agentic Runtime | В main отсутствует | Approved design and staged plan in #143 / issue #144 | Не начинать execution implementation до P0-A/B/C и P1 prerequisites |
| Lila Desktop | В main отсутствует | Product/technical foundation docs in #117 | Windows overlay proof-of-concept; separate executable repo/app |
| Personality evolution / integrity monitor | Исследовательское направление описано в PR #116 research doc | Концептуальная гипотеза, не функция | Разработать testable functional self-model and audit model only after Core identity/memory |

## Подробные блокеры

### P0-A — secure local data

- Main: Room schema v2 без SQLCipher.
- Draft stack #130 descendants: encrypted DB key, SQLCipher open helper, plaintext migration, recovery, encrypted media and backup exclusions.
- Gate: no completion claim until final integrated branch has exact-head Android instrumentation pass and the backup/restore/recovery expectations are tested.

### P0-B — model-powered Core chat and identity

- Core contract foundation #116; chat client #127; persistence/context/memory work #118–#126; identity slice #145.
- Current #145 HEAD `f8538ff8ac6ade188be8b11b9e6971a0f6d4b313`: Backend CI #159 PASS (320 passed, 2 skipped, 1 warning); Android CI #1040 PASS (7/7 jobs).
- The server-side provider test resolves identity before provider registry access/egress; tests assert canonical persona/revision in the system prompt, fail-closed 503/no-egress, and identity metadata in durable idempotent replay.
- Failures on superseded HEADs e60529d/c6e33a5 were test/fixture integration issues and are resolved on current HEAD.
- Remaining gap: Android has no remote identity repository; `HttpLilaTurnProvider` ignores `agent_id` and `identity_revision`. The Live E2E job on #1040 exercised Ollama only; llama.cpp/ComfyUI/live Android/Core substeps were skipped.
- Gate: add Android remote identity repository, strictly parse identity metadata on normal and replayed turns, verify stable identity revision across provider switching, and run a real authenticated Android client turn against Core. Device/Windows verification remains separate.

### P0-C — providers and model routing

- Backend provider registry and local/cloud routing: #129.
- Android provider settings and model per-conversation selection: #130.
- Gate: test a configured cloud provider and a local Ollama/LM Studio/llama.cpp provider through the Core API, verify explicit selection/fallback semantics and secret handling.

### P1 — image generation in active conversation

- #132 adds ComfyUI APIs, runtime, workflow import, durable request/job records, Room/SQLCipher metadata, encrypted media, and conversation UI.
- Exact-head #132 run #1028 completed with 7/7 jobs PASS. PR #145 run #1040 also passed the separate production-authenticated ComfyUI v0.46.0 CPU lifecycle test (1 passed), including Redis quota and encrypted history after restart.
- The #1040 Live E2E job exercised Ollama only; llama.cpp, ComfyUI and live Android/Core substeps were skipped. Neither run proves SDXL GPU inference.
- Gate: run the existing `lila.sdxl.v1` workflow on a real ComfyUI Windows runtime/checkpoint, then validate cancel/recovery/duplicate submission and image history on physical Android.

## Agentic Runtime

- #143 architecture is approved for staged implementation; issue #144 tracks it.
- First prerequisite phase explicitly audits P0-A/P0-B/P0-C and storage guarantees.
- No unrestricted shell or external runtime permission is part of the first MVP.

## Rule

Never advance a feature status just because a branch contains source code. Distinguish implemented, exact-head tested, integrated, and verified in the target environment.
