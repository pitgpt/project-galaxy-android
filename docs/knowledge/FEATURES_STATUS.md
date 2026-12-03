## SQLite backup/restore publication cleanup hardening — 2026-12-02

- Implemented in Draft PR #147 code commit `53344d37a9110bea9fe9eacd8a16c5f5d2741680`; not merged.
- Removed `_unlink_if_same_file` and every pathname-based rollback of a published database/manifest/restore destination. A prior `lstat()` → `unlink()` sequence could delete a competing file swapped into the path between those operations.
- `_publish_file_no_replace` now fails with `LilaStorePublicationUncertainError` when post-link verification cannot establish the expected inode; it preserves the destination for inspection instead of attempting unsafe cleanup.
- Directory-fsync failure after successful publication raises the same explicit uncertainty error. Callers must inspect the destination before retrying.
- The backup manifest remains the commit marker. If the database link is published but a competing manifest prevents publication, the database-only artifact is intentionally left as an orphan; restore rejects it because no valid signed manifest is available. Automatic cleanup is deliberately not attempted.
- Added a parametrized backup/restore race regression that replaces the just-published destination before injected directory-fsync failure and proves no subsequent pathname lookup/unlink removes the replacement. Updated the competing-manifest regression to verify that the orphan is not restorable.
- Parent exact-head Backend CI [#46929745744](https://github.com/pitgpt/project-galaxy-android/actions/runs/46929745744) passed on parent SHA `da29d5a757d21470d0072518816f44e54306b97e` (420 passed, 4 skipped, 1 warning; authenticated Ollama, llama.cpp and LM Studio E2E). New code HEAD requires its own Backend CI; no new-head PASS is claimed.
- Android and Windows remain **DEFERRED / NOT TESTED**. Off-site backup, media/Redis recovery and production restore drill remain separate P0 operational gaps.

---

## Authenticated turn-provenance integrity — 2026-12-02

- Implemented in the existing Draft PR #147 code HEAD 063ebb08fbfabfdc9c8c59b7f83727cd8f3533a2; not merged.
- SQLite schema v11 adds a 32-byte turn_metadata_mac to each assistant message that has provider/model metadata. A domain-separated HMAC binds owner, conversation, assistant sequence, provider/model IDs, fallback source/reason and identity revision.
- The MAC is written atomically with the metadata row, verified before paginated history returns provenance, and included in the encrypted-record sweep used by backup and restore. A missing metadata row with a remaining message MAC, or metadata without its message MAC, fails closed.
- The v10→v11 migration backfills existing metadata rows once. It does not claim retrospective proof for pre-migration metadata; legacy values are authenticated as they exist at migration time.
- Four new regressions cover metadata tampering on history read, metadata-row deletion, v10 migration backfill and restore rejection after a test re-signs the outer backup manifest.
- The first implementation HEAD 01f38221… failed 22 regressions because verification was attached to the recent-context query rather than the provenance-returning history query, and two legacy migration fixtures still represented pre-v11 schemas incorrectly. The correction moved verification to the history page, repaired the v6/v7 fixtures and updated schema-version assertions.
- Exact-head Backend CI [#46916423884](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916423884) and [#46916416117](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916416117) both PASS on 063ebb08…: 420 passed, 4 skipped, 1 warning. Live authenticated production-composition E2E passed for Ollama, llama.cpp and LM Studio.
- Live cloud OpenAI-compatible acceptance, off-site backup/retention, media/Redis backup and a production restore drill remain open. SQLite backup tests do not imply those operational capabilities.
- **Android and Windows remain DEFERRED / NOT TESTED.** Core MVP is not declared ready.

---

## LM Studio headless provider E2E — resolve the imported local model key — 2026-12-02

- Implemented in the existing Draft PR #147 branch `feature/lila-memory-consolidation-review-api`; no second Core or provider adapter is introduced.
- Exact-head Backend CI [#46873078540](https://github.com/pitgpt/project-galaxy-android/actions/runs/46873078540) failed on prior HEAD `1bec48fcbe8ab10b9fa70ab4f31ffae67da9b8c9`. The pinned GGUF download, SHA-256 verification and `lms import --user-repo ... --copy --yes` succeeded, but `lms load` received the repository slug instead of the downloaded model key. LM Studio displayed the actual local key `qwen2.5-0.5b-instruct` and opened an interactive prompt; the E2E step was skipped.
- The workflow now runs `lms ls --json`, resolves the single LLM whose path exactly matches the pinned repository and GGUF file, and passes its `modelKey` to `lms load`. The stable API alias remains `qwen2.5-0.5b-lmstudio`; server binding remains loopback-only.
- Added `backend/scripts/resolve_lmstudio_model_key.py` and six focused regressions in `backend/tests/test_resolve_lmstudio_model_key.py`. The resolver fails closed on missing/ambiguous matches and never guesses a model.
- The backend regression suite and live Ollama/llama.cpp E2E passed on the failed predecessor HEAD. The corrected exact-head Backend CI must still prove LM Studio model loading, `/v1/models`, authenticated chat, restart persistence and owner isolation.
- **Android and Windows remain DEFERRED / NOT TESTED** by explicit user decision.

# Features Status

# Features Status



## Live Compose E2E correction — 2026-12-02

- **Implemented in Draft PR #145** at HEAD `069da4e14dd9adac9a4900c92e6697eaa50527e3`; not merged. Live compare: **66/0** over #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`.
- Exact-head Android CI [#46792389928](https://github.com/pitgpt/project-galaxy-android/actions/runs/46792389928) on superseded HEAD `967a06a8566067e0629df879c8ce32ed6b9a83e9` failed in the live API 33 E2E because its `finally` block called `composeRule.setContent { }` a second time. The exact runtime exception was `Cannot call setContent twice per test!`; backend CI #46792389817 passed (387 passed, 2 skipped, 1 existing warning).
- Commit [`069da4e`](https://github.com/pitgpt/project-galaxy-android/commit/069da4e14dd9adac9a4900c92e6697eaa50527e3) retains one Compose root and unmounts the memory screen by toggling the existing visibility state in `finally`. No second `setContent` call remains in the live memory scenario.
- The existing `explicitBatchSurvivesScreenRecreationWithoutAnAutomaticSecondBatch` instrumentation test now also exercises the same state-based unmount cleanup. The live test still verifies GET-only entry, one explicit batch POST, durable COMPLETE state, screen recreation without a second POST, and semantic retrieval.
- New exact-head Android CI [#46808059861](https://github.com/pitgpt/project-galaxy-android/actions/runs/46808059861) and Backend CI [#46808059947](https://github.com/pitgpt/project-galaxy-android/actions/runs/46808059947) are IN PROGRESS at the latest poll. No new-head PASS is claimed.
- PR #145 remains OPEN / Draft; no live memory-screen acceptance, physical Android verification or user-Windows verification is claimed until the new exact-head jobs pass.

## Isolated memory backfill API/control quota — 2026-12-01

- **Implemented in Draft PR #145** at HEAD `a55b7643a170f562751f87d1e3be7cc5a971b0c6`; not merged. The current commit requires fresh exact-head Backend and Android CI.
- GET and POST `/v1/lila/memory/vector-backfill` now use an independent owner-keyed API/control limiter: 30 requests/minute and 1,440/day. Production Redis namespace: `galaxy:lila:memory-backfill-api`.
- Backfill status/control no longer consumes the ordinary model-turn limiter. POST also retains the distinct provider-egress budget of 1 batch/minute and 32/day (``galaxy:lila:memory-backfill`); busy/complete responses consume API budget but not embedding-batch budget.
- Added regressions proving chat-quota exhaustion does not block status or batch control, API and provider budgets are separate, and limiter internals are redacted.
- The previous exact HEAD `bc462bc4` passed Backend CI #46731830171 and Android CI #46731830190 (7/7). Do not transfer that evidence to `a55b7643`.
- The Android progress UI is implemented in the newer HEAD aad7485a; no automatic worker, production backfill, merge, physical-device verification or user-Windows verification is claimed.

## Durable semantic-memory backfill — 2026-12-01

- **Implemented in Draft PR #145** at HEAD `54d36206b31770c559c0a6644e505eae3c62e23a`; not merged.
- SQLite schema v10 now persists owner/profile-scoped HMAC checkpoints and expiring keyed leases. Explicit `SemanticMemorySearch.backfill_once` processes at most 16 records per call and resumes after store/process restart.
- Memory save/correction/deletion resets the checkpoint; stale in-flight claims cannot advance. Superseded records are skipped without stalling pagination.
- Backend exact-head CI [#46718605659](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718605659) **PASS**: 375 passed, 2 skipped, 1 existing warning. Android exact-head CI [#46718606156](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718606156) remains **IN PROGRESS**; four of six jobs have passed, instrumentation and live Android/Core E2E remain active.
- The backfill is explicit and bounded; it is not yet scheduled or exposed as a user API. The tests use a fake embedding adapter; no real-provider bulk backfill is claimed.

**Срез:** 2026-12-01 21:04 MSK. Для обновления статуса см. [DEVELOPMENT_GUIDE.md](DEVELOPMENT_GUIDE.md).

## Latest bounded keyset historical semantic retrieval — 2026-12-01

- PR #145 HEAD 13846aee6f3bf8f9dfc1f73cf63ede68632f5d74, OPEN / Draft, **50/0** over current #132 HEAD f0fb9f74a7cc64759e54190c272946d3ad795e21; merge base equals #132 HEAD.
- Adds typed, redacted MemoryVectorCursor and immutable IndexedMemoryCandidatePage to the existing memory contracts. SQLite uses keyset pagination over (updated_at_ms DESC, memory_key ASC), a limit+1 sentinel, and an HMAC scope key bound to the authenticated owner plus exact embedding profile.
- SemanticMemorySearch reads at most **3 pages × 128 = 384** already-indexed historical candidates per query, validates cursor progression and duplicate IDs, then ranks them with the existing recent 31-record window. It does not issue extra embedding calls for cached historical vectors.
- Regression tests cover second-page retrieval, non-advancing cursors, SQLite page boundaries without duplicates, cross-owner cursor rejection and cross-model-profile cursor rejection.
- Exact-head Backend CI [#46710079174](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079174) **PASS** (371 passed, 2 skipped, 1 existing warning). Exact-head Android CI [#46710079171](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079171) remains **IN PROGRESS**; four of six jobs have passed, instrumentation and full live Android/Core E2E remain running.
- This is a bounded 384-candidate scan, not exhaustive history traversal. Old unindexed records are not automatically embedded; durable backfill/checkpointing and consolidation remain open. No plaintext FTS5, merge, main change, physical-device verification or user-Windows verification is claimed.

## Latest exact-head refresh — 2026-12-01 08:03 MSK

- PR #145 is OPEN / Draft at HEAD `74c939c72a5f4aa731c066724058dd83bef50917`, 29 ahead / 0 behind current #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`.
- Backend CI [#46573431893](https://github.com/pitgpt/project-galaxy-android/actions/runs/46573431893) passed 1/1; Android CI [#46573431636](https://github.com/pitgpt/project-galaxy-android/actions/runs/46573431636) passed 7/7. Android workflow duration was 29m52s and Live Android/Core E2E was 27m55s; neither crossed the 30-minute delay threshold.
- P0-B reliability: Android reconciles a post-send HTTP 429 through the same idempotency key; Core's owner-scoped status GET uses its own per-user rate limiter and Redis namespace `galaxy:lila:turn-status`, so turn quota exhaustion does not block retrieval of a completed response. The status route remains rate-limited; ambiguous/pending outcomes are not retried.
- Active branch ancestry is live-verified: #125→#121 6/0; #126→#125 39/0; #128→#126 4/0; #129→#128 58/0; #130→#129 80/0; #132→#130 164/0; #145→#132 29/0; #146→main 48/0.
- The remaining gates are target-environment acceptance, not a claim of integration: physical Android SQLCipher/Keystore/backup restore; live LM Studio and cloud-provider execution on Windows; SDXL GPU inference on RTX 5060 Ti. No Desktop executable exists. No PR was merged and `main` is unchanged.

## Текущий выбор Android chat integration — 2026-12-01

PR #130 — каноническая Android chat/provider ветка активной цепочки #129→#130→#132→#145. PR #127 остаётся параллельной OPEN/Draft веткой и не должен автоматически сливаться или стековаться в #130: live compare показывает 116 ahead / 2 behind, а общие исходники/тесты в #130 содержат более позднюю provider/storage и pending-turn reconciliation реализацию. Два #127-only commits отдельно проверены: CI branch-filter change и merge commit; обе архитектурные заметки byte-identical на #130, уникального Kotlin/backend product code в net delta нет. Результат зафиксирован в issue #144 comments [#7297075835](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297075835) и [#7297149159](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297149159). Это выбор ветки для дальнейшей интеграции, а не merge/close PR.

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
| Lila Core contracts | Отсутствуют в main baseline | Foundation #116; parallel chat #127; canonical Android chat/provider stack #130 | Полный authenticated turn flow и target-device acceptance |
| Context / history / memory | Main has baseline local records only | Draft #145: typed episodic/semantic/identity/procedural metadata, provenance/confidence/validity/links, HMAC lexical + encrypted semantic retrieval, durable bounded backfill and review-only consolidation proposals | Exact-head Android CI; review/approval API and UI; exhaustive backfill, retention/export/delete and consolidation acceptance |
| Provider registry / model routing | В main отсутствует Core provider catalog | Draft #129 HEAD `080eddbe...` (Backend CI #46309976608 PASS, 226 tests), #130 HEAD `8867113c...` (Android CI #46314989108/#46314995483 PASS 5/5 each) | Live Ollama + llama.cpp E2E passes; live LM Studio on user Windows and cloud endpoint remain open |
| Canonical Lila identity | В main нет серверного snapshot | Draft #145 HEAD `aad7485a...`; identity implementation remains in the same branch; current HEAD exact CI pending | Current HEAD CI; physical Android acceptance |
| ComfyUI image generation | В main отсутствует end-to-end feature | Draft #132 HEAD `f0fb9f74...`; downstream #145 HEAD `aad7485a...` retains same-conversation ComfyUI path | Current #145 exact-head Live Android/Core E2E; SDXL GPU on RTX 5060 Ti and physical Android remain open |
| Agentic Runtime | В main отсутствует | Approved design and staged plan in #143 / issue #144 | Не начинать execution implementation до P0-A/B/C и P1 prerequisites |
| Lila Desktop | В main отсутствует | Draft #117 documentation/foundation only; no separate `pitgpt` Desktop repository found in current repository search | Separate Windows executable and overlay proof-of-concept after Core MVP; no Desktop product code added |
| Personality evolution / integrity monitor | Исследовательское направление описано в PR #116 research doc | Концептуальная гипотеза, не функция | Разработать testable functional self-model and audit model only after Core identity/memory |

## Подробные блокеры

### P0-A — secure local data

- Main: Room schema v2 без SQLCipher.
- Draft stack #130/#132/#145: SQLCipher, Android Keystore database key, WAL, fail-closed missing-key handling, plaintext migration/recovery, backup exclusions and AES-GCM media.
- Previous #145 HEAD `1bb09b30...` passed Android CI [#46678230178](https://github.com/pitgpt/project-galaxy-android/actions/runs/46678230178) 7/7, including instrumentation and Live Android/Core E2E. Current HEAD `94150b4...` requires fresh exact-head CI.
- Gate remains open for physical-device migration/recovery, backup/restore, hardware Keystore invalidation and power-loss acceptance. Emulator CI does not close these gates.

### P0-B — model-powered Core chat and identity

- Current #145 HEAD is `94150b4b897a34cfd3ec93fc694293f3610c1dc9`; exact-head Backend/Android CI has not yet been observed. Previous HEAD `1bb09b3` passed Backend/Android CI.

- Previous #145 HEAD `1bb09b30fe83d9f7bde9fcb91be4e4cb92be59bd`:
- Core owns the immutable `lila.primary` snapshot, SHA-256 revision, authenticated identity endpoint and provider-neutral prompt envelope. Context assembly validates identity before owner-scoped history/memory. Android uses the authenticated identity repository and persists the revision in encrypted Room.
- Live API 33 E2E exercised authenticated turns through native Ollama and OpenAI-compatible llama.cpp, explicit fallback disclosure, identity revision across remote history/Room and independent SQLCipher reopen, plus same-conversation ComfyUI CPU history.
- Idempotency status exposes `pending` and `outcome_unknown`; an ambiguous reservation remains locked to prevent duplicate billable generation. Android displays the unresolved outcome and does not silently retry. Automated resolution of an ambiguous provider outcome is not implemented.
- Physical-device acceptance remains open; PR #145 is OPEN / Draft and not integrated into main.

### P0-C — providers and model routing

- Backend encrypted provider registry, DNS-pinned egress and model routing: #129 HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`; exact-head Backend CI #46309976608 PASS (226 tests, 1 existing deprecation warning).
- Android provider settings, connection probe/test and per-conversation model selection: #130 HEAD `8867113c754c9b02187e56339608a66206ac832c`; exact-head Android CI #46314989108 and #46314995483 PASS (5/5 jobs each).
- Live API 33 E2E on #145 verified native Ollama and OpenAI-compatible llama.cpp, explicit fallback disclosure and history persistence. LM Studio has shared OpenAI-compatible adapter/profile contract tests, but no live process on the user's Windows machine; no live cloud-provider endpoint is verified.

### P1 — image generation in active conversation

- #132 provides ComfyUI runtime, durable request/job records, Room/SQLCipher metadata, encrypted media and same-conversation UI.
- Exact-head Android CI #46320982330 passed 7/7 on #132 HEAD `f0fb9f74...`; previous #145 HEAD `1bb09b3...` also passed Android CI #46678230178 7/7, including authenticated ComfyUI CPU lifecycle and live Android/Core E2E. Current #145 HEAD `94150b4...` requires fresh exact-head E2E.
- The deterministic EmptyImage→SaveImage CPU path verifies job/result history, PNG metadata, encrypted media and independent database reopen. It does not prove SDXL inference or GPU performance.
- Physical Android image acceptance and SDXL inference on RTX 5060 Ti remain open.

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


## Live branch synchronization — 2026-11-30 04:03 MSK

- #130 HEAD `8867113c754c9b02187e56339608a66206ac832c`: exact-head Android runs #46314989108 and #46314995483 PASS 5/5 each; 80 ahead / 0 behind #129.
- #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`: exact-head Android CI #46320982330 PASS 7/7; 164 ahead / 0 behind #130.
- #145 HEAD `74c939c72a5f4aa731c066724058dd83bef50917`: Backend CI #46573431893 PASS; Android CI #46573431636 PASS 7/7; 24 ahead / 0 behind #132. Android run duration 22m31s, below the 30-minute threshold.
- #146 current HEAD `28aec0e7c75ab6fec684b175538eea237aa60cc2`: exact-head Android CI #46310601661 PASS 3/3; 38 ahead / 0 behind main.
- All active product branches remain OPEN / Draft. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`. No merge or integration into main is claimed. Agentic Runtime Phase 1 remains gated behind P0/P1 acceptance.
## Isolated memory backfill API/control quota — 2026-12-01

- **Implemented in Draft PR #145** at HEAD `a55b7643a170f562751f87d1e3be7cc5a971b0c6`; not merged. The current commit requires fresh exact-head Backend and Android CI.
- GET and POST `/v1/lila/memory/vector-backfill` now use an independent owner-keyed API/control limiter: 30 requests/minute and 1,440/day. Production Redis namespace: `galaxy:lila:memory-backfill-api`.
- Backfill status/control no longer consumes the ordinary model-turn limiter. POST also retains the distinct provider-egress budget of 1 batch/minute and 32/day (``galaxy:lila:memory-backfill`); busy/complete responses consume API budget but not embedding-batch budget.
- Added regressions proving chat-quota exhaustion does not block status or batch control, API and provider budgets are separate, and limiter internals are redacted.
- The previous exact HEAD `bc462bc4` passed Backend CI #46731830171 and Android CI #46731830190 (7/7). Do not transfer that evidence to `a55b7643`.
- The Android progress UI is implemented in the newer HEAD aad7485a; no automatic worker, production backfill, merge, physical-device verification or user-Windows verification is claimed.

## Durable semantic-memory backfill — 2026-12-01

- **Implemented in Draft PR #145** at HEAD `54d36206b31770c559c0a6644e505eae3c62e23a`; not merged.
- SQLite schema v10 now persists owner/profile-scoped HMAC checkpoints and expiring keyed leases. Explicit `SemanticMemorySearch.backfill_once` processes at most 16 records per call and resumes after store/process restart.
- Memory save/correction/deletion resets the checkpoint; stale in-flight claims cannot advance. Superseded records are skipped without stalling pagination.
- Backend exact-head CI [#46718605659](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718605659) **PASS**: 375 passed, 2 skipped, 1 existing warning. Android exact-head CI [#46718606156](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718606156) remains **IN PROGRESS**; four of six jobs have passed, instrumentation and live Android/Core E2E remain active.
- The backfill is explicit and bounded; it is not yet scheduled or exposed as a user API. The tests use a fake embedding adapter; no real-provider bulk backfill is claimed.

**Срез:** 2026-12-01 21:04 MSK. Для обновления статуса см. [DEVELOPMENT_GUIDE.md](DEVELOPMENT_GUIDE.md).

## Latest bounded keyset historical semantic retrieval — 2026-12-01

- PR #145 HEAD 13846aee6f3bf8f9dfc1f73cf63ede68632f5d74, OPEN / Draft, **50/0** over current #132 HEAD f0fb9f74a7cc64759e54190c272946d3ad795e21; merge base equals #132 HEAD.
- Adds typed, redacted MemoryVectorCursor and immutable IndexedMemoryCandidatePage to the existing memory contracts. SQLite uses keyset pagination over (updated_at_ms DESC, memory_key ASC), a limit+1 sentinel, and an HMAC scope key bound to the authenticated owner plus exact embedding profile.
- SemanticMemorySearch reads at most **3 pages × 128 = 384** already-indexed historical candidates per query, validates cursor progression and duplicate IDs, then ranks them with the existing recent 31-record window. It does not issue extra embedding calls for cached historical vectors.
- Regression tests cover second-page retrieval, non-advancing cursors, SQLite page boundaries without duplicates, cross-owner cursor rejection and cross-model-profile cursor rejection.
- Exact-head Backend CI [#46710079174](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079174) **PASS** (371 passed, 2 skipped, 1 existing warning). Exact-head Android CI [#46710079171](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079171) remains **IN PROGRESS**; four of six jobs have passed, instrumentation and full live Android/Core E2E remain running.
- This is a bounded 384-candidate scan, not exhaustive history traversal. Old unindexed records are not automatically embedded; durable backfill/checkpointing and consolidation remain open. No plaintext FTS5, merge, main change, physical-device verification or user-Windows verification is claimed.

## Latest exact-head refresh — 2026-12-01 08:03 MSK

- PR #145 is OPEN / Draft at HEAD `74c939c72a5f4aa731c066724058dd83bef50917`, 29 ahead / 0 behind current #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`.
- Backend CI [#46573431893](https://github.com/pitgpt/project-galaxy-android/actions/runs/46573431893) passed 1/1; Android CI [#46573431636](https://github.com/pitgpt/project-galaxy-android/actions/runs/46573431636) passed 7/7. Android workflow duration was 29m52s and Live Android/Core E2E was 27m55s; neither crossed the 30-minute delay threshold.
- P0-B reliability: Android reconciles a post-send HTTP 429 through the same idempotency key; Core's owner-scoped status GET uses its own per-user rate limiter and Redis namespace `galaxy:lila:turn-status`, so turn quota exhaustion does not block retrieval of a completed response. The status route remains rate-limited; ambiguous/pending outcomes are not retried.
- Active branch ancestry is live-verified: #125→#121 6/0; #126→#125 39/0; #128→#126 4/0; #129→#128 58/0; #130→#129 80/0; #132→#130 164/0; #145→#132 29/0; #146→main 48/0.
- The remaining gates are target-environment acceptance, not a claim of integration: physical Android SQLCipher/Keystore/backup restore; live LM Studio and cloud-provider execution on Windows; SDXL GPU inference on RTX 5060 Ti. No Desktop executable exists. No PR was merged and `main` is unchanged.

## Текущий выбор Android chat integration — 2026-12-01

PR #130 — каноническая Android chat/provider ветка активной цепочки #129→#130→#132→#145. PR #127 остаётся параллельной OPEN/Draft веткой и не должен автоматически сливаться или стековаться в #130: live compare показывает 116 ahead / 2 behind, а общие исходники/тесты в #130 содержат более позднюю provider/storage и pending-turn reconciliation реализацию. Два #127-only commits отдельно проверены: CI branch-filter change и merge commit; обе архитектурные заметки byte-identical на #130, уникального Kotlin/backend product code в net delta нет. Результат зафиксирован в issue #144 comments [#7297075835](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297075835) и [#7297149159](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297149159). Это выбор ветки для дальнейшей интеграции, а не merge/close PR.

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
| Lila Core contracts | Отсутствуют в main baseline | Foundation #116; parallel chat #127; canonical Android chat/provider stack #130 | Полный authenticated turn flow и target-device acceptance |
| Context / history / memory | Main has baseline local records only | Draft #145: typed episodic/semantic/identity/procedural metadata, provenance/confidence/validity/links, HMAC lexical + encrypted semantic retrieval, durable bounded backfill and review-only consolidation proposals | Exact-head Android CI; review/approval API and UI; exhaustive backfill, retention/export/delete and consolidation acceptance |
| Provider registry / model routing | В main отсутствует Core provider catalog | Draft #129 HEAD `080eddbe...` (Backend CI #46309976608 PASS, 226 tests), #130 HEAD `8867113c...` (Android CI #46314989108/#46314995483 PASS 5/5 each) | Live Ollama + llama.cpp E2E passes; live LM Studio on user Windows and cloud endpoint remain open |
| Canonical Lila identity | В main нет серверного snapshot | Draft #145 HEAD `aad7485a...`; identity implementation remains in the same branch; current HEAD exact CI pending | Current HEAD CI; physical Android acceptance |
| ComfyUI image generation | В main отсутствует end-to-end feature | Draft #132 HEAD `f0fb9f74...`; downstream #145 HEAD `aad7485a...` retains same-conversation ComfyUI path | Current #145 exact-head Live Android/Core E2E; SDXL GPU on RTX 5060 Ti and physical Android remain open |
| Agentic Runtime | В main отсутствует | Approved design and staged plan in #143 / issue #144 | Не начинать execution implementation до P0-A/B/C и P1 prerequisites |
| Lila Desktop | В main отсутствует | Draft #117 documentation/foundation only; no separate `pitgpt` Desktop repository found in current repository search | Separate Windows executable and overlay proof-of-concept after Core MVP; no Desktop product code added |
| Personality evolution / integrity monitor | Исследовательское направление описано в PR #116 research doc | Концептуальная гипотеза, не функция | Разработать testable functional self-model and audit model only after Core identity/memory |

## Подробные блокеры

### P0-A — secure local data

- Main: Room schema v2 без SQLCipher.
- Draft stack #130/#132/#145: SQLCipher, Android Keystore database key, WAL, fail-closed missing-key handling, plaintext migration/recovery, backup exclusions and AES-GCM media.
- Previous #145 HEAD `1bb09b30...` passed Android CI [#46678230178](https://github.com/pitgpt/project-galaxy-android/actions/runs/46678230178) 7/7, including instrumentation and Live Android/Core E2E. Current HEAD `94150b4...` requires fresh exact-head CI.
- Gate remains open for physical-device migration/recovery, backup/restore, hardware Keystore invalidation and power-loss acceptance. Emulator CI does not close these gates.

### P0-B — model-powered Core chat and identity

- Current #145 HEAD is `94150b4b897a34cfd3ec93fc694293f3610c1dc9`; exact-head Backend/Android CI has not yet been observed. Previous HEAD `1bb09b3` passed Backend/Android CI.

- Previous #145 HEAD `1bb09b30fe83d9f7bde9fcb91be4e4cb92be59bd`:
- Core owns the immutable `lila.primary` snapshot, SHA-256 revision, authenticated identity endpoint and provider-neutral prompt envelope. Context assembly validates identity before owner-scoped history/memory. Android uses the authenticated identity repository and persists the revision in encrypted Room.
- Live API 33 E2E exercised authenticated turns through native Ollama and OpenAI-compatible llama.cpp, explicit fallback disclosure, identity revision across remote history/Room and independent SQLCipher reopen, plus same-conversation ComfyUI CPU history.
- Idempotency status exposes `pending` and `outcome_unknown`; an ambiguous reservation remains locked to prevent duplicate billable generation. Android displays the unresolved outcome and does not silently retry. Automated resolution of an ambiguous provider outcome is not implemented.
- Physical-device acceptance remains open; PR #145 is OPEN / Draft and not integrated into main.

### P0-C — providers and model routing

- Backend encrypted provider registry, DNS-pinned egress and model routing: #129 HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`; exact-head Backend CI #46309976608 PASS (226 tests, 1 existing deprecation warning).
- Android provider settings, connection probe/test and per-conversation model selection: #130 HEAD `8867113c754c9b02187e56339608a66206ac832c`; exact-head Android CI #46314989108 and #46314995483 PASS (5/5 jobs each).
- Live API 33 E2E on #145 verified native Ollama and OpenAI-compatible llama.cpp, explicit fallback disclosure and history persistence. LM Studio has shared OpenAI-compatible adapter/profile contract tests, but no live process on the user's Windows machine; no live cloud-provider endpoint is verified.

### P1 — image generation in active conversation

- #132 provides ComfyUI runtime, durable request/job records, Room/SQLCipher metadata, encrypted media and same-conversation UI.
- Exact-head Android CI #46320982330 passed 7/7 on #132 HEAD `f0fb9f74...`; previous #145 HEAD `1bb09b3...` also passed Android CI #46678230178 7/7, including authenticated ComfyUI CPU lifecycle and live Android/Core E2E. Current #145 HEAD `94150b4...` requires fresh exact-head E2E.
- The deterministic EmptyImage→SaveImage CPU path verifies job/result history, PNG metadata, encrypted media and independent database reopen. It does not prove SDXL inference or GPU performance.
- Physical Android image acceptance and SDXL inference on RTX 5060 Ti remain open.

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


## Live branch synchronization — 2026-11-30 04:03 MSK

- #130 HEAD `8867113c754c9b02187e56339608a66206ac832c`: exact-head Android runs #46314989108 and #46314995483 PASS 5/5 each; 80 ahead / 0 behind #129.
- #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`: exact-head Android CI #46320982330 PASS 7/7; 164 ahead / 0 behind #130.
- #145 HEAD `74c939c72a5f4aa731c066724058dd83bef50917`: Backend CI #46573431893 PASS; Android CI #46573431636 PASS 7/7; 24 ahead / 0 behind #132. Android run duration 22m31s, below the 30-minute threshold.
- #146 current HEAD `28aec0e7c75ab6fec684b175538eea237aa60cc2`: exact-head Android CI #46310601661 PASS 3/3; 38 ahead / 0 behind main.
- All active product branches remain OPEN / Draft. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`. No merge or integration into main is claimed. Agentic Runtime Phase 1 remains gated behind P0/P1 acceptance.


## P0 durable Core database recovery — 2026-12-02

- Implemented in Draft PR #147: authenticated SQLite backup and restore on the existing SqliteLilaStore.
- Snapshot contract: online WAL-aware SQLite backup, self-contained DELETE-journal database, SHA-256 digest plus storage-key-derived HMAC manifest, private 0600 files, and atomic publication.
- Restore contract: verify manifest, digest, SQLite structural integrity, foreign keys, schema version and storage-key check; restore only to a new path and never overwrite active data.
- Backend regression coverage includes encrypted history/memory round-trip, owner isolation, WAL snapshot, tamper/wrong-key rejection and no-overwrite behavior.
- This does not yet provide scheduled backups, off-site retention, a production recovery drill, or image/media/Redis backup. Read acceptance from the latest exact-head Backend CI for #147; this section records implementation scope, not main integration. PR remains OPEN / Draft.



## P0 durable Core backup/restore — no-replace publication — 2026-12-02

- Implemented in the existing `SqliteLilaStore`: final database, manifest and restored database are published through same-directory hard links, not `os.replace` after a racy existence check.
- `os.link` provides atomic create-if-absent semantics. A target that appears after preflight is preserved and the operation fails with `FileExistsError`; unsupported hard-link filesystems fail closed.
- Rollback is inode-scoped so it removes only files published by the current operation. Temporary hard links are removed before directory fsync.
- Added three race-injection regressions covering backup database, backup manifest and restore destination. Exact-head Backend CI for the new commit is pending; prior successful SHA is not used as evidence for this change.
- This remains an operator recovery primitive for Core SQLite only; media, Redis, off-site retention and production restore drill are not covered. Android/Windows remain DEFERRED / NOT TESTED.


## Authenticated transcript completeness (SQLite schema v12)

**Implemented in Draft PR #147.** Conversation messages now form an HMAC-linked chain bound to owner, conversation, sequence, role, timestamp, nonce digest, ciphertext digest, and previous MAC. A separate authenticated conversation head binds message count, last sequence, and final MAC. History reads, normal/idempotent appends, backup verification, and restore verification fail closed on missing, reordered, truncated, or modified transcript rows. Schema v11 migrates by backfilling the chain without renumbering strictly increasing legacy sequence values.

Regression suite and authenticated Ollama E2E passed on the code slice; exact-head Backend CI is tracked separately in Actions. Android/Windows remain DEFERRED / NOT TESTED.

**Known limits:** whole-conversation deletion together with its seal, whole-database rollback, and memory-record deletion inventory are not detected by this per-conversation mechanism. Full-chain verification is linear in conversation length.


### Lila Core LM Studio provider CI — 2026-12-03

- **Implemented:** Backend CI now loads the verified imported GGUF from its exact LM Studio local file path; it retains the stable OpenAI-compatible API model identifier used by authenticated service E2E.
- **Backend/Core tested:** the previous run's regression suite, authenticated Ollama and llama.cpp E2E passed; LM Studio install/import/checksum passed, but its listing-based resolver step failed.
- **Exact-head CI:** pending on the repair workflow/docs commits; previous run #47124407443 is not valid for the new HEAD.
- **Integrated:** not merged; PR #147 remains OPEN / Draft.
- **Android / Windows:** DEFERRED / NOT TESTED by user instruction.
