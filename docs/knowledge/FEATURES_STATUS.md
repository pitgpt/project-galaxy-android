# Features Status

**Срез:** 2026-11-29 23:00 MSK. Для обновления статуса см. [DEVELOPMENT_GUIDE.md](DEVELOPMENT_GUIDE.md).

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
| Provider registry / model routing | В main отсутствует Core provider catalog | Draft #129 HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`; exact-head Backend CI #46309976608 PASS (226 passed, 1 warning); encrypted owner-scoped registry/routing and DNS-pinned egress implemented/tested in Draft | #130 forward sync + exact-head Android CI; live LM Studio/Ollama/llama.cpp and cloud-provider acceptance |
| Canonical Lila identity | В main нет серверного snapshot | Draft #145 HEAD 065d2cdb — Core snapshot, server provenance, durable Core/Room identity revisions и read-only identity screen в GalaxyHome; Backend CI run #46254913849 PASS, Android CI run #46254913865 7/7 PASS | Физический Android и целевая среда |
| ComfyUI image generation | В main отсутствует end-to-end feature | Draft #132/#145; Android CI run #46254913865 PASS: same-conversation ComfyUI v0.46.0 CPU job, encrypted result, SQLCipher reopen; Backend CI run #46254913849 covers cancellation/recovery/idempotency | SDXL GPU inference on RTX 5060 Ti and physical-device image acceptance |
| Agentic Runtime | В main отсутствует | Approved design and staged plan in #143 / issue #144 | Не начинать execution implementation до P0-A/B/C и P1 prerequisites |
| Lila Desktop | В main отсутствует | Product/technical foundation docs in #117 | Windows overlay proof-of-concept; separate executable repo/app |
| Personality evolution / integrity monitor | Исследовательское направление описано в PR #116 research doc | Концептуальная гипотеза, не функция | Разработать testable functional self-model and audit model only after Core identity/memory |

## Подробные блокеры

### P0-A — secure local data

- Main: Room schema v2 без SQLCipher.
- Draft stack #130/#132/#145: SQLCipher, Android Keystore database key, plaintext migration/recovery, WAL, backup exclusions and AES-GCM media.
- Exact-head Android CI run #46254913865 passed 7/7 jobs, including Android instrumentation and live API 33 E2E; the live path verified PRAGMA integrity_check, WAL mode, independent Room/SQLCipher reopen, Keystore unwrap and encrypted image readback.
- Gate remains open for physical-device migration/recovery, backup/restore and hardware Keystore invalidation. Do not mark Integrated or Verified from emulator CI.

### P0-B — model-powered Core chat and identity

- Core contracts/history/memory/provider routing remain in the open #116–#132 stack; canonical identity and Android projection are in Draft PR #145. Draft PR #121 now has an authenticated turn API and per-user rate limiter at HEAD `4456fc58f86781461f5e7a7b93763577a20a29d6`; exact-head Backend CI #46282105699 passed (64 passed, 1 warning). Its service remains injection-only: without a configured `lila_core_service`, the endpoint returns 503. Do not mark production model-powered chat ready from this API boundary or FakeModelAdapter tests.
- Current #145 HEAD `065d2cdb79686d30e201d7d26000cb622754b253`: Backend CI run #46254913849 PASS (325 passed, 2 skipped, 1 warning); Android CI run #46254913865 PASS (7/7).
- Server Core owns the immutable `lila.primary` snapshot, SHA-256 revision and provider-neutral prompt. ContextAssembler validates identity before owner-scoped history/memory; provider connection test fails closed before registry access/egress.
- Android exposes HttpLilaIdentityRepository over the existing authenticated catalog transport, requires agent_id/identity_revision on normal and completed idempotent replay, and persists each assistant message's identity revision in encrypted Room (schema 6→7). Core durable history stores identity revision (SQLite schema 7→8).
- Server-owned `identity_provenance` distinguishes canonical responses from historical legacy responses without rewriting encrypted cached payloads or inventing a revision.
- Live API 33 E2E verified the same identity revision across Ollama, llama.cpp and explicit fallback, remote history, Room persistence and independent encrypted database reopen. GalaxyHome now exposes a read-only Core identity screen; two Compose tests cover rendering and fail-closed error/redaction/retry. Physical-device acceptance remains open.

### P0-C — providers and model routing

- Backend provider registry and routing: #129; Android provider settings and per-conversation selection: #130.
- Live authenticated E2E on #145 HEAD `065d2cdb79686d30e201d7d26000cb622754b253` (Backend CI run #46254913849 and Android CI run #46254913865 PASS) exercised native Ollama and llama.cpp OpenAI-compatible discovery/chat, including explicit fallback and provider disclosure.
- LM Studio uses the shared generic OpenAI-compatible adapter; tests cover local runtime discovery/chat contracts. The Windows live harness exists, but no live run on the user's Windows machine or live cloud-provider acceptance is claimed.

### P1 — image generation in active conversation

- #132 provides ComfyUI runtime, durable request/job records, Room/SQLCipher metadata, encrypted media and same-conversation UI.
- Android CI run #46254913865 on #145 HEAD passed the live API 33 Android/Core/ComfyUI v0.46.0 CPU E2E. The same conversation received a deterministic EmptyImage → SaveImage job at 64×64.
- The live test verified job/result history, PNG signature/dimensions/SHA-256, SQLCipher integrity/WAL, independent database reopen and AES-GCM media readback.
- Backend CI run #46254913849 passed targeted regression coverage for queued-only cancellation, ambiguous submission non-retry, duplicate idempotency, service-restart recovery and encrypted result history.
- This is not SDXL inference or GPU verification. Gate: execute the existing `lila.sdxl.v1` workflow with a real checkpoint on the user's RTX 5060 Ti and validate the full display/history flow on a physical Android device.

## Agentic Runtime

- #143 architecture is approved for staged implementation; issue #144 tracks it.
- First prerequisite phase explicitly audits P0-A/P0-B/P0-C and storage guarantees.
- No unrestricted shell or external runtime permission is part of the first MVP.

## Rule

Never advance a feature status just because a branch contains source code. Distinguish implemented, exact-head tested, integrated, and verified in the target environment.


## Live branch synchronization — 2026-11-29 17:58 MSK

- PR #116 is OPEN / Draft at `48bf3daab5a7607cded35b0bd16f7c7fa576af72`, 14 ahead / 0 behind main; exact-head Android CI #46265042683 passed 3/3 jobs.
- PR #118 is OPEN / Draft at `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`, 6 ahead / 0 behind #116; exact-head Lila Core Backend CI #46270245081 passed.
- PR #119 is OPEN / Draft at `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`, 8 ahead / 0 behind #118; exact-head Backend CI #46275718155 passed (47 passed, 1 warning).
- PR #121 is the immediate downstream dependency and is currently 6 ahead / 6 behind the new #119 base. It is not synchronized or exact-head revalidated in this run.
- These are Draft-branch implementation/test states only. Nothing is integrated into main or verified on a physical Android/Windows target by this synchronization.

## Live branch synchronization — 2026-11-29 19:03 MSK

- PR #121 is OPEN / Draft at `4456fc58f86781461f5e7a7b93763577a20a29d6`, **7 ahead / 0 behind** current #119 HEAD `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`; exact-head Backend CI #46282105699 PASS (64 passed, 1 warning).
- The #121 endpoint remains a fail-closed authenticated API slice with an optional injected Core service; the production composition root is still a P0-B blocker.
- PR #125 is **5 ahead / 7 behind** new #121 and has one overlapping changed path, `backend/tests/test_lila_core_api.py`; its append-turn/persistence fixture additions require an additive merge. No #125 branch change is claimed.
- PR #146 prior HEAD `e368152fae3857f64570c488a16fd8c94b1a06ce` passed Android CI #46275870423 **3/3 jobs** after a failed-job-only retry; the Robolectric artifact-fetch signature was transient on that exact SHA. A new Knowledge Base commit requires new exact-head CI.
- All work remains OPEN / Draft. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`; no physical-device, Windows-user or production verification is inferred.


## Live branch synchronization — 2026-11-29 20:07 MSK

- PR #125 durable history/memory: HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525`, 6 ahead / 0 behind current #121; exact-head Backend CI #46287711285 PASS (79 passed, 1 warning).
- The synchronized tree preserves the #121 JWT-derived owner boundary, per-user rate limiter and sanitized API behavior, plus #125's atomic encrypted turn persistence and owner-scoped memory adapter. The API fixture retains both sides' regression coverage.
- PR #126 is 38 ahead / 8 behind the new #125 HEAD. Its model-composition slice remains Draft and needs forward synchronization plus new exact-head CI.
- P0-B is not integrated into main. #121 alone remains injection-only and returns 503 when no Core service is supplied. The separate #145 downstream stack has successful model/provider/image E2E in CI, but its ancestry has not yet received this latest #125 synchronization.
- No Agentic Runtime Phase 1 code was started. Physical Android, user-Windows LM Studio/cloud and SDXL GPU acceptance remain external gates.


## Live status refresh — 2026-11-29 — OpenAI-compatible Core composition

### P0-B — authenticated model-powered Core chat

- PR #125 HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525` is synchronized with #121 (6 ahead / 0 behind); exact-head Backend CI #46287711285 passed (79 passed, 1 warning).
- PR #126 has been forward-synchronized onto that current #125 base at HEAD `f5e9e2a5981308d708ca1b94d0da45a5a4c29109` (39 ahead / 0 behind). Exact-head Backend CI #46293330272 passed: **129 passed, 1 warning**, including Compose validation, backend image build and persistent named-volume recreation.
- #126 implements the HTTPX OpenAI-compatible adapter, authenticated FastAPI composition, encrypted SQLite history/memory, idempotent response replay, provider/model metadata and fail-closed configuration. It is Implemented + Tested in Draft only.
- P0-B is still **not accepted**: no live configured provider request was performed on the synchronized #126 HEAD, Galaxy Android chat remains in child PR #127, and the canonical `lila.primary` identity envelope from #145 has not yet been propagated through this chain. Pending idempotency reservations after ambiguous provider/process failure still require recovery/reconciliation design.

### P0-C — provider catalog and local runtimes

- #128 discovery, #129 encrypted provider registry and #130 Android provider/settings remain separate Draft slices based on the older #126 head. They have not been synchronized to `f5e9e2a`.
- Do not claim LM Studio/Ollama/llama.cpp live acceptance on the newly synchronized chain until the adapter/runtime E2E is rerun on its exact HEAD.

### P1 — ComfyUI same-conversation generation

- #132 remains a separate downstream Draft branch. Existing ComfyUI CPU lifecycle evidence is not SDXL/GPU inference and does not validate the new #126 ancestry.
- Real RTX 5060 Ti SDXL inference and Windows user-machine validation remain open.

### Integration / target verification

- Nothing from #125/#126 has been merged into main. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`.
- No physical Android, user-Windows LM Studio, production deployment, or Desktop executable verification is claimed.
- Agentic Runtime Phase 1 remains blocked by the remaining P0-B/P0-C/P1 acceptance gates.


## Live sync refresh — 2026-11-29 23:00 MSK

### P0-B — authenticated chat and canonical identity

- PR #126 HEAD `f5e9e2a5981308d708ca1b94d0da45a5a4c29109` has exact-head Backend CI #46293330272 PASS (129 passed, 1 warning).
- PR #127 HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f` is 28 ahead / 0 behind current #126. Exact-head push and PR Android CI runs #46298135533 and #46298140866 both passed 3/3 jobs; backend 129 passed, Android unit tests and debug APK build/upload passed. No live Supabase session/provider request or physical-device validation was performed.
- Canonical identity implementation remains in #145 HEAD `065d2cdb79686d30e201d7d26000cb622754b253` with exact Backend/Android CI PASS, but that branch is downstream of #132 and still inherits the old #128 ancestry. Propagate the refreshed provider stack and rerun the identity E2E before treating it as validated on the current root.

### P0-C — discovery, registry and model routing

- PR #128 HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63` is 4 ahead / 0 behind current #126. Exact-head Backend CI #46303867073 passed: Compose validation, backend image build, named-volume recreation and 145 passed / 1 warning.
- #128 proves only the bounded authenticated `/models` discovery contract through HTTPX MockTransport. It does not prove a live runtime, chat completion, user-managed provider CRUD, model selection or fallback.
- PR #129 HEAD `0cc2276b80eb1b51589b6c1b3340db938b0b778f` is now 57 ahead / 10 behind #128; its old exact-head run #45087112853 does not validate the updated parent. Provider registry/egress synchronization is the next P0-C blocker.

### Downstream stack

- #130 remains 79/0 over #129 (Android CI #46245391089 PASS, 5/5); #132 remains 163/0 over #130 (Android CI #46250020532 PASS, 7/7); #145 remains 23/0 over #132 (Backend CI #46254913849 and Android CI #46254913865 PASS, 7/7). These are valid results for their own SHAs but do not validate the newly refreshed #128 ancestry.
- P0-A physical-device migration/recovery, backup/restore and hardware Keystore invalidation remain open. P1 SDXL GPU inference on RTX 5060 Ti remains open. Voice and Desktop remain behind the P0/P1 acceptance gates.
- Agentic Runtime Phase 1 remains gated. No changes to main, no merge, no deployment, no secret/permission change and no user-data operation occurred.


## P0-C live synchronization — 2026-11-30 00:04 MSK

- PR #129 is Implemented + exact-head Backend CI-tested in its OPEN / Draft branch at HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`, 58 ahead / 0 behind current #128. Exact-head CI #46309976608 passed **226 tests**, with one existing Starlette/AnyIO deprecation warning; Compose, image build, mounted-secret and named-volume checks passed.
- The tested slice includes encrypted owner-scoped provider catalog, encrypted per-conversation model selection, explicit provider selection (no silent fallback), DNS-pinned egress, cloud public-address checks, local loopback/explicit Docker host-gateway restrictions, no proxy/redirect, sanitized provider errors, and explicit handling of pre-send versus ambiguous failures.
- Tests include owner isolation, restart persistence, ciphertext tamper rejection, rate limiting, selection restoration, disabled/deleted provider behavior, idempotent replay, ambiguous outcome handling, a real loopback socket smoke and native Ollama adapter contracts. They do **not** establish a live LM Studio process, user Windows endpoint or cloud-provider acceptance.
- PR #130 is now 79 ahead / 11 behind #129 and is the next blocker. Its previous Android CI remains historical for its old ancestry. #132 and #145 are aligned with their immediate parents but must inherit the new #129 root and rerun exact-head Android/Backend E2E before their earlier identity/ComfyUI evidence can be reused.
- The older #145 Live API 33 E2E remains evidence for its prior SHA only; it is not acceptance of the refreshed ancestry. No P0/P1 status is promoted to Integrated or Verified. Agentic Runtime Phase 1 remains gated.
