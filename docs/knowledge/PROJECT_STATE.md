## Restore v11 migration follow-up — 2026-12-03 10:45 MSK

- Prior Backend CI run [#47059400048](https://github.com/pitgpt/project-galaxy-android/actions/runs/47059400048) failed on the legacy restore regression: the isolated v11 copy was migrated by the normal store initializer into WAL mode, then rejected by the restore validator which requires a self-contained DELETE-journal artifact.
- Code repair on the existing PR #147 branch: after synchronous v11→v12 migration, checkpoint the private copy, switch its journal mode back to DELETE, close the connection, and reject migration if WAL checkpoint or journal conversion fails. Check for remaining SQLite WAL/SHM sidecars before validating and publishing.
- Regression strengthened to assert schema v12, DELETE journal mode, authenticated conversation seal, preserved source backup/manifest, readable restored history, and temporary-copy cleanup.
- Code commit: `4b96b780df382c8090d72df99e41f4cf12a026e7`; test commit: `fbdfb914c0f8a3fd5157d695426d23f2b72cf5d4`.
- New exact-head Backend CI has been triggered by the code/test commits. No PASS is claimed until it completes.
- PR #147 remains OPEN / Draft; main/base unchanged. Android and Windows remain DEFERRED / NOT TESTED.

## Current live snapshot — 2026-12-03 08:18 MSK

**Latest completed Galaxy Dev Audit available in the repository:** #24 (2026-12-02 20:29–20:32 MSK). A newer completed audit entry was not found. Live refs and current Backend CI were rechecked separately.

- **main:** `76d826d78bb0fa081bbb6aec015d6b3c3087e97a`, unchanged.
- **PR #145:** OPEN / Draft, HEAD `571e19f814e35d606ab7698dc089a1aa55e3f398`.
- **PR #146:** OPEN / Draft, canonical Knowledge Base branch `docs/galaxy-knowledge-base`, HEAD `691c7021d89f1c7c5c44cc9b911821072cf8ec4d`; live compare with main 82 ahead / 1 behind; no branch sync performed.
- **PR #147:** OPEN / Draft, branch `feature/lila-memory-consolidation-review-api`, base #145. Current code+regression-test commit `f3293656d150264e0b1fff76b4394e65eb154bd5`; follow-up Knowledge Base commit `3f5b39b035104efbb7b30032acbe3885ebdebfd3`. Live compare to #145: 46 ahead / 0 behind, merge base equals #145 HEAD.
- **Security regression closed in code:** `load_recent_messages` previously checked the HMAC transcript chain and AEAD message ciphertext but did not authenticate joined turn-provenance metadata. It now fetches the metadata row and validates the message MAC, owner/conversation/sequence binding, provider/model, fallback fields and identity revision before returning recent history. A new regression tampers model metadata while preserving ciphertext and requires fail-closed `LilaStoreIntegrityError`.
- **Commits:** code `ac20e07a9d87e2e51623775a538e9850f4bf3fbd`; regression `f3293656d150264e0b1fff76b4394e65eb154bd5`; Knowledge Base `3f5b39b035104efbb7b30032acbe3885ebdebfd3`.
- **Backend CI:** run [#47041749781](https://github.com/pitgpt/project-galaxy-android/actions/runs/47041749781) started for regression-test commit `f3293656...` and was IN PROGRESS at this snapshot. No PASS is claimed. A workflow run for the final docs-only HEAD `3f5b39b...` was not present when checked; exact final-head backend acceptance remains pending.
- **P0 acceptance remains OPEN:** cloud OpenAI-compatible live acceptance, backup/restore compatibility and full-store anti-rollback/inventory protections remain unproven. Local Ollama, llama.cpp and LM Studio CI E2E evidence does not substitute for cloud endpoint acceptance or operational recovery.
- **Android and Windows:** DEFERRED / NOT TESTED by explicit user decision. No client build, instrumentation, emulator/device test, Windows self-test or Desktop validation was initiated or used as an acceptance gate.
- No PR merged; no main/base change, deployment, release, secret, permission or branch-protection change.

## Current Lila Core snapshot — 2026-12-03

- Active implementation: Draft PR #147, branch `feature/lila-memory-consolidation-review-api`.
- Transcript-integrity implementation commit: [`dc07dd4476b7`](https://github.com/pitgpt/project-galaxy-android/commit/dc07dd4476b7a91aec9ff1c5fa10682c395b90e2).
- SQLite schema is now v12. Each stored conversation has an HMAC-linked message chain in `lila_messages.integrity_mac` and an authenticated head in `lila_conversation_seals`.
- The chain binds owner key, conversation key, sequence, role, creation timestamp, nonce digest, ciphertext digest, and the preceding message MAC. The head binds message count, last sequence, and final MAC.
- History reads, normal turn append, idempotent turn completion, backup verification, and restore verification check the transcript chain. Schema v11 migration backfills the chain without renumbering legacy messages; legacy sequence values must remain strictly increasing.
- Regression suite on the current code HEAD passed; authenticated production-composition Ollama E2E passed. Exact-head Backend CI #46975672977 is still running its pinned llama.cpp build and then LM Studio E2E. Do not treat this as full CI PASS until the run completes.
- Scope limitation: this per-conversation seal detects row deletion/truncation/reordering while the seal remains, but cannot detect deletion of an entire conversation together with its seal or rollback of the whole database to an earlier valid snapshot. It also does not yet provide deletion inventory for memory records. Those require an external monotonic checkpoint or a separately authenticated store-wide inventory.
- Reads and appends currently verify the complete conversation chain (linear in conversation length); checkpointed segments are a future optimization.
- Android and Windows remain **DEFERRED / NOT TESTED** until explicit user authorization after Core MVP acceptance.

## Current live snapshot — 2026-12-02 21:02 MSK

**Latest completed Galaxy Dev Audit:** #24, completed 20:29:31–20:32:56 MSK. At its cutoff it listed 130 OPEN / Draft PRs, 130/130 exact-head workflow-level PASS, 0 current FAIL and 0 PENDING. Detailed job/step inspection for PR #147 covered 21/21 successful steps; the other 129 PRs reused earlier exact-head evidence and were not all re-inspected at step level. Mergeability was independently confirmed only for #147; 129 other mergeability values were NOT VERIFIED. The audit retained 30 stale BASE SHA values and did not synchronize branches.

- **main:** `76d826d78bb0fa081bbb6aec015d6b3c3087e97a`, unchanged.
- **PR #145:** OPEN / Draft, HEAD `571e19f814e35d606ab7698dc089a1aa55e3f398`; base PR #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`; live compare 74 ahead / 0 behind, merge base equals #132 HEAD.
- **PR #146:** OPEN / Draft, canonical Knowledge Base branch `docs/galaxy-knowledge-base`, HEAD `691c7021d89f1c7c5c44cc9b911821072cf8ec4d`; live compare with current main 82 ahead / 1 behind. Its metadata BASE SHA is stale; no branch synchronization was performed.
- **PR #147:** OPEN / Draft, branch `feature/lila-memory-consolidation-review-api`, base PR #145. Audit HEAD `da29d5a757d21470d0072518816f44e54306b97e`; live compare at that snapshot 22 ahead / 0 behind, merge base equals #145 HEAD. Current code follow-up commit: `53344d37a9110bea9fe9eacd8a16c5f5d2741680`.
- **Parent exact-head Backend CI:** [run #46929745744](https://github.com/pitgpt/project-galaxy-android/actions/runs/46929745744) PASS on `da29d5a757d21470d0072518816f44e54306b97e`; job `143634698525`, 21/21 steps PASS. Backend regression suite: 420 passed, 4 skipped, 1 warning. Authenticated production-composition E2E passed against real Ollama, pinned llama.cpp and LM Studio llmster.
- **Current code follow-up:** commit `53344d37a9110bea9fe9eacd8a16c5f5d2741680` removes pathname-based rollback deletion from SQLite backup/restore publication and adds race-injection regressions. No exact-head Backend CI run was visible for this new commit at the time of this documentation update; it is NOT VERIFIED until a run on the exact final PR HEAD completes.
- **P0 acceptance remains OPEN:** live cloud OpenAI-compatible provider acceptance, media/Redis backup, off-site retention and a production restore drill are not proven by local-provider E2E or SQLite unit tests.
- **Android and Windows:** DEFERRED / NOT TESTED by explicit user decision. No client build, instrumentation, emulator/device test, Windows self-test or Desktop validation was initiated or used as an acceptance gate.

The canonical Knowledge Base remains Draft PR #146. This branch carries the existing docs/knowledge paths for feature-local status; no second Core or separate documentation set was created. PRs remain OPEN / Draft; no merge, base change, deployment, release, permission or secret-setting change was made.

---

## Current live snapshot — 2026-12-02 18:24 MSK

**Latest completed Galaxy Dev Audit:** #23, completed 16:04:43–16:14:17 MSK. Its PR #147 snapshot predates the current Core commits and recorded the previous HEAD a1cd8d9… as pending. The retrieved audit text was truncated after its security-review section; the live PR/compare/workflow checks below were independently rechecked and supersede its older #147 status.

- **main:** 76d826d78bb0fa081bbb6aec015d6b3c3087e97a, unchanged.
- **PR #145:** OPEN / Draft, HEAD 571e19f814e35d606ab7698dc089a1aa55e3f398; live compare with #132 HEAD f0fb9f74a7cc64759e54190c272946d3ad795e21: **74 ahead / 0 behind**, merge base equals #132 HEAD.
- **PR #146:** OPEN / Draft, canonical Knowledge Base branch docs/galaxy-knowledge-base, HEAD 691c7021d89f1c7c5c44cc9b911821072cf8ec4d; live compare with current main: **82 ahead / 1 behind**. Its metadata BASE SHA is stale; live compare is authoritative.
- **PR #147:** OPEN / Draft, branch feature/lila-memory-consolidation-review-api, base #145 HEAD 571e19f814e35d606ab7698dc089a1aa55e3f398. Verified Core code HEAD: 063ebb08fbfabfdc9c8c59b7f83727cd8f3533a2; live compare **13 ahead / 0 behind**, merge base equals #145 HEAD. GitHub reports mergeable=true.
- **Exact-head Backend CI:** pull-request run [#46916423884](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916423884) PASS; push run [#46916416117](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916416117) PASS. Both match code HEAD 063ebb08…. Regression suite: **420 passed, 4 skipped, 1 warning**. Authenticated production-composition E2E passed against real Ollama, pinned llama.cpp and LM Studio llmster.
- **Turn-provenance integrity:** SQLite schema v11 adds lila_messages.turn_metadata_mac. A domain-separated HMAC binds owner key, conversation key, assistant sequence, provider/model, fallback provenance and identity revision. Writes persist the MAC; paginated history reads and the full backup/restore integrity sweep verify it. Schema v10→v11 migration backfills legacy metadata once and fails closed on missing/invalid authentication after v11.
- **Migration limitation:** v10 rows had no metadata MAC. The v10→v11 migration authenticates the values present at migration time; it cannot prove that legacy metadata was never altered before the upgrade. The MAC protects retained assistant-message provenance after migration; it is not a full append-only event chain and cannot independently detect deletion of an entire message row.
- Root README now distinguishes main-branch baseline from Draft-stack state: SQLCipher/Keystore, Gradle Wrapper and Redis-backed Lila turn limiting are present in Draft branches but are not integrated into main.
- **P0 acceptance remains OPEN:** live cloud OpenAI-compatible provider acceptance is not proven. SQLite backup/restore covers the Core database only; image/media storage, Redis operational state, off-site retention and a production restore drill remain outside that slice.
- **Android and Windows:** **DEFERRED / NOT TESTED** by explicit user decision. No client builds, instrumentation, emulator/device tests, Windows self-tests or desktop validation were initiated or used as acceptance gates.
- No PR was merged or closed, no base branch changed, and no deployment, release, account, permission, branch-protection or secret setting changed.

The canonical Knowledge Base remains Draft PR #146. This branch updates only the existing carried Knowledge Base and architecture files; no duplicate Core or new documentation set was created.

---

## Current live snapshot — 2026-12-02 15:46 MSK

**Latest completed Galaxy Dev Audit:** Audit #23 completed 02.12.2026 14:44:04–14:58:33 MSK (14m29.967s). It recorded 130 OPEN / Draft PRs, 129 exact-head workflow PASS and one FAIL (#147), 30 stale BASE SHA values, and detailed job/step inspection for 7 PRs; 123 other PRs had job-level detail marked NOT VERIFIED.

- **main:** `76d826d78bb0fa081bbb6aec015d6b3c3087e97a`; unchanged.
- **PR #145:** OPEN / Draft, branch `feature/lila-core-identity-snapshot`, HEAD `571e19f814e35d606ab7698dc089a1aa55e3f398`. Live compare with #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`: **74 ahead / 0 behind**, merge base equals #132. Exact-head Backend CI [#46856792961](https://github.com/pitgpt/project-galaxy-android/actions/runs/46856792961) PASS. Its metadata BASE SHA is stale; live ancestry is authoritative.
- **PR #146:** OPEN / Draft, branch `docs/galaxy-knowledge-base`, HEAD `691c7021d89f1c7c5c44cc9b911821072cf8ec4d`. Live compare with main: **82 ahead / 1 behind**; merge base `fa790c1cfb30111463d469b00d056f107b448db2`. This remains the canonical Knowledge Base source; its metadata BASE SHA is stale.
- **PR #147:** OPEN / Draft, branch `feature/lila-memory-consolidation-review-api`, base #145. Before this repair, HEAD was `1bec48fcbe8ab10b9fa70ab4f31ffae67da9b8c9`; live compare: **7 ahead / 0 behind**, merge base equals #145 HEAD.
- **PR #147 exact-head Backend CI:** [#46873078540](https://github.com/pitgpt/project-galaxy-android/actions/runs/46873078540) FAIL on the prior HEAD. The full backend regression suite, authenticated Ollama E2E and authenticated llama.cpp E2E passed. LM Studio provisioning failed at `lms load`: after a successful pinned GGUF import, the workflow passed the Hub repository slug instead of the local model key. The CLI showed the imported local key `qwen2.5-0.5b-instruct` and entered an interactive selection prompt; the LM Studio E2E was skipped.
- **Current repair in this branch:** `backend/scripts/resolve_lmstudio_model_key.py` resolves the unique local `modelKey` from `lms ls --json` by exact pinned repository/file path. Six unit regressions cover array/wrapped JSON, absolute/Windows paths, embedding exclusion, missing/ambiguous matches and missing keys. Backend CI now loads that discovered local key while preserving the stable API identifier `qwen2.5-0.5b-lmstudio`. The new exact-head Backend CI is pending; no LM Studio live pass is claimed yet.
- **Memory Engine:** typed episodic/semantic/identity/procedural records, provenance, confidence, validity timestamps, typed links and correction history already exist. Encrypted HMAC term retrieval, metadata ranking, encrypted semantic vectors, bounded keyset history, explicit restartable vector backfill and review-only consolidation proposals are in the Draft Core chain.
- **P0 acceptance remains OPEN:** live LM Studio E2E on the corrected exact HEAD; live cloud OpenAI-compatible provider acceptance; proven durable backup/restore and integrity-recovery path. Process restart persistence alone is not backup/restore evidence.
- **Android and Windows:** **DEFERRED / NOT TESTED** by explicit user decision. No client-specific tests are initiated or used as an acceptance gate; any automatic client jobs are ignored.
- No PR was merged, no base branch was changed, and no deployment, release, account, permission, branch-protection or secret setting was changed.

# Project State

# Project State

## Current live snapshot — 2026-12-02 07:10 MSK

**Latest completed Galaxy Dev Audit:** #22, completed 02.12.2026 06:40–06:44 MSK. At its cutoff it recorded 129 OPEN / Draft PRs, 129 exact-head workflow PASS results and one FAIL across 130 exact-head runs. The failing PR was #145 Android CI; the report identified a Compose test calling setContent twice. Audit job-level coverage was partial outside the inspected stacked branches.

- **main:** `fa790c1cfb30111463d469b00d056f107b448db2`, unchanged. No PR was merged or closed, and no base, protection, permission, secret, billing or deployment setting was changed.
- **Main privacy blocker:** main still uses unencrypted Room v2 and `allowBackup=true`; backup/device-transfer rules do not exclude the database domain. SQLCipher, Android Keystore, fail-closed recovery and database/media backup exclusions exist in Draft #130→#132→#145, not in main. Physical migration, restore and hardware Keystore invalidation remain unverified.
- **PR #145:** OPEN / Draft, branch `feature/lila-core-identity-snapshot`, current HEAD `069da4e14dd9adac9a4900c92e6697eaa50527e3`; live compare with #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`: **66 ahead / 0 behind**, merge base equals #132 HEAD. PR metadata BASE SHA `cb790efdbff1f23a66ef9cb4dbcc75fbf09587bc` remains stale; live compare is authoritative. GitHub currently reports mergeable=true.
- **Confirmed previous failure:** Android CI [#46792389928](https://github.com/pitgpt/project-galaxy-android/actions/runs/46792389928) on superseded HEAD `967a06a8566067e0629df879c8ce32ed6b9a83e9` failed only in Live Android/Core E2E. The failing step was `Run Android client against live Lila Core on API 33`; the test's `finally` block called `composeRule.setContent { }` after the test had already installed its Compose content root, producing `IllegalStateException: Cannot call setContent twice per test!`. Backend CI [#46792389817](https://github.com/pitgpt/project-galaxy-android/actions/runs/46792389817) passed with 387 passed, 2 skipped and one existing warning; all other Android jobs passed and the APK build was skipped because the live job failed.
- **Code correction:** commit [`069da4e`](https://github.com/pitgpt/project-galaxy-android/commit/069da4e14dd9adac9a4900c92e6697eaa50527e3) keeps one Compose content root and unmounts the memory screen by changing its visibility state in `finally`; it never calls `setContent` a second time. The existing screen recreation instrumentation test now also exercises this safe unmount path.
- **Current exact-head CI:** Android [#46808059861](https://github.com/pitgpt/project-galaxy-android/actions/runs/46808059861) and Backend [#46808059947](https://github.com/pitgpt/project-galaxy-android/actions/runs/46808059947) are running on exact HEAD `069da4e`. At the latest poll all six Android jobs and the Backend test job were in progress; no current-head PASS is claimed.
- **PR #146 before this refresh:** OPEN / Draft, branch `docs/galaxy-knowledge-base`, HEAD `4e91ce2cb74ed3cadc0c928f17a9597ca5c08728`, **75 ahead / 0 behind** unchanged main. Its exact-head Android CI [#46781977929](https://github.com/pitgpt/project-galaxy-android/actions/runs/46781977929) passed 3/3. This documentation refresh creates a new docs HEAD and requires its own exact-head CI.
- **Parent PRs:** #129 HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`; #130 HEAD `8867113c754c9b02187e56339608a66206ac832c`; #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`. Their ancestry was live-compared; do not infer new integration from historical CI.
- **Memory Engine:** schema-v10 durable owner/profile-scoped backfill remains explicit and bounded (16 records per batch; durable HMAC checkpoint; five-minute lease; AES-GCM vector persistence). API/control quota remains independent of ordinary chat-turn quota and provider-egress quota. Android progress UI and authenticated client are implemented in Draft. The real live Android/Core memory-screen scenario is implemented but not yet passed on its current exact HEAD.
- **Verification boundary:** changes remain in OPEN / Draft PRs. Nothing is merged. CI/emulator evidence is not physical Android verification; the user's Windows machine is not verified.

**Дата снимка:** 2026-12-01 — bounded keyset pagination for historical semantic retrieval
**Репозиторий:** pitgpt/project-galaxy-android
**Основной commit:** fa790c1cfb30111463d469b00d056f107b448db2
**Default branch:** main
**Статус снимка:** live refs, relevant PRs, branch ancestry and exact-head workflows rechecked; active Android E2E remains pending.

## Live reconciliation — 2026-12-01 21:04 MSK

- Последний доступный завершённый Galaxy Dev Audit — **#19**, завершён 01.12.2026 18:35 MSK: 129 OPEN PR, все Draft; 128 exact-head workflow PASS и один PENDING на момент среза. Единственный pending был #145 Android CI [#46678230178](https://github.com/pitgpt/project-galaxy-android/actions/runs/46678230178); сейчас он завершён PASS, 7/7 jobs. Более поздний отчёт аудита в repository-native Knowledge Base не найден.
- main остаётся fa790c1cfb30111463d469b00d056f107b448db2; branch API возвращает protected=false. Настройки защиты, permissions, secrets и billing не менялись.
- Открытый PR inventory перепроверен: **129 OPEN / Draft**, все 129 Draft.
- Активная цепочка: #129 080eddbe7cdb1973a002bbc52bdb4785ef1f3541; #130 8867113c754c9b02187e56339608a66206ac832c; #132 f0fb9f74a7cc64759e54190c272946d3ad795e21; #145 текущий HEAD 13846aee6f3bf8f9dfc1f73cf63ede68632f5d74. Live compare #145→#132: **50 ahead / 0 behind**, merge base равен #132 HEAD. PR metadata #145 содержит stale base SHA cb790efdbff1f23a66ef9cb4dbcc75fbf09587bc; live compare является источником истины.
- PR #145 остаётся OPEN / Draft. Exact-head Backend CI [#46710079174](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079174) — **PASS, 371 passed, 2 skipped, 1 existing Starlette/AnyIO warning**. Exact-head Android CI [#46710079171](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079171) ещё **IN PROGRESS**: Windows PowerShell, backend-test, Android unit tests и production ComfyUI CPU lifecycle PASS; Android instrumentation и Live Ollama + llama.cpp + ComfyUI Android/Core E2E выполняются. Не считать общий Android workflow завершённым.
- Новый Memory Engine slice вводит immutable typed MemoryVectorCursor и IndexedMemoryCandidatePage. SQLite выдаёт keyset pages размером до 128 с limit+1 sentinel и cursor по (updated_at_ms DESC, memory_key ASC), bound к owner/profile HMAC. SemanticMemorySearch читает максимум 3 страницы (384 исторических кандидата за запрос), проверяет продвижение cursor, page bound и повторяющиеся IDs; recent window 31 и текущая lazy embedding политика не меняются.
- Все исторические кандидаты остаются зашифрованными в SQLite; cursor содержит только HMAC-derived resource/profile keys и имеет redacted repr. Каждый page проходит существующие AES-GCM/AAD, source-digest, memory-ID, schema и dimension проверки в store. Это bounded scan, не полный history scan; неиндексированные эпизоды не backfill-ятся автоматически.
- PR #146 до текущего обновления: HEAD 15e0a7b9d518d0b2fd3f8118613eade871d8ae93, 55 ahead / 0 behind unchanged main; exact-head Android CI [#46690188100](https://github.com/pitgpt/project-galaxy-android/actions/runs/46690188100) PASS 3/3. Этот новый docs commit требует собственного exact-head CI.
- P0-A physical Android/Keystore/backup restore, live LM Studio/cloud-provider acceptance на пользовательской Windows и SDXL GPU inference остаются target-environment gates; они не блокируют независимую разработку Core. Физическое Android-устройство и пользовательская Windows-машина не проверялись.

## Резюме

Project Galaxy — Android companion platform. В main существует базовая Android-реализация и FastAPI backend для аутентифицированной выдачи короткоживущих Realtime credentials и управления сессиями.

Большая часть следующего поколения Lila Core — provider-neutral turn processing, долговременная owner-scoped history/memory, registry локальных/облачных провайдеров, Core identity snapshot и ComfyUI integration — развивается в открытых Draft PR. Эти изменения нельзя считать частью main, пока они не интегрированы.

## Live reconciliation — 2026-12-01 08:03 MSK

- Latest standalone Galaxy Dev Audit located in this run: Audit #13, completed 06:44 MSK. It reported 129 OPEN/Draft PRs and 129/129 commit-scoped workflow conclusions PASS at its cutoff. Detailed inspection covered 34 jobs; this is not step-level verification of every job in all 129 PRs. The audit found 26 stale PR `base_sha` metadata values and disabled `main` branch protection/required checks (`protected=false`, `protection.enabled=false`, enforcement off, no required contexts/rulesets). These repository settings remain untouched. No later Audit #14 report was found in the current run context.
- `main` remains `fa790c1cfb30111463d469b00d056f107b448db2`. No PR was merged or closed.
- Live branch-ref ancestry for the active product chain is aligned: #125→#121 **6/0**; #126→#125 **39/0**; #128→#126 **4/0**; #129→#128 **58/0**; #130→#129 **80/0**; #132→#130 **164/0**; #145→#132 **29/0**. PR #146→main is **48/0**. These live comparisons are authoritative over stale historical PR `base_sha` fields.
- Current active heads: #128 `f96f9704c317c4d6bc7758b35391d6076f424a63`; #129 `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`; #130 `8867113c754c9b02187e56339608a66206ac832c`; #132 `f0fb9f74a7cc64759e54190c272946d3ad795e21`; #145 `74c939c72a5f4aa731c066724058dd83bef50917`; #146 `5de4453390883b040177b7d7eba1d7be2adda071`.
- PR #145 remains OPEN / Draft, base branch #132, 29 ahead / 0 behind. Exact-head Backend CI [#46573431893](https://github.com/pitgpt/project-galaxy-android/actions/runs/46573431893) passed **1/1**; exact-head Android CI [#46573431636](https://github.com/pitgpt/project-galaxy-android/actions/runs/46573431636) passed **7/7**, including instrumentation, Windows PowerShell self-tests, authenticated Ollama + llama.cpp + ComfyUI Android/Core E2E, production ComfyUI CPU lifecycle and APK build.
- Android CI #46573431636 ran 29m52s; its Live Android/Core E2E job ran 27m55s. Both completed below the 30-minute delay threshold. No workflow remains queued or in progress on #145 HEAD.
- The latest P0-B reliability slice makes the authenticated turn-status read use a separate per-user limiter/Redis namespace (`galaxy:lila:turn-status`) so an exhausted model-turn quota cannot block recovery of an already committed answer. The route remains authenticated, owner-scoped and rate-limited. The Android client reconciles a post-send HTTP 429 using the same idempotency key; completed results are replayed, not-found preserves the original 429, and pending/unknown outcomes are not regenerated.
- PR #130 exact-head Android CI #46314995483 passed **5/5**; #132 exact-head Android CI #46320982330 passed **7/7**; #129 Backend CI #46309976608 and #128 Backend CI #46303867073 each passed **1/1**. PR #146 exact-head Android CI [#46551109279](https://github.com/pitgpt/project-galaxy-android/actions/runs/46551109279) passed **3/3**.
- P0-A implementation (SQLCipher, Keystore-wrapped DB key, WAL, fail-closed key recovery, plaintext migration/recovery, backup exclusions and encrypted media) exists in the OPEN/Draft #130→#132→#145 stack and passes emulator/instrumentation CI. It is not in `main`; main still has the unencrypted Room v2 baseline. Physical-device migration/recovery, Keystore invalidation and backup/restore remain unverified.
- P0-C live LM Studio and a live cloud-provider endpoint on the user's Windows machine remain unverified. The existing `scripts/galaxy-live-e2e.ps1` supports the Windows LM Studio default and an HTTPS cloud-provider mode; its PowerShell self-tests are CI evidence, not a live user-machine run.
- P1 ComfyUI CPU lifecycle and same-conversation history pass in CI; SDXL/GPU inference on RTX 5060 Ti remains unverified. Lila Desktop remains documentation-only; no executable or separate Desktop repository is claimed. Agentic Runtime Phase 1 remains gated behind P0/P1 acceptance.

## Live reconciliation — 2026-12-01 04:03 MSK

- Latest standalone Galaxy Dev Audit: 2026-12-01 00:58 MSK, 129 OPEN PRs (all Draft), 129/129 commit-scoped workflow conclusions PASS at that cutoff. Detailed job/step inspection covered 36 runs / 122 jobs; the remaining 94 PRs are not verified at step level. Effective branch-protection/required-check enforcement remains NOT VERIFIED.
- Main is unchanged at `fa790c1cfb30111463d469b00d056f107b448db2`.
- Fresh live ancestry comparisons for the active product chain: #126→#127 28/0; #128→#129 58/0; #129→#130 80/0; #130→#132 164/0; #132→#145 24/0; #146→main 46/0. These are branch-ref comparisons, not historical PR base_sha fields.
- Exact-head workflows are terminal PASS on the current checked heads: #127 run #46298140866 (3/3 jobs); #128 run #46303867073; #129 run #46309976608; #130 run #46314995483 (5/5); #132 run #46320982330 (7/7 jobs, all completed successfully); #145 Android #46326872679 (7/7) and Backend #46326872686; #146 run #46333072223 (3/3). No pending workflow remains on these heads. The 7-job enumeration for #132 corrects the earlier 6/6 summary in issue #144.
- PR #127 is a parallel Android chat branch, not an ancestor of #130. Compare #127→#130 is diverged (116 ahead / 2 behind). The shared Android workflow and nine Kotlin source/test paths were inspected: #130 retains the #127 chat/history surface and adds provider settings, encrypted persistence and pending-turn reconciliation/status recovery tests. Treat #130 as canonical for the active #129→#130→#132→#145 chain. Keep #127 OPEN/Draft and untouched; the two #127-only commits were reviewed: one CI branch-filter change and one merge commit; the two docs are identical on #130, and the net branch delta contains no unique Kotlin/backend product code. Decision recorded in issue #144 comment [#7297075835](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297075835).
- Acceptance gates remain: physical Android SQLCipher migration/recovery, hardware Keystore invalidation and backup/restore; live LM Studio and a live cloud provider on Windows; real SDXL inference on RTX 5060 Ti. Current ComfyUI CI proves CPU EmptyImage→SaveImage lifecycle/history, not SDXL/GPU inference.
- Lila Desktop remains documentation-only in #117; no executable Desktop app or separate repository is claimed. Agentic Runtime Phase 1 remains gated behind P0/P1 acceptance.

## Состояние main

### Android

- Один Gradle-модуль: app; Kotlin/Jetpack Compose.
- MainActivity — entry point; GalaxyHome — основной экран.
- Domain contracts для character, conversation, memory и realtime session расположены под core/model, core/repository и core/usecase.
- Room database находится в data/local, содержит CharacterEntity, ConversationMessageEntity и MemoryEntity.
- GalaxyDatabase имеет schema version 2, exportSchema=false. GalaxyDatabaseFactory использует Room databaseBuilder и migration 1→2.
- README main прямо указывает, что текущая Room database не зашифрована.
- Supabase authentication присутствует. AndroidKeystoreSessionManager шифрует сохранённую Supabase session через AES-GCM с ключом Android Keystore.
- RealtimeWebRtcClient содержит WebRTC transport для уже выданного краткоживущего client secret.
- Минимальная версия Android, указанная README: API 26; bytecode target: Java/Kotlin 17.

### Backend

- Отдельный FastAPI сервис в backend/galaxy_backend.
- JWT проверяется через JWKS; конфигурация задаёт issuer и audience. Код допускает RS256 и ES256.
- Долгоживущий OPENAI_API_KEY используется на серверной стороне; клиент получает short-lived Realtime client secret.
- Realtime endpoint: POST /v1/realtime/sessions.
- В main есть Redis-backed rate limiting и session registry для production-конфигурации; development/test использует in-memory fallback.
- Realtime session leases: максимум 2 активные сессии по умолчанию, срок lease 90 секунд, Android heartbeat каждые 30 секунд согласно architecture doc.
- Backend и Redis описаны Docker-конфигурацией.
- Production deployment и полноценная production identity-provider configuration в документации main не подтверждены.

### CI и сборка main

Workflow .github/workflows/android-ci.yml в main выполняет:
- gradle testDebugUnitTest;
- backend pytest;
- gradle assembleDebug;
- загрузку debug APK artifact.

В main не найден Gradle Wrapper (gradlew / gradle/wrapper отсутствуют в дереве на базовом commit). README также называет wrapper будущим улучшением. Инструментальные Android emulator tests не входят в этот workflow main на базовом commit.

## Важные открытые Draft PR

Ниже — выборка PR, непосредственно влияющих на целевую архитектуру. Статусы привязаны к проверенным SHA и не означают, что изменения включены в main.

| PR | Направление | HEAD SHA | Проверенный статус на момент снимка |
|---|---|---|---|
| [#116](https://github.com/pitgpt/project-galaxy-android/pull/116) | Lila Core foundation: provider-neutral contracts | 48bf3daab5a7607cded35b0bd16f7c7fa576af72 | Android CI run #46265042683 PASS (3/3 jobs) |
| [#118](https://github.com/pitgpt/project-galaxy-android/pull/118) | Bounded context and memory reader contracts | 401b8221e45fd5f454dfbcaf190a060ecbfc6d9a | Backend CI run #44848770732 PASS on pre-sync code HEAD `b195796`; docs-only sync HEAD has no exact-head CI |
| [#117](https://github.com/pitgpt/project-galaxy-android/pull/117) | Lila Desktop: visual-first product/design foundation | 9dd629fb020f30491278638daebcdf66121b9d53 | Android CI #577 success; Desktop executable not present |
| [#126](https://github.com/pitgpt/project-galaxy-android/pull/126) | OpenAI-compatible model-powered Core composition with encrypted history | f5e9e2a5981308d708ca1b94d0da45a5a4c29109 | Exact-head Backend CI #46293330272 PASS (129 passed, 1 warning) |
| [#127](https://github.com/pitgpt/project-galaxy-android/pull/127) | Parallel authenticated Android chat client (not canonical for active product chain) | da66e03a471a7f9a57c5fb151c01bffd58c32a4f | Exact-head Android CI #46298140866 PASS (3/3 jobs); retained OPEN/Draft, do not merge into #130 |
| [#128](https://github.com/pitgpt/project-galaxy-android/pull/128) | Authenticated OpenAI-compatible model discovery probe | f96f9704c317c4d6bc7758b35391d6076f424a63 | Exact-head Backend CI #46303867073 PASS (145 passed, 1 warning); MockTransport only |
| [#129](https://github.com/pitgpt/project-galaxy-android/pull/129) | Lila Core encrypted provider registry and model routing | `080eddbe7cdb1973a002bbc52bdb4785ef1f3541` | Exact-head Backend CI #46309976608 PASS (226 passed, 1 warning); 58 ahead / 0 behind current #128 |
| [#130](https://github.com/pitgpt/project-galaxy-android/pull/130) | Android provider/model settings, Core chat wiring and encrypted local storage stack | `8867113c754c9b02187e56339608a66206ac832c` | Exact-head Android CI #46314989108 and #46314995483 PASS (5/5 jobs each); 80 ahead / 0 behind current #129 |
| [#132](https://github.com/pitgpt/project-galaxy-android/pull/132) | Full ComfyUI image-generation integration with Core chat | `f0fb9f74a7cc64759e54190c272946d3ad795e21` | Exact-head Android CI #46320982330 PASS (7/7 jobs); 164 ahead / 0 behind current #130 |
| [#143](https://github.com/pitgpt/project-galaxy-android/pull/143) | Agentic Runtime architecture and staged implementation plan | 6695505db3349a719150085fc140976188a15e84 | Android CI #1025 success; documentation/design only |
| [#145](https://github.com/pitgpt/project-galaxy-android/pull/145) | Core-owned versioned identity snapshot, Room identity revision and read-only Galaxy identity screen | `ea0859f61892ebee09c9e92176888434d49616bb` | Exact-head Backend CI #46326872686 PASS; Android CI #46326872679 PASS (7/7 jobs); 24 ahead / 0 behind current #132 |
| [#146](https://github.com/pitgpt/project-galaxy-android/pull/146) | Versioned Galaxy Knowledge Base | `356e26e5693cd37a8f001a8bd8d03c7f51053a38` (pre-refresh HEAD) | Previous HEAD `548ca181...` passed exact-head Android CI #46333072223 (3/3); current docs-only HEAD is 47 ahead / 0 behind main and has no workflow run; this update requires new exact-head CI |
### Current blockers and caveats

**P0-A — encrypted local persistence.** The main baseline still has an unencrypted Room database. The active Draft stack #130/#132/#145 contains SQLCipher, Android Keystore-wrapped database keys, WAL, fail-closed missing-key handling, plaintext migration/recovery, backup exclusions and AES-GCM encrypted media. The current exact-head Android CI [#46326872679](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872679) passed 7/7 jobs on #145 HEAD `ea0859f61892ebee09c9e92176888434d49616bb`, including Android instrumentation and the live companion E2E. This is emulator/CI evidence only: physical-device migration/recovery, hardware Keystore invalidation, backup/restore and power-loss acceptance remain open.

**P0-B — real provider-neutral Lila Core identity and chat.** The active #116→#118→#119→#121→#125→#126→#128→#129→#130→#132→#145 Draft chain now has a single ancestry-aligned path. PR #145 HEAD `ea0859f61892ebee09c9e92176888434d49616bb` contains the Core-owned immutable `lila.primary` identity snapshot, SHA-256 revision, authenticated identity endpoint, fail-closed context assembly, one provider-neutral system-prompt envelope, server-owned identity provenance, durable identity revision in Core SQLite and encrypted Android Room history, plus the read-only identity screen. Backend CI [#46326872686](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872686) passed; Android CI [#46326872679](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872679) passed 7/7 jobs. The live API 33 E2E exercised authenticated Core turns with native Ollama and OpenAI-compatible llama.cpp, explicit fallback disclosure, identity revision through remote history/Room persistence and independent SQLCipher reopen, plus same-conversation ComfyUI CPU image history. The idempotency status endpoint reports `pending` / `outcome_unknown`; ambiguous reservations remain locked to avoid a second potentially billable generation, and Android surfaces the warning rather than silently retrying. This is a deliberate at-most-once safety boundary, not automated outcome recovery. Physical-device acceptance remains open. PR #145 is OPEN / Draft, not merged into main.

**P0-C — provider selection and local/cloud routing.** PR #129 provides the encrypted owner-scoped provider catalog, model discovery, DNS-pinned egress and explicit per-conversation routing; Backend CI #46309976608 passed 226 tests. PR #130 provides Android provider management and model selection; exact-head Android runs #46314989108 and #46314995483 passed 5/5 jobs each. The #145 live API 33 E2E exercised native Ollama and OpenAI-compatible llama.cpp, including explicit fallback. LM Studio is covered by the shared OpenAI-compatible adapter/profile tests, but no live LM Studio process on the user's Windows machine or live cloud-provider endpoint has been verified. No silent provider substitution is allowed.

**P1 — image generation inside the same conversation.** PR #132 adds the ComfyUI runtime, durable request/job records, Room/SQLCipher metadata, encrypted media and same-conversation UI. Exact-head Android CI #46320982330 passed 7/7 on #132 HEAD `f0fb9f74...`; the refreshed #145 HEAD `ea0859f...` also passed Android CI #46326872679 7/7, including authenticated ComfyUI v0.46.0 CPU lifecycle and live Android/Core E2E. The deterministic EmptyImage→SaveImage CPU path verifies job/result correlation, encrypted result history and database reopen; it is not SDXL inference. RTX 5060 Ti GPU inference and physical-device image acceptance remain open.

**Agentic Runtime.** Architecture and staged implementation plan remain in Draft PR #143 and issue #144. No Agent Task Store, Tool Registry, Policy Gate, Approval Workflow or Agent Execution Engine is implemented. Phase 1 remains gated by remaining P0/P1 acceptance.

**Lila Desktop.** Product/technical documents exist in Draft PR #117. No executable Desktop application is claimed. A separate Windows proof of concept and repository boundary remain future work.

### Previous exact-head validation — 2026-11-29 14:55 MSK

- PR #145 HEAD `065d2cdb79686d30e201d7d26000cb622754b253`; live base PR #132 HEAD `cb790efdbff1f23a66ef9cb4dbcc75fbf09587bc`; compare **23 ahead / 0 behind**. The merge commit has parents `47ecaf36fe0fd0698be40f71458fbf4bbcfc4265` and `cb790efdbff1f23a66ef9cb4dbcc75fbf09587bc`.
- Android CI [#46254913865](https://github.com/pitgpt/project-galaxy-android/actions/runs/46254913865): **7/7 jobs PASS** — unit tests, Android instrumentation, backend tests, Windows PowerShell 5.1/7 self-tests, ComfyUI CPU lifecycle, Live Ollama + llama.cpp + ComfyUI Android/Core E2E and APK build. All jobs are terminal; no pending job remains on this HEAD.
- Lila Core Backend CI [#46254913849](https://github.com/pitgpt/project-galaxy-android/actions/runs/46254913849): **PASS** on the same HEAD.
- Parent PR #132 HEAD `cb790ef`: Android CI runs [#46250016374](https://github.com/pitgpt/project-galaxy-android/actions/runs/46250016374) and [#46250020532](https://github.com/pitgpt/project-galaxy-android/actions/runs/46250020532), both **7/7 PASS**.
- Parent PR #130 HEAD `29f4c9e`: Android CI runs [#46245391089](https://github.com/pitgpt/project-galaxy-android/actions/runs/46245391089) and [#46245385765](https://github.com/pitgpt/project-galaxy-android/actions/runs/46245385765), both **5/5 PASS**.
- PR #146 before this Knowledge Base refresh: HEAD `341be19e6ec749aba9b85dfebc30a8ea8fca135c`, base main `fa790c1cfb30111463d469b00d056f107b448db2`, compare **25 ahead / 0 behind**; Android CI [#46241506989](https://github.com/pitgpt/project-galaxy-android/actions/runs/46241506989) passed **3/3 jobs**. This snapshot update creates a new Draft-branch commit; its own exact-head CI is not yet known.
- PR #143 remains OPEN / Draft at `6695505db3349a719150085fc140976188a15e84`, **5 ahead / 0 behind main**; exact-head Android CI [#46168858468](https://github.com/pitgpt/project-galaxy-android/actions/runs/46168858468) passed.
- Main remains `fa790c1cfb30111463d469b00d056f107b448db2`. These results apply to Draft branches only; no main integration or physical-device/Windows-user verification is claimed.

### Previous exact-head validation — 2026-11-29 11:04 MSK

- PR #145 remained OPEN / Draft at HEAD `47ecaf36fe0fd0698be40f71458fbf4bbcfc4265`, base PR #132 HEAD `74f0b4ba3e1aa2eef8027dc6803f44948100e0ac`; live compare at that historical snapshot: **22 ahead / 0 behind**.
- Lila Core Backend CI #170, run [46235787186](https://github.com/pitgpt/project-galaxy-android/actions/runs/46235787186): **PASS — 325 passed, 2 skipped, 1 existing Starlette/AnyIO deprecation warning**.
- Android CI #1060, run [46235787190](https://github.com/pitgpt/project-galaxy-android/actions/runs/46235787190): **7/7 jobs PASS** — backend-test, Android unit tests, Android instrumentation, Windows PowerShell 5.1/7 self-tests, production ComfyUI CPU lifecycle, Live Android/Core E2E and debug APK build.
- The Android instrumentation job completed successfully with the new `LilaIdentityScreenTest` source included. The screen is reachable from GalaxyHome, reads the authenticated Core snapshot, and has no local-persona fallback; error/retry and diagnostic-redaction behavior are covered by two Compose tests.
- Live API 33 E2E completed authenticated Core turns with Ollama native inference and llama.cpp OpenAI-compatible inference, exercised explicit fallback and durable disclosure/idempotent replay, and generated a same-conversation ComfyUI v0.46.0 CPU result. SQLCipher/WAL integrity, independent encrypted database reopen and AES-GCM image readback passed.
- The ComfyUI live workflow remains deterministic EmptyImage → SaveImage at 64×64. It proves API/job/history/persistence, not SDXL inference or GPU performance. No real checkpoint inference is claimed.
- The observed Android workflow execution span was approximately **34m22s**; the Live Android/Core E2E job ran approximately **32m25s**, exceeding the 30-minute threshold. Both completed successfully; no workflow/job remains pending or stuck.
- Debug APK artifact [#15301435032](https://github.com/pitgpt/project-galaxy-android/actions/runs/46235787190/artifacts/15301435032): 40,294,401 bytes; GitHub-reported archive digest `sha256:f30b7df5695e5323a66a0eb922fdbd7886cd28fc369b8ae45b41cdc3d85f77b8`; expires 2026-12-13 07:31:49 UTC. The artifact was not downloaded and locally re-hashed in this run.
- PR #146 previous HEAD `c9cff320903b3376e950e28d397a4c34f6e67fb3`, base main `fa790c1cfb30111463d469b00d056f107b448db2`, compare **24 ahead / 0 behind**; exact-head Android CI [#46223738780](https://github.com/pitgpt/project-galaxy-android/actions/runs/46223738780) passed 3/3 jobs. This Knowledge Base refresh creates a new Draft-branch commit; its own exact-head CI is pending.
- PR #143 remains OPEN / Draft at `6695505db3349a719150085fc140976188a15e84`, 5 ahead / 0 behind main; exact-head Android CI [#46168858468](https://github.com/pitgpt/project-galaxy-android/actions/runs/46168858468) is successful.
- These results apply to the Draft integration stack only. No merge into main, physical-device verification, live LM Studio on user Windows, SDXL GPU inference or Desktop executable is claimed.

### Previous live branch-topology reconciliation — 2026-11-29 14:55 MSK

Compared live branch refs (not only the PR metadata's historical base SHA):

| PR edge | Ahead / behind | Current disposition |
|---|---:|---|
| #145 → #132 | 23 / 0 | Active P0-B identity/Core slice; exact-head CI PASS |
| #132 → #130 | 163 / 0 | Active ComfyUI integration |
| #130 → #129 | 79 / 0 | Provider UI / encrypted Android stack |
| #129 → #128 | 57 / 0 | Encrypted provider registry |
| #128 → #126 | 3 / 0 | Discovery/API adapter |
| #126 → #125 | 38 / 0 | OpenAI-compatible Core composition |
| #125 → #121 | 5 / 0 | Durable history/memory |
| #121 → #119 | 6 / 0 | Authenticated API |
| #119 → #118 | 7 / 0 | Turn service |
| #118 → #116 | 5 / 2 | **Diverged**; parent foundation advanced after #118 branched |
| #116 → main | 13 / 1 | **Diverged**; main has one additional architecture-document commit |
| #117 → main | 6 / 1 | **Diverged**; older Desktop foundation branch |
| #124 → #123 | 5 / 8 | Old, partially superseded SQLCipher migration branch |
| #48 → main | 6 / 1 | Superseded bundled identity proposal; keep open/Draft, do not integrate independently |
| #146 → main | 25 / 0 before this refresh commit | Knowledge Base Draft; this update advances it by one commit |
| #143 → main | 5 / 0 | Agentic Runtime architecture only |

The active product chain is 0-behind from #119 through #145, but its root is not ancestry-aligned: #118 is two commits behind #116, and #116 is one commit behind main. The #116/main delta is only the non-overlapping `docs/architecture/LILA_CORE_ARCHITECTURE.md` addition; #118's changed files do not overlap #116's changed paths. No branch was synchronized in this run because the full root-to-leaf update would require a controlled forward merge at #116 followed by exact-head CI and sequential descendant propagation. PR #48's bundled identity interface and `GalaxyApplication` wiring conflict with the authenticated Core-owned identity projection in #145; a supersession note was added to #48. All PRs remain open/Draft; no base changes or merges into main were performed.

## Ближайшая рекомендуемая последовательность

1. На физическом Android выполнить приёмку SQLCipher plaintext→encrypted migration/recovery, Keystore fail-closed и key invalidation, backup/restore, полный authenticated chat, model switch и inline image history. Не запускать миграцию на единственной копии пользовательской базы; сначала использовать отдельный тестовый профиль/устройство.
2. На Windows выполнить `scripts/galaxy-live-e2e.ps1` против LM Studio (по умолчанию `http://host.docker.internal:1234/v1` из backend Docker), проверить discovery, реальный chat turn, сохранение истории и отсутствие ключа в выводе/логах.
3. На Windows с ComfyUI Portable выполнить `scripts/lila-comfyui-live-e2e.ps1` с `-RequiredWorkflowId lila.sdxl.v1 -RequiredCheckpointName <точное-имя-файла>` и реальным checkpoint на RTX 5060 Ti; зафиксировать checkpoint, разрешение, VRAM, время и SHA-256 результата. CPU EmptyImage smoke не считать SDXL.
4. Обновить статусы по exact SHA и целевым средам. Не начинать Agentic Runtime Phase 1, пока остаются P0/P1 acceptance gaps.
5. После закрытия P0/P1 вернуться к плану PR #143 / issue #144: Agent Protocol/Task Store, затем Policy Gate и digest-bound approvals. Desktop остаётся отдельным последующим Windows-проектом; не добавлять его в Android Gradle module.

## Как обновлять этот документ

Обновлять дату и базовый main SHA после каждого существенного изменения main. Состояние PR перепроверять по их текущим head SHA и связанным workflow runs. Не переписывать историю статусов: старые результаты оставлять в CHANGELOG или PR history, в актуальном разделе показывать только последний проверенный результат.


### Документальное расхождение в baseline README

В исходном README на baseline commit fa790c1 описывались backend и WebRTC как будущие интеграции, а rate limiter назывался process-local. Это было устаревшее/неполное описание относительно исходного кода: в main уже присутствуют FastAPI Realtime routes, RedisRateLimiter, RedisSessionRegistry и Android RealtimeWebRtcClient; backend/README описывает Redis-backed production configuration и in-memory development/test fallback. Этот Knowledge Base PR добавляет ссылку на wiki и уточняет эти формулировки в корневом README. До интеграции PR #146 исходный main README остаётся неизменённым.


### Live branch-topology audit — 2026-11-29 07:04 MSK

Проверены текущие PR metadata, HEAD/base refs, compare results и exact-head workflow runs. **main остаётся** `fa790c1cfb30111463d469b00d056f107b448db2`; PR #146 и #143 по-прежнему основаны на этом SHA. Ни один PR не слит, base не менялся, ветки не синхронизировались.

| PR / edge | Ahead / behind | Текущее наблюдение |
|---|---:|---|
| #145 over #132 | 20 / 0 | Active P0-B identity slice |
| #132 over #130 | 162 / 0 | Active ComfyUI integration |
| #130 over #129 | 78 / 0 | Provider UI / encrypted Android stack |
| #129 over #128 | 57 / 0 | Encrypted provider registry |
| #128 over #126 | 3 / 0 | Discovery/API adapter |
| #126 over #125 | 38 / 0 | OpenAI-compatible Core composition |
| #125 over #121 | 5 / 0 | Durable history/memory |
| #121 over #119 | 6 / 0 | Authenticated API |
| #119 over #118 | 7 / 0 | Turn service |
| #118 over #116 | 5 / 2 | **Diverged**: parent foundation advanced after #118 branched |
| #116 over main | 13 / 1 | **Diverged**: main has one additional architecture-doc commit |
| #117 over main | 6 / 1 | **Diverged**: same main-only architecture-doc commit |
| #124 over #123 | 5 / 8 | **Diverged**: old SQLCipher migration-test branch behind its current parent |
| #123 over #122 | 3 / 0 | DNS-rebinding hardening |
| #122 over #120 | 7 / 0 | Database-open recovery / backup-manifest regression |
| #120 over #94 | 9 / 0 | Encrypted-media promotion/zeroization regression |
| #95 over #94 | 3 / 0 | Backup exclusion manifest regression |
| #146 over main | 22 / 0 | Knowledge Base branch |
| #143 over main | 5 / 0 | Agentic Runtime architecture only |

#### Divergence disposition

- **#116 / #117:** the main-only commit adds `docs/architecture/LILA_CORE_ARCHITECTURE.md`. Neither PR's changed-file list overlaps that path. The branches remain open and are not automatically synchronized.
- **#118:** current parent #116 is two commits ahead of the base SHA recorded when #118 was created. #118 changes only `lila_core/context.py`, `lila_core/memory.py` and `test_lila_core_context.py`; #116's changed paths are separate. Do not merge the parent forward without revalidating the downstream #119→#145 stack, because those children are based on the existing #118 head.
- **#124:** current parent #123 advanced eight commits after #124 branched. #124 changes two Android instrumentation files; #123 changes `ComfyUiConnection.kt` and its unit test, with no path overlap. The process-death test file is byte-identical between #124 and #130, while the Keystore instrumentation file has a different blob in #130. Treat #124 as an older, partially superseded branch; do not merge or synchronize it automatically. It is not in the active #130→#132→#145 product chain.
- The previous issue note that reported #124 as 5 ahead / 0 behind is superseded by this live comparison: the current result is **5 ahead / 8 behind**.

#### Exact-head CI recheck

All reviewed workflow runs are terminal and successful on their respective exact HEADs:

- #145: Backend CI #168 / run [46213665973](https://github.com/pitgpt/project-galaxy-android/actions/runs/46213665973); Android CI #1050 / run [46213665978](https://github.com/pitgpt/project-galaxy-android/actions/runs/46213665978).
- #146: Android CI run [46218869640](https://github.com/pitgpt/project-galaxy-android/actions/runs/46218869640), 3/3 jobs.
- #132: Android CI run [46174284158](https://github.com/pitgpt/project-galaxy-android/actions/runs/46174284158).
- #143: Android CI run [46168858468](https://github.com/pitgpt/project-galaxy-android/actions/runs/46168858468).
- Earlier stack heads also have terminal exact-head success: #116 run 46053908200; #117 run 44547152684; #118 run 44848770732; #119 run 44848782916; #121 run 44848790977; #125 run 44848797012; #126 run 44848810839; #128 run 44848844035; #129 run 45087112853; #130 run 45128415009; #124 run 44759038442; #123 run 45717597960; #122 run 45708850378; #120 run 45699815038; #94 run 45649917064; #95 run 45659651724.

No reviewed workflow remains queued or in progress. A green run on a divergent branch does not resolve its base divergence. No implementation status was promoted to Integrated or Verified; the physical-device, user-Windows LM Studio and RTX 5060 Ti SDXL gates remain open.


### Previous live branch-topology reconciliation — 2026-11-29 11:04 MSK

Rechecked live PR HEAD/base SHAs and exact commit comparisons. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`. No PR was merged, no base was changed and no branch was synchronized.

| PR edge | Ahead / behind | Current disposition |
|---|---:|---|
| #145 → #132 | 22 / 0 | Active P0-B identity/UI slice |
| #132 → #130 | 162 / 0 | Active ComfyUI integration |
| #130 → #129 | 78 / 0 | Provider UI / encrypted Android stack |
| #129 → #128 | 57 / 0 | Encrypted provider registry |
| #128 → #126 | 3 / 0 | Discovery/API adapter |
| #126 → #125 | 38 / 0 | OpenAI-compatible Core composition |
| #125 → #121 | 5 / 0 | Durable history/memory |
| #121 → #119 | 6 / 0 | Authenticated API |
| #119 → #118 | 7 / 0 | Turn service |
| #118 → #116 | 5 / 2 | Diverged; no synchronization attempted |
| #116 → main | 13 / 1 | Diverged; main has one additional commit |
| #117 → main | 6 / 1 | Diverged; main has one additional commit |
| #124 → #123 | 5 / 8 | Old, partially superseded SQLCipher migration branch |
| #146 → main | 24 / 0 before this refresh commit | Knowledge Base Draft |
| #143 → main | 5 / 0 | Agentic Runtime architecture only |

The active product chain is 0-behind at every edge. The known older divergences (#118, #116, #117, #124) remain recorded and untouched; `mergeable=true` is not treated as proof of ancestry alignment. Repository search under owner `pitgpt` returned no separate Lila Desktop repository.

## Live branch synchronization — 2026-11-29 17:58 MSK

This focused update supersedes the earlier #116/#118/#119 topology entries above. The main baseline remains `fa790c1cfb30111463d469b00d056f107b448db2`.

### PR #116 — foundation synchronized with main

- Current HEAD: `48bf3daab5a7607cded35b0bd16f7c7fa576af72`; base `main` at `fa790c1cfb30111463d469b00d056f107b448db2`; live compare: **14 ahead / 0 behind**.
- Exact-head Android CI [run #46265042683](https://github.com/pitgpt/project-galaxy-android/actions/runs/46265042683): **PASS, 3/3 jobs**.
- PR remains OPEN / Draft; no merge into main.

### PR #118 — context and memory contracts

- Current HEAD: `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`; base branch #116 current HEAD `48bf3daab5a7607cded35b0bd16f7c7fa576af72`; live compare: **6 ahead / 0 behind**.
- The forward-only merge includes the two non-overlapping parent documentation files `docs/architecture/LILA_CORE_ARCHITECTURE.md` and `docs/research/EMERGENT_FUNCTIONAL_PERSONHOOD.md`; #118's three backend paths remain unchanged.
- Exact-head Lila Core Backend CI [run #46270245081](https://github.com/pitgpt/project-galaxy-android/actions/runs/46270245081): **PASS**.
- PR remains OPEN / Draft.

### PR #119 — turn-service synchronization

- Previous HEAD: `2394ee99fa1007dfe28e57d879efc21a01d2a838`; new #118 base: `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`.
- New HEAD: `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`; compare: **8 ahead / 0 behind** #118.
- Created a proper two-parent merge tree from the current #118 tree plus the five non-overlapping #119-only adapter/service/test paths. The two #118-side files absent from the old #119 tree are now present; no #119-owned backend path was overwritten.
- Exact-head Lila Core Backend CI [run #46275718155](https://github.com/pitgpt/project-galaxy-android/actions/runs/46275718155): **PASS — 47 passed, 1 deprecation warning**.
- PR remains OPEN / Draft, base unchanged.

### Immediate downstream state

- PR #121 (authenticated turn API) remains at HEAD `e33ea90baee5efa523a98cd6b6ec691ba955e2dc`. Against the new #119 base it is **6 ahead / 6 behind**; it is the next dependency to re-evaluate and synchronize. Its own delta is limited to backend API/config/security and API/rate-limit tests; no descendant was modified in this run.
- Later descendants were not changed. Recompute each edge after #121 is reconciled; do not infer a clean stack from mergeable=true.

### Verification and scope

- PR #146's previous HEAD `78dc8ccd272e78a4df0cf1610bb55bd5d7431ebc` passed exact-head Android CI [run #46270429013](https://github.com/pitgpt/project-galaxy-android/actions/runs/46270429013), 3/3 jobs. This refresh is a new documentation commit and remains unverified until its own exact-head workflow completes.
- Only Draft feature refs and this existing Knowledge Base branch were updated. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`. No PR was merged/closed/retargeted; no force-push, deletion, deployment, release, secret/permission change or user-data operation occurred.
- Physical Android/Keystore recovery, user-Windows LM Studio, live cloud-provider acceptance, SDXL GPU inference and a Desktop executable remain external acceptance gates. Agentic Runtime Phase 1 remains gated behind P0/P1.

## Live branch synchronization — 2026-11-29 19:03 MSK

This section supersedes the 17:58 snapshot for the active authenticated-Core dependency edge. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`.

### PR #121 — authenticated turn API synchronized

- Previous #121 HEAD: `e33ea90baee5efa523a98cd6b6ec691ba955e2dc`.
- Current #119 HEAD / #121 base ref: `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`.
- New #121 HEAD: `4456fc58f86781461f5e7a7b93763577a20a29d6`; live branch-ref compare: **7 ahead / 0 behind** #119.
- Forward-only two-parent merge used current #119 tree plus #121's five backend API/config/security/test paths. The two parent documentation additions were preserved; no changed path overlapped.
- Exact-head Lila Core Backend CI [run #46282105699](https://github.com/pitgpt/project-galaxy-android/actions/runs/46282105699): **PASS**, complete backend regression suite **64 passed**, one existing Starlette/AnyIO deprecation warning.
- PR #121 remains OPEN / Draft; its base branch was not retargeted.

### Important P0-B limitation

PR #121 adds the authenticated `POST /v1/lila/turns` boundary, JWT-subject ownership, per-user turn rate limiting and sanitized failures. Its `lila_core_service` is still an optional composition-root injection. When the application is created without that injection, the endpoint deliberately returns 503 `Lila Core is not configured`. This is a fail-closed API slice, **not** a production model-powered chat composition root and not an end-to-end product acceptance.

### Durable history/memory PR #125 — synchronized

- PR #125 remains OPEN / Draft at HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525`; its base remains `feature/lila-core-authenticated-api` (PR #121).
- Live compare: **6 ahead / 0 behind** current #121 HEAD `4456fc58f86781461f5e7a7b93763577a20a29d6`.
- A normal two-parent forward merge commit was created with parents [current #121 HEAD, prior #125 HEAD `465955cac881e83f7466bff4131b03c70976ef98`]. No force update or history rewrite was used.
- The API regression fixture was merged additively: #121's authenticated-owner, limiter, error-sanitization and cross-owner tests remain; #125's `append_turn` recorder and persistence assertions are retained. The other five #125-owned paths were preserved from its existing tree.
- Exact-head Lila Core Backend CI [run #46287711285](https://github.com/pitgpt/project-galaxy-android/actions/runs/46287711285): **PASS — 79 passed, 1 existing Starlette/AnyIO deprecation warning**.
- The #125 implementation supplies AES-GCM encrypted message/memory content, HMAC-derived owner/resource indexes, WAL/FULL SQLite commits, atomic user+assistant append, bounded owner-scoped memory retrieval, and fail-closed wrong-key/ciphertext checks. This is implemented and CI-tested in Draft, not integrated into main or operationally deployed.

### Next dependency — PR #126

- PR #126 remains OPEN / Draft at HEAD `fbb99039733d81299fa91bdce0737dccbb8e3f13`, based on the superseded #125 HEAD.
- Live compare against the new #125 branch: **38 ahead / 8 behind** (diverged). It is the next branch to reconcile; no #126 change was made in this iteration.
- The #126 model-composition implementation must be preserved while bringing forward the new #125 persistence/service contract. Do not treat its old exact-head CI as validation of a synchronized head.

### Knowledge Base CI

- PR #146 current HEAD before this snapshot update: `d51972b4bba50b763b8b0b39f7ca330147f2cce7`, base main `fa790c1cfb30111463d469b00d056f107b448db2`.
- Android CI [run #46282295535](https://github.com/pitgpt/project-galaxy-android/actions/runs/46282295535): **PASS, 3/3 jobs** (backend tests 22 passed, Android unit tests, debug APK assembly/upload). This update creates a new docs HEAD and requires its own exact-head CI.

No PR was merged or closed, no base was changed, and no main, secret, permission, deployment, release or user-data operation occurred.


## Live stack synchronization — 2026-11-29 20:07 MSK

- Main remains `fa790c1cfb30111463d469b00d056f107b448db2`.
- PR #121 → #119 remains 7/0; #119 → #118 8/0; #118 → #116 6/0; #116 → main 14/0.
- PR #125 is now 6/0 against #121 and exact-head Backend CI #46287711285 passed (79 passed, 1 warning).
- PR #126 is now 38/8 against #125 and is the next forward-synchronization blocker. Its old CI is not evidence for a new synchronized HEAD.
- PR #145 remains OPEN / Draft at `065d2cdb79686d30e201d7d26000cb622754b253`; its exact-head Backend CI #46254913849 and Android CI #46254913865 remain successful on that separate downstream stack. The newly synchronized #121/#125 history has not yet been propagated to #126–#145.
- No main integration, physical-device verification, user-Windows LM Studio/cloud acceptance, or RTX 5060 Ti SDXL inference is claimed.


## Live P0-B model-composition synchronization — 2026-11-29

Main remains `fa790c1cfb30111463d469b00d056f107b448db2`; no product PR has been merged.

### PR #125 — durable history/memory parent

- HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525`; base branch #121 HEAD `4456fc58f86781461f5e7a7b93763577a20a29d6`; compare **6 ahead / 0 behind**.
- Exact-head Backend CI [#46287711285](https://github.com/pitgpt/project-galaxy-android/actions/runs/46287711285): **PASS — 79 passed, 1 existing Starlette/AnyIO deprecation warning**.

### PR #126 — OpenAI-compatible composition synchronized

- Previous HEAD: `fbb99039733d81299fa91bdce0737dccbb8e3f13`.
- Current base #125 HEAD: `57e1fbe9f91d951e5763fbd9f75d683865bb9525`.
- New HEAD / two-parent merge commit: `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`; parents are current #125 HEAD first and previous #126 HEAD second.
- Live branch-ref compare: **39 ahead / 0 behind**. The parent delta from the old #126 base consists only of `docs/architecture/LILA_CORE_ARCHITECTURE.md` and `docs/research/EMERGENT_FUNCTIONAL_PERSONHOOD.md`; both were added to the merge tree without replacing #126 backend code.
- Exact-head Lila Core Backend CI [#46293330272](https://github.com/pitgpt/project-galaxy-android/actions/runs/46293330272): **PASS**. Docker Compose validation, backend image build, named-volume recreation smoke and full backend suite completed; pytest: **129 passed, 1 existing Starlette/AnyIO deprecation warning**. The ephemeral test-only storage key was masked in the workflow log.
- PR #126 remains OPEN / Draft. This is branch synchronization plus CI evidence, not live provider acceptance, Android chat integration, physical-device verification, or deployment.

### Next dependency and downstream state

- PR #127 (Galaxy authenticated chat client) remains at HEAD `3507a8b35d8006febffd0e72bd81812633dd1ac0`, based on the superseded #126 HEAD. Compare against new #126: **27 ahead / 9 behind**. Its prior Android CI [#45564421154](https://github.com/pitgpt/project-galaxy-android/actions/runs/45564421154) validates only its current old HEAD, not a synchronized branch. It is the next P0-B vertical slice to reconcile.
- PR #128 (model discovery) remains at HEAD `6fd29a767e77ad65d163bf6f89f2da5fa2b0b5f2`; compare against new #126: **3 ahead / 9 behind**. Its previous Backend CI [#44848844035](https://github.com/pitgpt/project-galaxy-android/actions/runs/44848844035) is historical for that old HEAD. It follows the chat-client slice.
- PRs #129–#132 and #145 have not yet been propagated onto the new #126/#127 chain. Their earlier CI/E2E results must not be treated as validation of a future synchronized HEAD.

### Remaining P0-B/P0-C gates

- #126 now provides an HTTPX OpenAI Chat Completions-compatible adapter and FastAPI composition of encrypted SQLite history/memory with the authenticated turn API. The CI test suite verifies persistence across app recreation and a durable named Docker volume.
- #126 does not perform a live request to a configured cloud/local model. Its generic default system prompt is not a substitute for the canonical `lila.primary` identity envelope implemented downstream in #145; that identity integration still needs propagation and exact-head E2E.
- Idempotent requests are encrypted and replayable, but a reservation left pending after an ambiguous provider outcome/process crash has no automated stale-reservation reconciliation yet. It deliberately avoids an unsafe duplicate model call; recovery remains a bounded follow-up.
- The SQLite deployment remains single-instance/local-volume. Key rotation and operational backup/restore procedures are not proven by this CI.
- LM Studio live Windows validation, native Ollama/llama.cpp adapter validation on the synchronized chain, physical Android, cloud provider acceptance, RTX 5060 Ti SDXL inference and Desktop executable remain unverified.

### Safety and integration status

- PR #126 is Implemented + exact-head CI-tested in its OPEN / Draft branch; not integrated into main.
- Main, PR bases, secrets, permissions and branch protection were not changed. No force-push, history rewrite, merge of a PR, deployment, release, or user-data operation occurred.
- Agentic Runtime Phase 1 remains gated behind P0/P1 acceptance.


## Live branch synchronization — 2026-11-29 23:00 MSK

### Current refs and exact-head CI

- Main remains `fa790c1cfb30111463d469b00d056f107b448db2`.
- PR #126 HEAD `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`: Backend CI #46293330272 PASS (129 passed, 1 warning).
- PR #127 HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f`: live compare against current #126 branch ref **28 ahead / 0 behind**. Push CI #46298135533 and PR CI #46298140866 both PASS, 3/3 jobs; backend 129 passed, Android unit tests and debug APK build/upload passed. This is a separate Android chat-client branch, not the parent of #128.
- PR #128 HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63`: live compare against current #126 branch ref **4 ahead / 0 behind**. Exact-head Backend CI #46303867073 PASS: Compose validation, backend image build, named-volume recreation smoke and 145 passed / 1 warning. Discovery coverage is HTTPX MockTransport; no live runtime or chat completion is claimed.
- PR #129 HEAD `0cc2276b80eb1b51589b6c1b3340db938b0b778f`: **57 ahead / 10 behind** updated #128 (merge base `6fd29a767e77ad65d163bf6f89f2da5fa2b0b5f2`). Its previous exact-head CI #45087112853 is valid for its old head only; forward-sync and new CI are required.
- PR #130 HEAD `29f4c9ebe94a0cddc8523f65ac454252b8109416` remains 79/0 over #129; exact-head Android CI #46245391089 PASS (5/5). PR #132 HEAD `cb790efdbff1f23a66ef9cb4dbcc75fbf09587bc` remains 163/0 over #130; exact-head Android CI #46250020532 PASS (7/7). PR #145 HEAD `065d2cdb79686d30e201d7d26000cb622754b253` remains 23/0 over #132; Backend CI #46254913849 and Android CI #46254913865 PASS (7/7).
- Although #130 → #132 → #145 are aligned with their immediate parents, they still inherit the old #128 ancestry through #129. Propagate the updated #128 root sequentially and rerun exact-head CI before relying on the older downstream E2E as evidence for the refreshed stack.
- PR #143 remains 5/0 over main; Knowledge Base PR #146 before this refresh was 31/0 over main. All PRs remain OPEN / Draft; no PR was merged or closed, and no base was changed.

### Next blocker and acceptance boundary

- Next safe vertical slice: inspect PR #129 changed paths and overlap with the new #128 tree, then forward-sync #129 with a normal two-parent merge and require exact-head Backend CI. Only after that, propagate #130 → #132 → #145 in order.
- Canonical identity and ComfyUI E2E in #145 are implemented and exact-head CI-tested on the previous downstream ancestry; they are not yet revalidated on the refreshed #126/#128 ancestry.
- No physical Android, user-Windows LM Studio, live cloud provider, SDXL GPU inference, Desktop executable, production deployment or main integration is claimed.


## Live branch synchronization — 2026-11-30 00:09 MSK

### Exact-head CI and current refs

- Main remains `fa790c1cfb30111463d469b00d056f107b448db2`.
- PR #126 HEAD `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`: exact-head Backend CI #46293330272 PASS (129 passed, 1 warning).
- PR #127 HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f`: 28 ahead / 0 behind #126; push and PR Android CI #46298135533 / #46298140866 PASS (3/3 each).
- PR #128 HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63`: 4 ahead / 0 behind #126; exact-head Backend CI #46303867073 PASS (145 passed, 1 warning). Discovery remains a bounded non-generative `/models` probe; runtime contract tests use MockTransport.
- PR #129 HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`: normal two-parent forward merge, current #128 HEAD first and previous #129 HEAD `0cc2276b80eb1b51589b6c1b3340db938b0b778f` second; **58 ahead / 0 behind** #128. The 10-commit parent-side delta contained only `docs/architecture/LILA_CORE_ARCHITECTURE.md` and `docs/research/EMERGENT_FUNCTIONAL_PERSONHOOD.md`; no #129 implementation path overlapped. Exact-head Backend CI [#46309976608](https://github.com/pitgpt/project-galaxy-android/actions/runs/46309976608) PASS: **226 passed, 1 existing Starlette/AnyIO deprecation warning**, plus Compose validation, backend image build, mounted-secret validation and named-volume recreation smoke.
- PR #130 remains at `29f4c9ebe94a0cddc8523f65ac454252b8109416`: **79 ahead / 11 behind** new #129 (merge base old #129 HEAD `0cc2276b80eb1b51589b6c1b3340db938b0b778f`). Its earlier Android CI #46245391089 is valid for that old HEAD only; forward synchronization and new exact-head Android CI are pending.
- PR #132 remains 163 ahead / 0 behind its current #130 parent; PR #145 remains 23 ahead / 0 behind its current #132 parent. Both are still stale relative to the new #129 ancestry and need sequential propagation plus exact-head CI before old downstream E2E can be relied on for the refreshed stack.
- PR #146 HEAD `3bfa1365aaf27e073005c58838aec86a357f909b` remains 37 ahead / 0 behind main. Exact-head Android CI #46310244082 is terminal PASS (3/3): backend 22 passed / 1 warning, Android unit tests passed, Debug APK build/upload passed. Artifact #15329836932 is 35,629,018 bytes; GitHub archive digest `sha256:c5d06de153bfe958d8ab5b9c5599d0ee84a265ec960882c3ba78478e91777344`.
- PR #143 remains 5 ahead / 0 behind main and contains approved Agentic Runtime architecture/plan only.

### Current blocker and boundary

- Live branch ancestry is aligned through the active product chain: #116→main 14/0; #118→#116 6/0; #119→#118 8/0; #121→#119 7/0; #125→#121 6/0; #126→#125 39/0; #127→#126 28/0; #128→#126 13/0; #129→#128 58/0; #130→#129 80/0; #132→#130 164/0; #145→#132 24/0. PR #146 is 38/0 over unchanged main. PR #143 is 5/0 over main.
- PR #145 current exact-head CI is terminal PASS: Backend #46326872686 and Android #46326872679 (7/7); Android workflow ran 22m31s, below the 30-minute delay threshold. No pending/running job remains on this HEAD.
- The most recent standalone Galaxy Dev Audit available is Audit #12 (2026-11-29 22:07–22:16 MSK); it recorded 129/129 exact-head CI associations PASS at its cutoff. PR #46 remains Draft and its repository workflow is inactive until merge into main; no newer standalone audit artifact was found.
- Remaining product acceptance: physical Android SQLCipher migration/recovery, backup/restore and hardware Keystore; live LM Studio and cloud-provider request on the user's Windows/runtime; SDXL inference on RTX 5060 Ti; explicit handling of ambiguous provider outcomes remains at-most-once and non-retriable; no Desktop executable.
- GitHub repository search for a separate `pitgpt` Lila Desktop repository returned no match. PR #117 is documentation/foundation only; Desktop code remains deferred until the shared Core MVP is accepted.
- Agentic Runtime Phase 1 remains gated. No Task Store, Tool Registry, Policy Gate, Approval Workflow or execution engine is claimed.
- Main remains `fa790c1cfb30111463d469b00d056f107b448db2`. All product PRs remain OPEN / Draft; no PR was merged or closed, no base changed, and no deployment, release, secret/permission change, force-push or user-data operation occurred.


## Latest Core encrypted SQLite backup/restore slice — 2026-12-02

- Draft PR #147 adds operator-initiated SqliteLilaStore.create_backup() and SqliteLilaStore.restore_backup() to the existing Core store; no second database, service or backup worker is introduced.
- Backup uses SQLite's online backup API to include committed WAL state, normalizes the snapshot to a single DELETE-journal file, and publishes the database plus an HMAC-authenticated sidecar manifest. The manifest contains only format/schema metadata, creation time, byte size and SHA-256 digest; its signing key is derived from the storage key and is never persisted.
- Restore verifies manifest authentication, the database digest, SQLite integrity_check, foreign-key constraints, schema version and the existing storage-key check. It writes only to a new, non-existing destination and never replaces the live database.
- Regression cases cover WAL snapshot/reopen, encrypted history and memory recovery with owner isolation, private file modes, wrong-key rejection, manifest/database tampering, destination no-overwrite and insecure-directory rejection.
- Operational boundary: this is a backend recovery primitive, not a public route or scheduled/off-site backup service. The separate image/media database and Redis state are outside this snapshot. A production restore drill and retention/replication policy remain open.
- Read exact-head Backend CI from the current #147 branch tip; results from superseded commits must not be transferred. PR #147 remains OPEN / Draft and is not merged into main.



## Atomic no-replace Core backup/restore publication — 2026-12-02

- The previous #147 HEAD `3be98ab9f9b2d9780bdf3f8e5790889bfc93a6b8` completed exact-head Backend CI successfully: PR run [#46918992052](https://github.com/pitgpt/project-galaxy-android/actions/runs/46918992052) and push run [#46918975986](https://github.com/pitgpt/project-galaxy-android/actions/runs/46918975986). The regression suite reported 420 passed, 4 skipped, 1 warning; authenticated Ollama, llama.cpp and LM Studio service-level E2E each passed in their dedicated runtime step.
- The current slice removes the TOCTOU overwrite window in Core SQLite backup/restore. Same-directory hard-link publication atomically fails if a competing writer creates the final database or manifest after preflight. There is no fallback to `os.replace`.
- Rollback removes only a path whose device/inode still matches the temporary file created by this operation. Temporary links are removed before the containing directory is fsynced.
- Three regressions inject a competing writer at backup database, backup manifest and restore destination publication. They require `FileExistsError`, preserve the competing file byte-for-byte and verify temporary files are cleaned.
- The new commit's exact-head Backend CI is pending at commit time; results from the previous SHA are not transferred. PR #147 remains OPEN / Draft and is not merged.
- Android and Windows remain **DEFERRED / NOT TESTED**. Off-site retention, media/Redis backup and a production restore drill remain separate operational gaps.


**Backup compatibility caveat (schema v12):** live SQLite databases at schema v11 migrate to v12, but the current signed-manifest validator still requires `schema_version == 12`. Existing v11 backup artifacts are therefore not yet restore-compatible. The next P0 recovery slice must add authenticated v11 backup migration before publication, preserving no-overwrite semantics.


## P0 backup compatibility implementation — 2026-12-03

Draft PR #147 adds authenticated restore-time migration for schema-v11 backup artifacts. The original signed manifest, digest/size, SQLite integrity, schema shape and storage-key check are verified first. Only an exclusive private temporary copy is migrated by the existing v11→v12 store initialization; the source backup is left unchanged. The migrated destination is fully rechecked for v12 schema, encrypted record authentication, transcript chain and seals, then published through the existing atomic no-replace path.

Regression added: `test_restore_authenticated_v11_backup_migrates_isolated_copy_to_v12`, covering source immutability, readable restored history, v12 schema/seals and temporary-file cleanup. Exact-head Backend CI is pending; no pass is claimed yet. This does not close store-wide anti-rollback, media/Redis backup or operational restore-drill requirements.


## Live backend restore fix — 2026-12-03

- Latest available completed Galaxy Dev Audit in this Knowledge Base is #24 (2026-12-02 20:29–20:32 MSK); this run rechecked current PR refs and CI directly.
- PR #147 remains OPEN / Draft, base PR #145 exact SHA `571e19f814e35d606ab7698dc089a1aa55e3f398`. Current code HEAD for this run: `1e21ed326590ad5fb211e534328ea308b2d3c0c4`.
- Previous exact-head Backend CI [#47048698769](https://github.com/pitgpt/project-galaxy-android/actions/runs/47048698769) failed in the full backend regression suite: 430 passed, 4 skipped, 1 failed. The sole failure was authenticated v11 backup restore; `_restore_backup_sync` invoked async `initialize()` without awaiting it, leaving the temporary migration copy at schema 11. CI also emitted the coroutine-not-awaited RuntimeWarning.
- Fix `1e21ed3` uses the existing `_ensure_initialized_sync()` from the restore worker thread, then verifies schema v12, encrypted records and transcript seals before publication. The existing v11 restore regression covers preservation of source backup/manifest and restored conversation history.
- New exact-head Backend CI for `1e21ed3` has not been surfaced yet; Backend/Core tested and exact-head CI are therefore PENDING, not PASS.
- No merge, main/base update, deployment, release, permission, protection or secret changes. Android and Windows remain DEFERRED / NOT TESTED.


## LM Studio CI repair — 2026-12-03

- Latest relevant Backend CI run [#47084597811](https://github.com/pitgpt/project-galaxy-android/actions/runs/47084597811) is terminal failure. Regression suite and authenticated Ollama/llama.cpp E2E passed; LM Studio import succeeded but resolver failed because llmster normalized GGUF filename casing.
- Implemented exact full-path casefold matching in existing LM Studio resolver and added a regression fixture with lowercase GGUF filename. Short aliases and ambiguous matches still fail closed.
- Code `b73538cf87bfa230c80d8eeaf2ecb225905550af`; test `cdc3ed0bcc6c2204d314012662a0ebe04dbafe1d`; component KB `7bfc0d939b874a9c5454150068971c0b41964537`. Exact-head Backend CI pending.
- PR #147 remains OPEN / Draft. Main/base unchanged. Android and Windows DEFERRED / NOT TESTED.


## Current backend/Core blocker — LM Studio headless CI repair (2026-12-03)

- PR #147 remains OPEN / Draft, base PR #145. The last observed code HEAD before this repair was `fec93cc32ca2e9b234d422c3ca0215fde9757520`; exact-head Backend CI [#47124407443](https://github.com/pitgpt/project-galaxy-android/actions/runs/47124407443) failed only at LM Studio setup after model import/checksum succeeded. Regression suite, authenticated Ollama and llama.cpp E2E passed.
- Root cause: `lms ls --json` returned no entry matching the expected full GGUF path, so strict path resolver found zero. CI harness now verifies and loads the imported model by its absolute path under the LM Studio models directory, preserving the stable API identifier for E2E.
- Workflow and Knowledge Base updates are in the same PR branch. Exact-head Backend CI for the resulting commit chain is required; no pass is claimed yet.
- Android/Windows remain **DEFERRED / NOT TESTED**. Main/base unchanged; no merge or deployment.
