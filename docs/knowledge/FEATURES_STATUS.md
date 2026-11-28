# Features Status

**Срез:** 2026-11-28 23:42 MSK. Для обновления статуса см. [DEVELOPMENT_GUIDE.md](DEVELOPMENT_GUIDE.md).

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
| Canonical Lila identity | В main нет серверного snapshot | Draft #145 HEAD c3114fe — Core snapshot, authenticated endpoint, Android remote repository и turn metadata; Backend CI #161 PASS, Android CI #1042 7/7 PASS incl. live E2E | Физический Android, Windows/LM Studio, per-message identity revision persistence и UI consumer |
| ComfyUI image generation | В main отсутствует end-to-end feature | Draft #132/#145; Android CI #1042 PASS: same-conversation ComfyUI v0.46.0 CPU job, encrypted result and SQLCipher reopen | SDXL GPU inference on RTX 5060 Ti and physical-device image acceptance |
| Agentic Runtime | В main отсутствует | Approved design and staged plan in #143 / issue #144 | Не начинать execution implementation до P0-A/B/C и P1 prerequisites |
| Lila Desktop | В main отсутствует | Product/technical foundation docs in #117 | Windows overlay proof-of-concept; separate executable repo/app |
| Personality evolution / integrity monitor | Исследовательское направление описано в PR #116 research doc | Концептуальная гипотеза, не функция | Разработать testable functional self-model and audit model only after Core identity/memory |

## Подробные блокеры

### P0-A — secure local data

- Main: Room schema v2 без SQLCipher.
- Draft stack #130/#132/#145: SQLCipher, Android Keystore database key, plaintext migration/recovery, WAL, backup exclusions and AES-GCM media.
- Exact-head Android CI #1042 passed instrumentation; its live API 33 E2E also verified PRAGMA integrity_check, WAL mode, independent Room/SQLCipher reopen, Keystore unwrap and encrypted image readback.
- Gate still open for physical-device migration/recovery, backup/restore and hardware Keystore invalidation. Do not mark Integrated or Verified from emulator CI.

### P0-B — model-powered Core chat and identity

- Core contracts/history/memory/provider routing remain in the open #116–#132 stack; canonical identity and Android projection are in Draft PR #145.
- Current #145 HEAD c3114feadd7884911fca5cb8c794fb63e5255d04: Backend CI #161 PASS (320 passed, 2 skipped, 1 warning); Android CI #1042 PASS (7/7).
- Server Core owns the immutable lila.primary snapshot, SHA-256 revision and provider-neutral prompt. ContextAssembler validates identity before owner-scoped history/memory; provider connection test fails closed before registry access/egress.
- Android adds HttpLilaIdentityRepository over the existing authenticated catalog transport, exposes it from GalaxyApplication, and requires agent_id/identity_revision on normal turns and completed idempotent replay.
- Live API 33 E2E fetched the canonical snapshot and verified the same revision across Ollama, llama.cpp and explicit fallback in one conversation; fallback disclosure survived remote-history reconstruction and idempotent replay.
- Remaining auditability/UI gap: identity revision is present in LilaTurnResult but is not stored as per-message Room metadata; no dedicated identity-profile UI consumer is claimed. No physical-device acceptance.

### P0-C — providers and model routing

- Backend provider registry and routing: #129; Android provider settings and per-conversation selection: #130.
- Live authenticated E2E on #145 HEAD c3114fe exercised Ollama native API and llama.cpp OpenAI-compatible /v1 discovery/chat, including explicit fallback and provider disclosure.
- LM Studio uses the generic OpenAI-compatible adapter and has tests, but no live validation on the user's Windows machine. No live cloud-provider acceptance is claimed.
- Gate: run LM Studio on Windows, verify discovery/chat and secret redaction; separately validate a cloud provider if configured.

### P1 — image generation in active conversation

- #132 provides ComfyUI runtime, durable request/job records, Room/SQLCipher metadata, encrypted media and conversation UI.
- Android CI #1042 on #145 HEAD c3114fe passed the live API 33 Android/Core/ComfyUI E2E. The same conversation received a real ComfyUI v0.46.0 CPU job using deterministic EmptyImage → SaveImage at 64×64.
- The test verified job/result history, PNG signature/dimensions/SHA-256, SQLCipher integrity/WAL, independent database reopen and AES-GCM media readback.
- This is not SDXL inference or GPU verification. Gate: execute lila.sdxl.v1 with a real checkpoint on the user's RTX 5060 Ti and validate cancellation/recovery/history on a physical Android device.

## Agentic Runtime

- #143 architecture is approved for staged implementation; issue #144 tracks it.
- First prerequisite phase explicitly audits P0-A/P0-B/P0-C and storage guarantees.
- No unrestricted shell or external runtime permission is part of the first MVP.

## Rule

Never advance a feature status just because a branch contains source code. Distinguish implemented, exact-head tested, integrated, and verified in the target environment.
