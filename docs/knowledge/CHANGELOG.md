## 2026-12-03 — preserve authenticated provenance across legacy restore

- Extended the existing schema-v11-to-v12 backup/restore regression to assert the restored assistant turn retains its provider/model metadata row and the 32-byte turn-metadata HMAC, alongside the rebuilt transcript seal and original conversation messages.
- This guards against a migration that restores readable history but silently drops authenticated model-selection provenance.
- Test commit: [fe41cb52](https://github.com/pitgpt/project-galaxy-android/commit/fe41cb52d1e59da4c4ab28ff80d3727ae6313978).
- Exact-head Backend CI on the new test commit is pending; prior runs on the preceding code/test SHAs are not transferred.
- PR #147 remains OPEN / Draft. Android and Windows remain DEFERRED / NOT TESTED.

## 2026-12-03 — Authenticated transcript completeness

- Added SQLite schema v12 per-conversation HMAC chains and authenticated transcript heads.
- Added fail-closed checks on history reads, normal/idempotent appends, backup, and restore.
- Added v11 migration backfill and regressions for middle deletion, tail truncation, missing seals, and legacy sequence preservation.
- Code commit: [`dc07dd4476b7`](https://github.com/pitgpt/project-galaxy-android/commit/dc07dd4476b7a91aec9ff1c5fa10682c395b90e2). Exact-head Backend CI: [#46975672977](https://github.com/pitgpt/project-galaxy-android/actions/runs/46975672977) (status must be checked separately).
- Remaining limitations: no whole-database anti-rollback, no whole-conversation deletion inventory, and no memory-row deletion inventory.

# Knowledge Base Changelog

## 2026-12-02 — prevent backup/restore destination races

- Replaced racy `lexists() + os.replace()` publication with same-directory atomic hard-link create-if-absent for the Core backup database, signed manifest and restored database.
- A competing writer that creates a destination after preflight now wins safely: publication raises `FileExistsError` and preserves the competing bytes. No clobbering fallback exists.
- Rollback is device/inode-scoped and removes only files published by the current operation. Temporary links are removed before directory fsync.
- Added three race-injection regressions for backup database, backup manifest and restore destination; exact-head Backend CI for this change is pending.
- Previous exact-head Backend CI on `3be98ab9…` passed (420 passed, 4 skipped, 1 warning), including authenticated live Ollama, llama.cpp and LM Studio service E2E. Those results are not transferred to the new commit.
- PR #147 remains OPEN / Draft; Android and Windows remain DEFERRED / NOT TESTED.


## 2026-12-02 — authenticate persisted turn-provenance metadata

- SQLite schema v11 adds lila_messages.turn_metadata_mac, a domain-separated HMAC binding the assistant message to its owner, conversation, sequence, provider/model selection, explicit fallback provenance and identity revision.
- The MAC is written atomically with the provenance row, checked before paginated history returns metadata and included in the encrypted-record sweep used by backup/restore. Deleting the provenance row while leaving its message MAC is detected.
- Schema v10→v11 migration adds the column and backfills existing metadata once. Legacy v10 rows had no authenticator; the migration authenticates their current values and cannot prove whether they were altered before the upgrade.
- Four regressions cover history tampering, metadata-row deletion, v10 migration and restore rejection after a test recomputes the outer manifest.
- Initial attempt [#46915957889](https://github.com/pitgpt/project-galaxy-android/actions/runs/46915957889) failed 22 regressions (398 passed, 4 skipped) due to a verifier attached to the recent-context query instead of the provenance-returning history query and incomplete pre-v11 migration fixtures. Commit [063ebb08](https://github.com/pitgpt/project-galaxy-android/commit/063ebb08fbfabfdc9c8c59b7f83727cd8f3533a2) corrected the query placement and fixtures.
- Exact-head Backend CI [#46916423884](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916423884) and [#46916416117](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916416117) both PASS: 420 passed, 4 skipped, 1 warning. Authenticated live E2E passed against Ollama, llama.cpp and LM Studio.
- This remains SQLite-level provenance integrity. It is not a tamper-evident append-only event chain and does not cover image/media storage, Redis state or off-site backup retention. Android/Windows remain DEFERRED / NOT TESTED.


## 2026-12-02 — authenticated Core SQLite backup and restore

- Added operator-initiated, WAL-aware encrypted Core database snapshots using SQLite's online backup API. The snapshot is normalized to a self-contained DELETE-journal database and accompanied by a bounded HMAC-authenticated manifest with a SHA-256 digest and schema metadata.
- Restore verifies the manifest, database digest, SQLite integrity and foreign-key checks, schema version and existing storage-key check, then writes only to a new destination. Existing/live files are never overwritten.
- Added regressions for encrypted history and memory recovery, owner isolation, WAL snapshots, private file modes, wrong-key/tamper rejection, no-overwrite and insecure-directory rejection.
- The first exact-head run #46895936231 found a missing os import in one tamper test after 402 tests passed and 4 were skipped; the import is corrected in the follow-up revision. The current exact-head result must be read from PR #147 checks.
- The operator API does not schedule backups and does not include the separate image/media store or Redis. No off-site retention or production restore drill is claimed.



## 2026-12-02 — resolve LM Studio imported model key non-interactively

- Exact-head Backend CI [#46873078540](https://github.com/pitgpt/project-galaxy-android/actions/runs/46873078540) passed the full backend regression suite, authenticated Ollama E2E and authenticated llama.cpp E2E, but failed at LM Studio loading because the workflow passed a Hub repository slug instead of the local model key returned by `lms ls`.
- Added `backend/scripts/resolve_lmstudio_model_key.py` and six regressions. The resolver selects exactly one LLM by the pinned imported GGUF path and fails closed on missing/ambiguous matches.
- Updated the Backend CI to parse `lms ls --json` and load its actual `modelKey`; the stable OpenAI-compatible API identifier and loopback binding are unchanged.
- References: [LM Studio `lms ls`](https://lmstudio.ai/docs/cli/local-models/ls), [`lms load`](https://lmstudio.ai/docs/cli/local-models/load), [`lms import`](https://lmstudio.ai/docs/cli/local-models/import). The GGUF remains pinned to revision `d8dc53377e0d212b0f11bcdd11a887f2d5a441f7` with SHA-256 `4ab6ab538aa4b9c9e4acab5795eb3c0c9e4453a775af740f57b985c79a5ed95f`.
- The corrected exact-head Backend CI must still complete before LM Studio is marked tested. Android and Windows remain DEFERRED / NOT TESTED.

## 2026-12-02 — switch LM Studio E2E provisioning to pinned GGUF import

- The first exact-head attempt [#46868559434](https://github.com/pitgpt/project-galaxy-android/actions/runs/46868559434) failed because an unqualified `lms get` search returned `No staff picks found`.
- The second attempt [#46871214343](https://github.com/pitgpt/project-galaxy-android/actions/runs/46871214343) used a qualified Hub slug but llmster could not resolve it as an LM Studio Hub artifact. The LM Studio E2E was skipped in both attempts.
- Both exact-head runs passed the complete backend regression suite and authenticated live Ollama and llama.cpp E2E. Neither is evidence of live LM Studio chat.
- The workflow now downloads `Qwen2.5-0.5B-Instruct-Q4_K_M.gguf` from pinned Hugging Face revision `d8dc53377e0d212b0f11bcdd11a887f2d5a441f7`, checks SHA-256 `4ab6ab538aa4b9c9e4acab5795eb3c0c9e4453a775af740f57b985c79a5ed95f`, imports it with the documented `lms import --user-repo ... --copy --yes` flow and loads the repository under the stable API identifier.
- References: [LM Studio `lms import`](https://lmstudio.ai/docs/cli/local-models/import), [LM Studio `lms load`](https://lmstudio.ai/docs/cli/local-models/load), [pinned GGUF file and SHA-256](https://huggingface.co/lmstudio-community/Qwen2.5-0.5B-Instruct-GGUF/blob/d8dc53377e0d212b0f11bcdd11a887f2d5a441f7/Qwen2.5-0.5B-Instruct-Q4_K_M.gguf).
- The corrected exact-head Backend CI must still prove model discovery, authenticated chat, restart persistence and owner isolation. Android and Windows remain DEFERRED / NOT TESTED.

## 2026-12-02 — add review-only Memory Engine consolidation planner

- Inspected the existing typed memory contracts, encrypted HMAC lexical index, metadata ranking, encrypted vector cache, bounded historical keyset retrieval, durable explicit backfill, corrections and typed links; no consolidation planner existed.
- Draft PR #145 adds immutable `MemoryConsolidationProposal` / `MemoryConsolidationPlan` contracts and `SemanticMemorySearch.propose_consolidation` over at most 128 already-indexed owner/profile-scoped candidates.
- The planner proposes normalized exact-text duplicates or high-similarity overlaps only when memory types and validity intervals are compatible and no direct link already exists. Superseded and future-valid records are excluded.
- It makes no embedding-provider request and performs no write, link creation, correction, merge or deletion. Every proposal requires review and is marked `mutation_applied=false`.
- Four regression tests cover exact duplicates/no provider egress, semantic-overlap threshold/truncation, filter rules and real SQLite owner isolation.
- Backend exact-head CI [#46843821691](https://github.com/pitgpt/project-galaxy-android/actions/runs/46843821691) PASS: 391 passed, 2 skipped, 1 existing warning. Android exact-head CI [#46843821692](https://github.com/pitgpt/project-galaxy-android/actions/runs/46843821692) remains IN PROGRESS.
- PR #145 and PR #146 remain OPEN / Draft. Main is unchanged; no physical Android or user-Windows verification is claimed.

## 2026-12-02 — fix duplicate Compose content root in live memory E2E

- Exact-head Android CI [#46792389928](https://github.com/pitgpt/project-galaxy-android/actions/runs/46792389928) on superseded HEAD `967a06a8566067e0629df879c8ce32ed6b9a83e9` failed in Live Android/Core E2E with `IllegalStateException: Cannot call setContent twice per test!`; the failure was caused by calling `composeRule.setContent { }` in the test's `finally` after the initial content root was already installed.
- Commit [`069da4e`](https://github.com/pitgpt/project-galaxy-android/commit/069da4e14dd9adac9a4900c92e6697eaa50527e3) removes the second `setContent` call. Cleanup now toggles the existing screen visibility state to false and waits for Compose to become idle, retaining one content root.
- The screen-recreation instrumentation regression now exercises the same state-based unmount path.
- New exact-head Android CI [#46808059861](https://github.com/pitgpt/project-galaxy-android/actions/runs/46808059861) and Backend CI [#46808059947](https://github.com/pitgpt/project-galaxy-android/actions/runs/46808059947) are IN PROGRESS on `069da4e`; no PASS is claimed before terminal status.
- PR #145 remains OPEN / Draft; no merge, main change, physical-device verification or user-Windows verification is claimed.


## 2026-12-02 — bounded retry for the verified SQLCipher Maven Central resolution miss

- PR #145 superseded HEAD 3a32dd4e Android CI [#46781319166](https://github.com/pitgpt/project-galaxy-android/actions/runs/46781319166) failed instrumentation dependency resolution: Gradle reported that the exact pinned net.zetetic:sqlcipher-android:4.20.0 POM could not be found at Maven Central. The Live Android/Core E2E job remained in progress at the last poll.
- The dependency coordinate/version is confirmed by Zetetic's official Community Edition and migration documentation. No version downgrade or alternate repository was introduced.
- Commit [#2c3c8bb9](https://github.com/pitgpt/project-galaxy-android/commit/2c3c8bb920b47d7cf96a5a5037de35a868a3a736) adds a bounded retry only for the exact published SQLCipher 4.20.0 POM miss; commit [#e30a34ad](https://github.com/pitgpt/project-galaxy-android/commit/e30a34ad3bfb2e428b7b927af6f23f0ae312687f) adds shell regressions for transient recovery, persistent three-attempt failure and immediate failure for unrelated missing artifacts.
- The previous compiler bytecode-size issue is separately addressed in [#3a32dd4e](https://github.com/pitgpt/project-galaxy-android/commit/3a32dd4e74bf6210dae167822c84dcf81e2f1bbe) by splitting the large suspend test and adding the missing Room MIGRATION_6_7 to the independent reopen builder.
- Exact-head Backend CI [#46781750712](https://github.com/pitgpt/project-galaxy-android/actions/runs/46781750712) and Android CI [#46781750471](https://github.com/pitgpt/project-galaxy-android/actions/runs/46781750471) are PENDING on e30a34ad; no current-head success is claimed.
- PR #145 remains OPEN / Draft. No merge, main change, physical-device verification or user-Windows verification is claimed.


## 2026-12-02 — split live Android/Core E2E suspend scenarios after bytecode-size failure

- PR #145 superseded HEAD 341f0142f68bed31bfd8ffe24e29774167ae305a exact-head Android CI [#46773460138](https://github.com/pitgpt/project-galaxy-android/actions/runs/46773460138) completed FAIL: Kotlin emitted MethodTooLargeException for the large suspend test method; instrumentation and live E2E did not execute.
- Commit [#3a32dd4e](https://github.com/pitgpt/project-galaxy-android/commit/3a32dd4e74bf6210dae167822c84dcf81e2f1bbe) splits the test into a small orchestrator and separate suspend scenario methods for Ollama chat, llama.cpp switching, explicit fallback, memory backfill, ComfyUI image persistence and encrypted database reopen.
- The independent SQLCipher reopen test now includes Room MIGRATION_6_7, matching database schema v7 and the persisted identity-revision column.
- Exact-head Backend CI [#46781319081](https://github.com/pitgpt/project-galaxy-android/actions/runs/46781319081) and Android CI [#46781319166](https://github.com/pitgpt/project-galaxy-android/actions/runs/46781319166) are PENDING on 3a32dd4e; no success is claimed before terminal status.
- PR #145 remains OPEN / Draft. No main integration, merge, physical-device verification or user-Windows verification is claimed.




## 2026-12-02 — instrument Android memory backfill lifecycle

- PR #145 commit [1a0aeec6](https://github.com/pitgpt/project-galaxy-android/commit/1a0aeec6e542ef06872b5f1e1aa7a40d123b2257) adds `LilaMemorySettingsScreenInstrumentedTest` with three Compose emulator tests.
- The tests verify GET-only screen entry, one explicit bounded POST, status restoration after screen recreation without an automatic second batch, and disabled batch execution for BUSY/COMPLETE.
- Tests use a fake request function; no real embedding provider is invoked. Previous HEAD `aad7485a` exact-head Backend/Android CI passed; new HEAD CI [#46767466092](https://github.com/pitgpt/project-galaxy-android/actions/runs/46767466092) and [#46767466078](https://github.com/pitgpt/project-galaxy-android/actions/runs/46767466078) is still running.
- PR #145 and #146 remain OPEN / Draft; main is unchanged and no physical-device verification is claimed.


## 2026-12-01 — isolate memory backfill control from chat quota

- PR #145 commit [a55b7643](https://github.com/pitgpt/project-galaxy-android/commit/a55b7643a170f562751f87d1e3be7cc5a971b0c6) adds a separate owner-keyed API/control limiter for GET/POST `/v1/lila/memory/vector-backfill`: 30 requests/minute and 1,440/day, using Redis namespace `galaxy:lila:memory-backfill-api` in production.
- Backfill status and batch control no longer consume the ordinary chat-turn quota. POST still uses the separate provider-egress budget (1 batch/minute, 32/day); busy/complete responses consume only the API/control budget.
- Added regressions for chat-quota independence, separation of API/control and embedding budgets, and sanitized rate-limit responses.
- Previous exact-head `bc462bc4` Backend CI #46731830171 and Android CI #46731830190 passed (7/7); the new `a55b7643` requires its own exact-head CI.
- No schema migration, automatic worker, Android UI, production backfill, merge or target-environment verification is claimed.

## 2026-12-01 — authenticated and budgeted memory backfill control

- PR #145 commits [44ee6f38](https://github.com/pitgpt/project-galaxy-android/commit/44ee6f38218da4aef28c3f578150114876a0bce2) and [bc462bc4](https://github.com/pitgpt/project-galaxy-android/commit/bc462bc432ed82458116829755e33b3a98dc0382) add owner-authenticated progress/run routes and a non-sensitive SQLite status projection to the existing Memory Engine.
- GET reports progress without provider egress. POST executes one batch of up to 16 records and uses a separate owner budget (1/minute, 32/day); completed/active leases are idempotent.
- Exact model output dimension is operator-configured through `LILA_MEMORY_EMBEDDING_DIMENSIONS`; no default is guessed. Backfill fails closed when it is absent while normal semantic retrieval remains available.
- Added API auth/owner/restart/budget tests, SQLite lease/status recovery tests and deployment configuration validation. Exact-head Backend CI #46731830171 and Android CI #46731830190 are IN PROGRESS; no current-HEAD PASS is claimed.
- Prior HEAD `54d36206` completed Backend CI #46718605659 (375 passed, 2 skipped) and Android CI #46718606156 (7/7). No merge, automatic worker, production backfill or physical-device verification is claimed.


## 2026-12-01 — durable owner-scoped semantic memory backfill

- PR #145 commit [54d36206](https://github.com/pitgpt/project-galaxy-android/commit/54d36206b31770c559c0a6644e505eae3c62e23a) adds SQLite schema v10 checkpoint storage, keyed leases, bounded 16-record batches and restartable backfill through the existing SemanticMemorySearch/SqliteLilaStore.
- Checkpoints contain HMAC-derived owner/profile/cursor/lease data only. Vectors continue to use the existing AES-GCM/HMAC persistence path. Memory mutations reset progress and invalidate stale claims.
- Added restart/resume, lease-expiry, stale-claim, owner-isolation, ciphertext-privacy and v9→v10 migration regressions.
- Exact Backend CI [#46718605659](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718605659) PASS (375 passed, 2 skipped, 1 warning). Exact Android CI [#46718606156](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718606156) was still in progress at documentation time.
- Backfill remains explicit and bounded; no automatic worker, real-provider bulk run, production migration, merge or physical-device verification is claimed.

## 2026-12-01 — bounded keyset pagination for historical semantic retrieval

- PR #145 commit [13846aee](https://github.com/pitgpt/project-galaxy-android/commit/13846aee6f3bf8f9dfc1f73cf63ede68632f5d74) adds a typed, redacted keyset cursor and immutable page contract to the existing encrypted memory store.
- SQLite reads at most 128 indexed historical vectors per page, using limit+1 to signal continuation and an owner/profile-bound HMAC cursor. Semantic search follows at most three pages (384 historical candidates per query), validates cursor progress and duplicate IDs, and keeps the existing recent 31-record window.
- Added regressions for second-page retrieval, cursor non-advancement, multi-page SQLite completeness, and cross-owner/cross-profile cursor rejection.
- Exact-head Backend CI [#46710079174](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079174) passed (371 passed, 2 skipped, 1 existing warning). Exact-head Android CI [#46710079171](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079171) is still in progress; instrumentation and full live Android/Core E2E have not yet reached terminal status.
- The scan remains bounded; no full-history scan, automatic embedding backfill, consolidation, merge or target-device verification is claimed.

## 2026-12-01 — bounded historical semantic retrieval

- PR #145 commit [`94150b4`](https://github.com/pitgpt/project-galaxy-android/commit/94150b4b897a34cfd3ec93fc694293f3610c1dc9) adds one bounded page (up to 128) of already-indexed historical vectors to the existing owner-scoped semantic search.
- Historical candidates are loaded only for the authenticated owner and exact embedding profile; memory/vector ciphertext, source HMAC, resource key, AAD, schema and dimensions are validated before ranking. Recent 31-record backfill behavior remains bounded and unchanged.
- Regression tests cover historical retrieval beyond the recent window, owner isolation, empty recent windows, temporal/status filters and the page limit. Old unindexed records are not automatically embedded; full pagination, background backfill and consolidation remain open.
- Exact-head CI for `94150b4` has not yet been observed. Previous HEAD `1bb09b3` passed Backend CI #46678230236 and Android CI #46678230178 (7/7). No merge or target-environment verification is claimed.

## 2026-12-01 — encrypted persistent semantic vector index

- PR #145 HEAD `1bb09b30fe83d9f7bde9fcb91be4e4cb92be59bd` adds schema 9 encrypted owner-scoped vector persistence to the existing `SqliteLilaStore`.
- Embedding profiles are HMAC-bound to provider type, endpoint fingerprint, configured model ID and dimensions; vector payloads are AES-GCM encrypted. Updates invalidate vectors and stale backfill is rejected transactionally. Semantic retrieval reuses vectors across restarts and lazily backfills only the bounded recent candidate window (31 records).
- Regression tests cover owner isolation, encrypted persistence, restart reuse, model-version separation, stale updates, tamper detection and schema 8→9 migration.
- Backend exact-head CI [#46678230236](https://github.com/pitgpt/project-galaxy-android/actions/runs/46678230236) passed (366 passed, 2 skipped, 1 warning). Android exact-head CI [#46678230178](https://github.com/pitgpt/project-galaxy-android/actions/runs/46678230178) is still in progress. No merge or target-device verification is claimed.

## 2026-12-01 — bounded semantic memory retrieval

- PR #145 HEAD `6344c10c0de3864818a2e7f89d5e8fa2137137e0` adds OpenAI-compatible and Ollama embedding adapters, bounded vector validation, owner-scoped recent candidate loading and hybrid lexical/semantic ranking.
- Semantic search is optional and operator-configured. It embeds the query plus at most 31 recent encrypted owner records per request; vectors are not persisted. Cloud embedding endpoints require HTTPS; local endpoints reuse the existing provider egress restrictions.
- Backend exact-head CI #46653322573 passed (360 passed, 2 skipped). Android exact-head CI #46653322560 remains in progress. No merge or target-device verification is claimed.


## 2026-12-01 14:43 MSK — bounded associative memory retrieval

- Extended existing Lila Core context assembly to follow a bounded one-hop set of typed memory links using authenticated owner-scoped reads.
- Excluded `supersedes` edges, superseded targets and future-valid targets; preserved explicit `contradicts` relations; prevented duplicate/direct-result repetition and recursive expansion.
- Updated OpenAI-compatible and native Ollama prompt serialization to carry the same untrusted association envelope without exposing internal memory IDs.
- Added regression coverage for owner scoping, missing targets, temporal validity, traversal bounds and provider prompt shape.
- PR #145 current HEAD: `d47197fc896db5bcd32ea95c9ce2cd89bab0df00`, 44/0 over #132; exact-head Backend/Android CI is pending. PR #146 remains Draft; its new documentation HEAD requires exact-head CI.


## 2026-12-01 10:47 MSK — metadata-aware encrypted memory retrieval

- Rechecked the latest completed Galaxy Dev Audit #14 (08:24 MSK); Audit #15 was still in progress at 10:31 MSK. Rechecked PR #129/#130/#132/#145/#146 refs and exact-head CI for the active product chain.
- Extended existing Draft PR #145 on branch `feature/lila-core-identity-snapshot` with commit `ff9d29830eaadd137f02ab67e65aca9559fc1416`; live compare is 32 ahead / 0 behind current #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`.
- Added deterministic metadata-aware memory reranking to the encrypted owner-scoped SQLite store. Lexical relevance remains 85% of the score; status/confidence/importance supply the remaining 15%. Future-valid records are excluded from current context; expired records remain searchable with a lower score.
- Added three regression tests for metadata ordering, lexical dominance and temporal validity. Existing HMAC token indexing, owner isolation, ciphertext storage and bounded candidate/decryption limits are retained; no database schema migration was needed.
- Updated the architecture explanation in #145 and the component/status/source/changelog records in this Knowledge Base branch. FTS5 is explicitly not introduced: plaintext FTS would expose search terms outside the ciphertext; any future FTS5 path must use opaque HMAC tokens and pass privacy/performance review.
- Exact-head Backend CI [#46601182651](https://github.com/pitgpt/project-galaxy-android/actions/runs/46601182651) passed: 333 passed, 2 skipped, 1 upstream deprecation warning. Exact-head Android CI [#46601182649](https://github.com/pitgpt/project-galaxy-android/actions/runs/46601182649) was still pending at the snapshot (2/6 jobs completed successfully, 4 running).
- PRs remain OPEN / Draft. No merge, main change, base retarget, force-push, deployment, release, secret/permission change, user-data operation or device verification occurred.

## 2026-12-01 08:03 MSK — P0-B retry reconciliation exact-head refresh

- Rechecked the latest available Galaxy Dev Audit (#13, 06:44 MSK), active PR metadata, live branch ancestry, and exact-head GitHub Actions for the current product chain. No newer Audit #14 report was found in the current run context.
- Confirmed PR #145 HEAD `74c939c72a5f4aa731c066724058dd83bef50917` is OPEN / Draft and 29 ahead / 0 behind #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`.
- Exact-head Backend CI #46573431893 passed 1/1 and Android CI #46573431636 passed 7/7. The Android workflow took 29m52s and Live Android/Core E2E 27m55s, both below the 30-minute threshold.
- Recorded the separate per-user status-read limiter and Redis namespace `galaxy:lila:turn-status`, plus the regression proving a completed turn can be recovered after POST 429 without a second model call.
- Revalidated active branch ancestry: #125→#121 6/0; #126→#125 39/0; #128→#126 4/0; #129→#128 58/0; #130→#129 80/0; #132→#130 164/0; #145→#132 29/0; #146→main 48/0.
- No product code was changed in this Knowledge Base refresh; no PR was merged/closed, no base or repository setting changed, and no secret, deployment, release or user data was touched. Physical Android, live Windows LM Studio/cloud provider and SDXL GPU acceptance remain open.


## 2026-12-01 — Android chat branch selection and live-state refresh

- Rechecked the latest Galaxy Dev Audit, live PR heads, active branch ancestry and exact-head workflow runs.
- Selected PR #130 as the canonical Android chat/provider integration branch for the active #129→#130→#132→#145 chain. PR #127 remains a parallel OPEN/Draft branch; its overlapping chat/history paths and tests were compared with #130. No merge, close, rebase or base retarget was performed.
- Recorded the live divergence (#127→#130: 116 ahead / 2 behind), inspected the shared source/test surface, then reviewed both #127-only commits: CI branch-filter change plus merge commit; no unique Kotlin/backend product code remains in the net delta.
- Refreshed current exact-head CI evidence and preserved the target-environment gates: physical Android/Keystore/backup, live Windows LM Studio/cloud provider, and RTX 5060 Ti SDXL inference.
- Corrected the current #132 job count from 6 to 7 completed successful jobs based on the live job listing for run #46320982330.
- No product code or main branch changed. This is a state/branch-selection update on the existing Knowledge Base Draft branch. The current docs-only HEAD `356e26e5693cd37a8f001a8bd8d03c7f51053a38` has no exact-head workflow run; the preceding HEAD `548ca181...` passed Android CI #46333072223 3/3.


## 2026-11-28 — Initial Knowledge Base

- Added the repository-native wiki entry point under docs/knowledge.
- Recorded the main baseline and separated implementation in main from work in open Draft PRs.
- Added the architecture map, feature status register and mandatory development/update procedure.
- Added component notes for Android, backend, Lila Core, image generation and Lila Desktop.
- Added ADRs for canonical identity, Agentic Runtime ownership and the Desktop client boundary.
- Added exact SHA / CI evidence for selected active PRs and recorded the current PR #145 identity-integration blocker.
- Added source register and rules for keeping knowledge synchronized with code and CI.

Initial snapshot base: main commit fa790c1cfb30111463d469b00d056f107b448db2.

## 2026-11-28 — CI snapshot refresh

- Refreshed the PR #132 integration status after Android CI run #1028 reached terminal success: 7/7 jobs passed, including the live Ollama + llama.cpp + ComfyUI Android companion E2E.

- Added a root README entry point to the Knowledge Base and reconciled legacy backend/voice/rate-limiter wording with the inspected main source.

## 2026-11-28 — P0-B identity projection and live Android/Core acceptance

- Updated the PR #145 snapshot after exact HEAD c3114feadd7884911fca5cb8c794fb63e5255d04.
- Recorded the Android authenticated remote identity repository, strict turn identity metadata and provider-switch identity revision checks.
- Backend CI #161 passed (320 passed, 2 skipped, 1 warning); Android CI #1042 passed 7/7 jobs, including API 33 live Android/Core E2E with Ollama, llama.cpp, explicit fallback, same-conversation ComfyUI CPU image persistence, SQLCipher/WAL reopen and APK build.
- Recorded the 34m10s workflow duration and confirmed no job remained stuck; the long live E2E and final 55-second APK build completed successfully.
- Explicitly retained the limitations: no physical Android, user-Windows LM Studio, SDXL GPU inference, per-message Room identity-revision persistence or Desktop executable verification.


## 2026-11-29 — P0-B identity revision persistence and final exact-head CI

- Refreshed PR #145 to HEAD `941ca2d42ada829a3fe54d2836dbbb61d5c2f87c`, 20 ahead / 0 behind base #132.
- Added Core SQLite durable identity revision (schema 7→8), server-owned canonical/legacy provenance and Android encrypted Room per-assistant-message identity revision (schema 6→7), including legacy NULL preservation and remote-history reconciliation.
- Backend CI #168 passed: 325 passed, 2 skipped, 1 deprecation warning.
- Android CI #1050 passed 7/7 jobs, including 66 instrumentation tests, Live API 33 Android/Core E2E with Ollama and llama.cpp, explicit fallback, same-conversation ComfyUI CPU job, SQLCipher/WAL reopen and encrypted image readback.
- The Live Android/Core E2E took 33m17s and the full Android workflow 34m55s, exceeding the 30-minute threshold but completing successfully; no job remains pending.
- Updated P0-A/P0-B/P0-C/P1 acceptance state. Physical Android, Windows LM Studio, SDXL GPU and Desktop executable remain unverified; PRs are Draft and main is unchanged.


## 2026-11-29 — live branch-topology reconciliation

- Refreshed `PROJECT_STATE.md` from the current GitHub PR heads, base refs, compare results and exact-head workflow runs.
- Corrected the stale #124 comparison: current #124 → #123 is 5 ahead / 8 behind, not 5 / 0. Recorded #118 → #116 at 5 / 2 and #116/#117 → main at 13 / 1 and 6 / 1.
- Recorded that #124 is an older, partially superseded SQLCipher migration-test branch; no branch synchronization or PR retargeting was performed.
- Verified terminal exact-head success for the reviewed P0/Core/SQLCipher dependency heads and updated PR #146's description with the current evidence.
- PR #146 remains Draft; no product code, main, user data or repository settings changed.


## 2026-11-29 — P0-B canonical identity screen and exact-head CI

- Extended existing Draft PR #145 with a read-only GalaxyHome entry to the canonical `lila.primary` identity screen. The screen uses the existing authenticated repository, displays the Core-owned snapshot/revision and communication/safety fields, and never falls back to local CharacterProfile data.
- Added Compose instrumentation coverage for successful rendering and fail-closed error handling, diagnostic redaction and retry. The previous compile failure in this test was corrected by replacing an unavailable Compose absence matcher with semantics-tree assertions.
- Current PR #145 HEAD `47ecaf36fe0fd0698be40f71458fbf4bbcfc4265`, 22 ahead / 0 behind PR #132.
- Backend CI #170 passed (325 passed, 2 skipped, 1 deprecation warning). Android CI #1060 passed 7/7 jobs, including instrumentation, Windows script self-tests, ComfyUI CPU lifecycle, live Ollama + llama.cpp + ComfyUI Android/Core E2E and APK build.
- The Android workflow took approximately 34m22s and the live Android/Core job approximately 32m25s, exceeding the 30-minute threshold but completing successfully; no workflow remains pending or stuck.
- GitHub reported debug APK artifact #15301435032 (40,294,401 bytes; digest `sha256:f30b7df5695e5323a66a0eb922fdbd7886cd28fc369b8ae45b41cdc3d85f77b8`). The artifact was not downloaded or independently re-hashed.
- The new UI is Implemented + exact-head CI-tested in Draft PR #145, not merged and not physically verified. Physical Android, user-Windows LM Studio, RTX 5060 Ti SDXL and Desktop executable acceptance remain open.


## 2026-11-29 — Lila Core foundation/context branch synchronization

- Synchronized PR #116 forward with current main using merge commit `48bf3daab5a7607cded35b0bd16f7c7fa576af72`; compare 14 ahead / 0 behind.
- Exact-head Android CI run #46265042683 passed all 3 jobs on #116 HEAD.
- Synchronized PR #118 forward with #116 using merge commit `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`; compare 6 ahead / 0 behind. The two parent documentation additions do not overlap #118's three backend paths.
- The previous backend test run #44848770732 passed on pre-sync code HEAD `b195796cd6ca1cb42c217bfaf5dba6aaeb04c3a3`; the new docs-only merge HEAD has no exact-head CI because the current workflow path filters do not trigger for documentation-only changes. It remains NOT VERIFIED at the new SHA.
- PR #119 is now 7 ahead / 5 behind #118 and is the next dependency to reconcile. No product code, main, PR bases or user data changed.


## 2026-11-29 17:58 MSK — Lila Core turn-service forward synchronization

- Reconciled existing Draft PR #119 with the current context/memory parent #118 using a normal two-parent merge commit `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`; live compare is 8 ahead / 0 behind.
- Built the merge tree from the current #118 tree plus #119's five non-overlapping backend adapter/service/test paths. The current parent documentation files are present in the resulting tree.
- Exact-head Lila Core Backend CI #46275718155 passed: 47 tests passed, with one upstream deprecation warning.
- The immediate child PR #121 is now 6 ahead / 6 behind the new #119 base and remains untouched for the next controlled synchronization.
- Updated the live topology snapshot and source register. PRs remain OPEN / Draft; main, PR bases, secrets, permissions and user data were not changed.


## 2026-11-29 19:03 MSK — authenticated API forward synchronization

- Forward-synchronized existing Draft PR #121 with current #119 using normal two-parent merge commit `4456fc58f86781461f5e7a7b93763577a20a29d6`; live compare is 7 ahead / 0 behind.
- The merge tree was built from the current #119 tree plus the five #121 backend API/config/security/test paths. The two parent documentation files were retained; no changed source path overlapped.
- Exact-head Lila Core Backend CI #46282105699 passed: **64 passed**, one existing Starlette/AnyIO deprecation warning.
- Confirmed the remaining P0-B limitation: #121 exposes an authenticated, rate-limited endpoint but does not create the production Core composition root. The optional service injection means the default application still returns 503 when no service is configured.
- Recomputed the next edge: #125 is 5 ahead / 7 behind and overlaps #121 in `backend/tests/test_lila_core_api.py`; #125 adds append-turn persistence assertions that must be preserved additively.
- PR #146 prior HEAD `e368152fae3857f64570c488a16fd8c94b1a06ce` completed Android CI #46275870423 **3/3 PASS** after a failed-unit-job-only retry for the known Robolectric artifact-fetch signature. This Knowledge Base refresh advances the docs branch and requires new exact-head CI.
- All PRs remain OPEN / Draft; main, PR bases, secrets, permissions and user data were not changed.


## 2026-11-29 20:07 MSK — durable history/memory forward synchronization

- Forward-synchronized Draft PR #125 with current authenticated API PR #121 using two-parent merge commit `57e1fbe9f91d951e5763fbd9f75d683865bb9525`; live compare is 6 ahead / 0 behind.
- Preserved the #121 JWT/rate-limit/security API tests and #125's append-turn persistence recorder/assertions in one additive test fixture; retained all encrypted SQLite store, memory contract and service regression files.
- Exact-head Lila Core Backend CI #46287711285 passed: **79 passed**, one existing Starlette/AnyIO deprecation warning.
- Recomputed the next edge: #126 is 38 ahead / 8 behind the new #125 base. It remains untouched until its own forward sync and exact-head CI.
- Updated the existing Knowledge Base branch only; no main, PR base, secrets, permissions, deployment, release or user data changed.


## 2026-11-29 — OpenAI-compatible Core composition forward synchronization

- Forward-synchronized Draft PR #126 onto current durable-history PR #125 HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525` using normal two-parent merge commit `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`.
- Verified that the parent-side delta from the previous #126 base was limited to two non-overlapping documentation files; retained all #126 backend composition, adapter, storage, deployment and regression-test paths.
- Exact-head Lila Core Backend CI #46293330272 passed on the new #126 HEAD: **129 passed**, one existing Starlette/AnyIO deprecation warning; Docker Compose validation, backend image build and named-volume recreation smoke passed.
- Recorded remaining product gates: no live provider request on this HEAD, Android chat client #127 not yet synchronized, canonical identity #145 not yet propagated, pending ambiguous idempotency reservation recovery remains open, and no physical Android/Windows/SDXL/Desktop acceptance.
- Refreshed P0-B/P0-C/P1 status and source register. All product changes remain in OPEN / Draft branches; main remains unchanged.


## 2026-11-29 23:00 MSK — P0-B chat and P0-C discovery synchronization

- Refreshed the existing Android chat Draft PR #127 to current #126 ancestry at HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f` (28 ahead / 0 behind). Exact-head push and PR Android CI both passed 3/3 jobs; backend 129 passed, Android unit tests and debug APK build/upload passed.
- Forward-synchronized provider-discovery Draft PR #128 with current #126 at HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63` (4 ahead / 0 behind). Exact-head Backend CI #46303867073 passed Compose/image/volume checks and 145 backend tests with one existing warning.
- Clarified that #128 verifies only the bounded `/models` catalog probe via MockTransport, not a live runtime or chat completion.
- Recorded #129 as 57 ahead / 10 behind the updated #128 branch; its provider registry/egress changes require review and sequential forward synchronization before #130/#132/#145 are revalidated.
- All implementation remains in OPEN / Draft branches. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`; no merge, base change, force-push, deployment, secret/permission change or user-data operation occurred.


## 2026-11-30 00:04 MSK — P0-C encrypted provider registry synchronization

- Forward-synchronized existing Draft PR #129 onto current provider-discovery PR #128 HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63` using two-parent merge commit `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`; previous #129 HEAD `0cc2276b80eb1b51589b6c1b3340db938b0b778f` is the second parent. Live compare: **58 ahead / 0 behind**.
- The 10-commit parent-side delta contained only `docs/architecture/LILA_CORE_ARCHITECTURE.md` and `docs/research/EMERGENT_FUNCTIONAL_PERSONHOOD.md`; the merge tree preserved all #129 provider registry, routing, egress, encrypted store and test paths.
- Exact-head Backend CI [#46309976608](https://github.com/pitgpt/project-galaxy-android/actions/runs/46309976608) passed: **226 passed, 1 existing Starlette/AnyIO deprecation warning**. Docker Compose validation, backend image build, mounted-secret validation and named-volume recreation smoke passed.
- Updated current branch evidence and blocker state: #130 is now 79 ahead / 11 behind #129 and requires the next forward synchronization; #132 and #145 must be propagated and revalidated afterwards. No live LM Studio/cloud or physical-device acceptance is claimed.
- Updated the Knowledge Base snapshot on its existing Draft branch. Main remains unchanged; no PR was merged/closed, no base was changed, and no force-push, deployment, release, secret/permission change or user-data operation occurred.


## 2026-11-30 00:09 MSK — Knowledge Base exact-head verification

- Refreshed the current snapshot metadata after the P0-C provider-registry update. Existing Knowledge Base PR #146 is at HEAD `3bfa1365aaf27e073005c58838aec86a357f909b`, **37 ahead / 0 behind** unchanged main.
- Exact-head Android CI [#46310244082](https://github.com/pitgpt/project-galaxy-android/actions/runs/46310244082) passed **3/3 jobs**: backend 22 passed / 1 warning, Android unit tests passed, Debug APK assembled and uploaded.
- APK artifact [#15329836932](https://github.com/pitgpt/project-galaxy-android/actions/runs/46310244082/artifacts/15329836932), 35,629,018 bytes; GitHub archive digest `sha256:c5d06de153bfe958d8ab5b9c5599d0ee84a265ec960882c3ba78478e91777344`. This is a build artifact, not a physical-device test.
- PR #146 remains OPEN / Draft. Main was not modified and no PR was merged or closed.


## 2026-11-30 04:03 MSK — P0-B identity synchronization and exact-head CI

- Forward-synchronized existing Draft PR #145 with current ComfyUI integration PR #132 at merge commit `ea0859f61892ebee09c9e92176888434d49616bb`; current #132 head is the first parent and prior #145 head is the second parent. Live compare: 24 ahead / 0 behind.
- Exact-head Backend CI #46326872686 passed. Exact-head Android CI #46326872679 passed 7/7 jobs in 22m31s, below the 30-minute delay threshold.
- The live API 33 E2E on the synchronized head exercised native Ollama, OpenAI-compatible llama.cpp, explicit fallback disclosure, canonical identity revision through remote history and encrypted Room, independent SQLCipher reopen, and same-conversation ComfyUI CPU image history.
- Updated the current state, feature matrix, Lila Core, Android, image-generation, source-register and canonical identity ADR records. The knowledge-base refresh is a separate Draft-branch documentation update; it does not change product code or main.
- APK artifact #15337176281: 40,294,188 bytes; archive digest `sha256:94c60eb0b2d6fdfd700e8603e5183b2c335b9086a2c96487cfde7b98d7940492`. Not downloaded or independently re-hashed locally.
- Remaining target gates: physical Android SQLCipher/Keystore/backup acceptance, live LM Studio and cloud-provider validation on Windows/runtime, SDXL GPU inference on RTX 5060 Ti, and a separate Desktop executable. Agentic Runtime Phase 1 remains gated.
- Main remains `fa790c1cfb30111463d469b00d056f107b448db2`; all PRs remain OPEN / Draft; no merge, base change, deployment, release, secret/permission change, force-push or user-data operation occurred.
## 2026-12-01 — isolate memory backfill control from chat quota

- PR #145 commit [a55b7643](https://github.com/pitgpt/project-galaxy-android/commit/a55b7643a170f562751f87d1e3be7cc5a971b0c6) adds a separate owner-keyed API/control limiter for GET/POST `/v1/lila/memory/vector-backfill`: 30 requests/minute and 1,440/day, using Redis namespace `galaxy:lila:memory-backfill-api` in production.
- Backfill status and batch control no longer consume the ordinary chat-turn quota. POST still uses the separate provider-egress budget (1 batch/minute, 32/day); busy/complete responses consume only the API/control budget.
- Added regressions for chat-quota independence, separation of API/control and embedding budgets, and sanitized rate-limit responses.
- Previous exact-head `bc462bc4` Backend CI #46731830171 and Android CI #46731830190 passed (7/7); the new `a55b7643` requires its own exact-head CI.
- No schema migration, automatic worker, Android UI, production backfill, merge or target-environment verification is claimed.

## 2026-12-01 — authenticated and budgeted memory backfill control

- PR #145 commits [44ee6f38](https://github.com/pitgpt/project-galaxy-android/commit/44ee6f38218da4aef28c3f578150114876a0bce2) and [bc462bc4](https://github.com/pitgpt/project-galaxy-android/commit/bc462bc432ed82458116829755e33b3a98dc0382) add owner-authenticated progress/run routes and a non-sensitive SQLite status projection to the existing Memory Engine.
- GET reports progress without provider egress. POST executes one batch of up to 16 records and uses a separate owner budget (1/minute, 32/day); completed/active leases are idempotent.
- Exact model output dimension is operator-configured through `LILA_MEMORY_EMBEDDING_DIMENSIONS`; no default is guessed. Backfill fails closed when it is absent while normal semantic retrieval remains available.
- Added API auth/owner/restart/budget tests, SQLite lease/status recovery tests and deployment configuration validation. Exact-head Backend CI #46731830171 and Android CI #46731830190 are IN PROGRESS; no current-HEAD PASS is claimed.
- Prior HEAD `54d36206` completed Backend CI #46718605659 (375 passed, 2 skipped) and Android CI #46718606156 (7/7). No merge, automatic worker, production backfill or physical-device verification is claimed.


## 2026-12-01 — durable owner-scoped semantic memory backfill

- PR #145 commit [54d36206](https://github.com/pitgpt/project-galaxy-android/commit/54d36206b31770c559c0a6644e505eae3c62e23a) adds SQLite schema v10 checkpoint storage, keyed leases, bounded 16-record batches and restartable backfill through the existing SemanticMemorySearch/SqliteLilaStore.
- Checkpoints contain HMAC-derived owner/profile/cursor/lease data only. Vectors continue to use the existing AES-GCM/HMAC persistence path. Memory mutations reset progress and invalidate stale claims.
- Added restart/resume, lease-expiry, stale-claim, owner-isolation, ciphertext-privacy and v9→v10 migration regressions.
- Exact Backend CI [#46718605659](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718605659) PASS (375 passed, 2 skipped, 1 warning). Exact Android CI [#46718606156](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718606156) was still in progress at documentation time.
- Backfill remains explicit and bounded; no automatic worker, real-provider bulk run, production migration, merge or physical-device verification is claimed.

## 2026-12-01 — bounded keyset pagination for historical semantic retrieval

- PR #145 commit [13846aee](https://github.com/pitgpt/project-galaxy-android/commit/13846aee6f3bf8f9dfc1f73cf63ede68632f5d74) adds a typed, redacted keyset cursor and immutable page contract to the existing encrypted memory store.
- SQLite reads at most 128 indexed historical vectors per page, using limit+1 to signal continuation and an owner/profile-bound HMAC cursor. Semantic search follows at most three pages (384 historical candidates per query), validates cursor progress and duplicate IDs, and keeps the existing recent 31-record window.
- Added regressions for second-page retrieval, cursor non-advancement, multi-page SQLite completeness, and cross-owner/cross-profile cursor rejection.
- Exact-head Backend CI [#46710079174](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079174) passed (371 passed, 2 skipped, 1 existing warning). Exact-head Android CI [#46710079171](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079171) is still in progress; instrumentation and full live Android/Core E2E have not yet reached terminal status.
- The scan remains bounded; no full-history scan, automatic embedding backfill, consolidation, merge or target-device verification is claimed.

## 2026-12-01 — bounded historical semantic retrieval

- PR #145 commit [`94150b4`](https://github.com/pitgpt/project-galaxy-android/commit/94150b4b897a34cfd3ec93fc694293f3610c1dc9) adds one bounded page (up to 128) of already-indexed historical vectors to the existing owner-scoped semantic search.
- Historical candidates are loaded only for the authenticated owner and exact embedding profile; memory/vector ciphertext, source HMAC, resource key, AAD, schema and dimensions are validated before ranking. Recent 31-record backfill behavior remains bounded and unchanged.
- Regression tests cover historical retrieval beyond the recent window, owner isolation, empty recent windows, temporal/status filters and the page limit. Old unindexed records are not automatically embedded; full pagination, background backfill and consolidation remain open.
- Exact-head CI for `94150b4` has not yet been observed. Previous HEAD `1bb09b3` passed Backend CI #46678230236 and Android CI #46678230178 (7/7). No merge or target-environment verification is claimed.

## 2026-12-01 — encrypted persistent semantic vector index

- PR #145 HEAD `1bb09b30fe83d9f7bde9fcb91be4e4cb92be59bd` adds schema 9 encrypted owner-scoped vector persistence to the existing `SqliteLilaStore`.
- Embedding profiles are HMAC-bound to provider type, endpoint fingerprint, configured model ID and dimensions; vector payloads are AES-GCM encrypted. Updates invalidate vectors and stale backfill is rejected transactionally. Semantic retrieval reuses vectors across restarts and lazily backfills only the bounded recent candidate window (31 records).
- Regression tests cover owner isolation, encrypted persistence, restart reuse, model-version separation, stale updates, tamper detection and schema 8→9 migration.
- Backend exact-head CI [#46678230236](https://github.com/pitgpt/project-galaxy-android/actions/runs/46678230236) passed (366 passed, 2 skipped, 1 warning). Android exact-head CI [#46678230178](https://github.com/pitgpt/project-galaxy-android/actions/runs/46678230178) is still in progress. No merge or target-device verification is claimed.

## 2026-12-01 — bounded semantic memory retrieval

- PR #145 HEAD `6344c10c0de3864818a2e7f89d5e8fa2137137e0` adds OpenAI-compatible and Ollama embedding adapters, bounded vector validation, owner-scoped recent candidate loading and hybrid lexical/semantic ranking.
- Semantic search is optional and operator-configured. It embeds the query plus at most 31 recent encrypted owner records per request; vectors are not persisted. Cloud embedding endpoints require HTTPS; local endpoints reuse the existing provider egress restrictions.
- Backend exact-head CI #46653322573 passed (360 passed, 2 skipped). Android exact-head CI #46653322560 remains in progress. No merge or target-device verification is claimed.


## 2026-12-01 14:43 MSK — bounded associative memory retrieval

- Extended existing Lila Core context assembly to follow a bounded one-hop set of typed memory links using authenticated owner-scoped reads.
- Excluded `supersedes` edges, superseded targets and future-valid targets; preserved explicit `contradicts` relations; prevented duplicate/direct-result repetition and recursive expansion.
- Updated OpenAI-compatible and native Ollama prompt serialization to carry the same untrusted association envelope without exposing internal memory IDs.
- Added regression coverage for owner scoping, missing targets, temporal validity, traversal bounds and provider prompt shape.
- PR #145 current HEAD: `d47197fc896db5bcd32ea95c9ce2cd89bab0df00`, 44/0 over #132; exact-head Backend/Android CI is pending. PR #146 remains Draft; its new documentation HEAD requires exact-head CI.


## 2026-12-01 10:47 MSK — metadata-aware encrypted memory retrieval

- Rechecked the latest completed Galaxy Dev Audit #14 (08:24 MSK); Audit #15 was still in progress at 10:31 MSK. Rechecked PR #129/#130/#132/#145/#146 refs and exact-head CI for the active product chain.
- Extended existing Draft PR #145 on branch `feature/lila-core-identity-snapshot` with commit `ff9d29830eaadd137f02ab67e65aca9559fc1416`; live compare is 32 ahead / 0 behind current #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`.
- Added deterministic metadata-aware memory reranking to the encrypted owner-scoped SQLite store. Lexical relevance remains 85% of the score; status/confidence/importance supply the remaining 15%. Future-valid records are excluded from current context; expired records remain searchable with a lower score.
- Added three regression tests for metadata ordering, lexical dominance and temporal validity. Existing HMAC token indexing, owner isolation, ciphertext storage and bounded candidate/decryption limits are retained; no database schema migration was needed.
- Updated the architecture explanation in #145 and the component/status/source/changelog records in this Knowledge Base branch. FTS5 is explicitly not introduced: plaintext FTS would expose search terms outside the ciphertext; any future FTS5 path must use opaque HMAC tokens and pass privacy/performance review.
- Exact-head Backend CI [#46601182651](https://github.com/pitgpt/project-galaxy-android/actions/runs/46601182651) passed: 333 passed, 2 skipped, 1 upstream deprecation warning. Exact-head Android CI [#46601182649](https://github.com/pitgpt/project-galaxy-android/actions/runs/46601182649) was still pending at the snapshot (2/6 jobs completed successfully, 4 running).
- PRs remain OPEN / Draft. No merge, main change, base retarget, force-push, deployment, release, secret/permission change, user-data operation or device verification occurred.

## 2026-12-01 08:03 MSK — P0-B retry reconciliation exact-head refresh

- Rechecked the latest available Galaxy Dev Audit (#13, 06:44 MSK), active PR metadata, live branch ancestry, and exact-head GitHub Actions for the current product chain. No newer Audit #14 report was found in the current run context.
- Confirmed PR #145 HEAD `74c939c72a5f4aa731c066724058dd83bef50917` is OPEN / Draft and 29 ahead / 0 behind #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`.
- Exact-head Backend CI #46573431893 passed 1/1 and Android CI #46573431636 passed 7/7. The Android workflow took 29m52s and Live Android/Core E2E 27m55s, both below the 30-minute threshold.
- Recorded the separate per-user status-read limiter and Redis namespace `galaxy:lila:turn-status`, plus the regression proving a completed turn can be recovered after POST 429 without a second model call.
- Revalidated active branch ancestry: #125→#121 6/0; #126→#125 39/0; #128→#126 4/0; #129→#128 58/0; #130→#129 80/0; #132→#130 164/0; #145→#132 29/0; #146→main 48/0.
- No product code was changed in this Knowledge Base refresh; no PR was merged/closed, no base or repository setting changed, and no secret, deployment, release or user data was touched. Physical Android, live Windows LM Studio/cloud provider and SDXL GPU acceptance remain open.


## 2026-12-01 — Android chat branch selection and live-state refresh

- Rechecked the latest Galaxy Dev Audit, live PR heads, active branch ancestry and exact-head workflow runs.
- Selected PR #130 as the canonical Android chat/provider integration branch for the active #129→#130→#132→#145 chain. PR #127 remains a parallel OPEN/Draft branch; its overlapping chat/history paths and tests were compared with #130. No merge, close, rebase or base retarget was performed.
- Recorded the live divergence (#127→#130: 116 ahead / 2 behind), inspected the shared source/test surface, then reviewed both #127-only commits: CI branch-filter change plus merge commit; no unique Kotlin/backend product code remains in the net delta.
- Refreshed current exact-head CI evidence and preserved the target-environment gates: physical Android/Keystore/backup, live Windows LM Studio/cloud provider, and RTX 5060 Ti SDXL inference.
- Corrected the current #132 job count from 6 to 7 completed successful jobs based on the live job listing for run #46320982330.
- No product code or main branch changed. This is a state/branch-selection update on the existing Knowledge Base Draft branch. The current docs-only HEAD `356e26e5693cd37a8f001a8bd8d03c7f51053a38` has no exact-head workflow run; the preceding HEAD `548ca181...` passed Android CI #46333072223 3/3.


## 2026-11-28 — Initial Knowledge Base

- Added the repository-native wiki entry point under docs/knowledge.
- Recorded the main baseline and separated implementation in main from work in open Draft PRs.
- Added the architecture map, feature status register and mandatory development/update procedure.
- Added component notes for Android, backend, Lila Core, image generation and Lila Desktop.
- Added ADRs for canonical identity, Agentic Runtime ownership and the Desktop client boundary.
- Added exact SHA / CI evidence for selected active PRs and recorded the current PR #145 identity-integration blocker.
- Added source register and rules for keeping knowledge synchronized with code and CI.

Initial snapshot base: main commit fa790c1cfb30111463d469b00d056f107b448db2.

## 2026-11-28 — CI snapshot refresh

- Refreshed the PR #132 integration status after Android CI run #1028 reached terminal success: 7/7 jobs passed, including the live Ollama + llama.cpp + ComfyUI Android companion E2E.

- Added a root README entry point to the Knowledge Base and reconciled legacy backend/voice/rate-limiter wording with the inspected main source.

## 2026-11-28 — P0-B identity projection and live Android/Core acceptance

- Updated the PR #145 snapshot after exact HEAD c3114feadd7884911fca5cb8c794fb63e5255d04.
- Recorded the Android authenticated remote identity repository, strict turn identity metadata and provider-switch identity revision checks.
- Backend CI #161 passed (320 passed, 2 skipped, 1 warning); Android CI #1042 passed 7/7 jobs, including API 33 live Android/Core E2E with Ollama, llama.cpp, explicit fallback, same-conversation ComfyUI CPU image persistence, SQLCipher/WAL reopen and APK build.
- Recorded the 34m10s workflow duration and confirmed no job remained stuck; the long live E2E and final 55-second APK build completed successfully.
- Explicitly retained the limitations: no physical Android, user-Windows LM Studio, SDXL GPU inference, per-message Room identity-revision persistence or Desktop executable verification.


## 2026-11-29 — P0-B identity revision persistence and final exact-head CI

- Refreshed PR #145 to HEAD `941ca2d42ada829a3fe54d2836dbbb61d5c2f87c`, 20 ahead / 0 behind base #132.
- Added Core SQLite durable identity revision (schema 7→8), server-owned canonical/legacy provenance and Android encrypted Room per-assistant-message identity revision (schema 6→7), including legacy NULL preservation and remote-history reconciliation.
- Backend CI #168 passed: 325 passed, 2 skipped, 1 deprecation warning.
- Android CI #1050 passed 7/7 jobs, including 66 instrumentation tests, Live API 33 Android/Core E2E with Ollama and llama.cpp, explicit fallback, same-conversation ComfyUI CPU job, SQLCipher/WAL reopen and encrypted image readback.
- The Live Android/Core E2E took 33m17s and the full Android workflow 34m55s, exceeding the 30-minute threshold but completing successfully; no job remains pending.
- Updated P0-A/P0-B/P0-C/P1 acceptance state. Physical Android, Windows LM Studio, SDXL GPU and Desktop executable remain unverified; PRs are Draft and main is unchanged.


## 2026-11-29 — live branch-topology reconciliation

- Refreshed `PROJECT_STATE.md` from the current GitHub PR heads, base refs, compare results and exact-head workflow runs.
- Corrected the stale #124 comparison: current #124 → #123 is 5 ahead / 8 behind, not 5 / 0. Recorded #118 → #116 at 5 / 2 and #116/#117 → main at 13 / 1 and 6 / 1.
- Recorded that #124 is an older, partially superseded SQLCipher migration-test branch; no branch synchronization or PR retargeting was performed.
- Verified terminal exact-head success for the reviewed P0/Core/SQLCipher dependency heads and updated PR #146's description with the current evidence.
- PR #146 remains Draft; no product code, main, user data or repository settings changed.


## 2026-11-29 — P0-B canonical identity screen and exact-head CI

- Extended existing Draft PR #145 with a read-only GalaxyHome entry to the canonical `lila.primary` identity screen. The screen uses the existing authenticated repository, displays the Core-owned snapshot/revision and communication/safety fields, and never falls back to local CharacterProfile data.
- Added Compose instrumentation coverage for successful rendering and fail-closed error handling, diagnostic redaction and retry. The previous compile failure in this test was corrected by replacing an unavailable Compose absence matcher with semantics-tree assertions.
- Current PR #145 HEAD `47ecaf36fe0fd0698be40f71458fbf4bbcfc4265`, 22 ahead / 0 behind PR #132.
- Backend CI #170 passed (325 passed, 2 skipped, 1 deprecation warning). Android CI #1060 passed 7/7 jobs, including instrumentation, Windows script self-tests, ComfyUI CPU lifecycle, live Ollama + llama.cpp + ComfyUI Android/Core E2E and APK build.
- The Android workflow took approximately 34m22s and the live Android/Core job approximately 32m25s, exceeding the 30-minute threshold but completing successfully; no workflow remains pending or stuck.
- GitHub reported debug APK artifact #15301435032 (40,294,401 bytes; digest `sha256:f30b7df5695e5323a66a0eb922fdbd7886cd28fc369b8ae45b41cdc3d85f77b8`). The artifact was not downloaded or independently re-hashed.
- The new UI is Implemented + exact-head CI-tested in Draft PR #145, not merged and not physically verified. Physical Android, user-Windows LM Studio, RTX 5060 Ti SDXL and Desktop executable acceptance remain open.


## 2026-11-29 — Lila Core foundation/context branch synchronization

- Synchronized PR #116 forward with current main using merge commit `48bf3daab5a7607cded35b0bd16f7c7fa576af72`; compare 14 ahead / 0 behind.
- Exact-head Android CI run #46265042683 passed all 3 jobs on #116 HEAD.
- Synchronized PR #118 forward with #116 using merge commit `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`; compare 6 ahead / 0 behind. The two parent documentation additions do not overlap #118's three backend paths.
- The previous backend test run #44848770732 passed on pre-sync code HEAD `b195796cd6ca1cb42c217bfaf5dba6aaeb04c3a3`; the new docs-only merge HEAD has no exact-head CI because the current workflow path filters do not trigger for documentation-only changes. It remains NOT VERIFIED at the new SHA.
- PR #119 is now 7 ahead / 5 behind #118 and is the next dependency to reconcile. No product code, main, PR bases or user data changed.


## 2026-11-29 17:58 MSK — Lila Core turn-service forward synchronization

- Reconciled existing Draft PR #119 with the current context/memory parent #118 using a normal two-parent merge commit `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`; live compare is 8 ahead / 0 behind.
- Built the merge tree from the current #118 tree plus #119's five non-overlapping backend adapter/service/test paths. The current parent documentation files are present in the resulting tree.
- Exact-head Lila Core Backend CI #46275718155 passed: 47 tests passed, with one upstream deprecation warning.
- The immediate child PR #121 is now 6 ahead / 6 behind the new #119 base and remains untouched for the next controlled synchronization.
- Updated the live topology snapshot and source register. PRs remain OPEN / Draft; main, PR bases, secrets, permissions and user data were not changed.


## 2026-11-29 19:03 MSK — authenticated API forward synchronization

- Forward-synchronized existing Draft PR #121 with current #119 using normal two-parent merge commit `4456fc58f86781461f5e7a7b93763577a20a29d6`; live compare is 7 ahead / 0 behind.
- The merge tree was built from the current #119 tree plus the five #121 backend API/config/security/test paths. The two parent documentation files were retained; no changed source path overlapped.
- Exact-head Lila Core Backend CI #46282105699 passed: **64 passed**, one existing Starlette/AnyIO deprecation warning.
- Confirmed the remaining P0-B limitation: #121 exposes an authenticated, rate-limited endpoint but does not create the production Core composition root. The optional service injection means the default application still returns 503 when no service is configured.
- Recomputed the next edge: #125 is 5 ahead / 7 behind and overlaps #121 in `backend/tests/test_lila_core_api.py`; #125 adds append-turn persistence assertions that must be preserved additively.
- PR #146 prior HEAD `e368152fae3857f64570c488a16fd8c94b1a06ce` completed Android CI #46275870423 **3/3 PASS** after a failed-unit-job-only retry for the known Robolectric artifact-fetch signature. This Knowledge Base refresh advances the docs branch and requires new exact-head CI.
- All PRs remain OPEN / Draft; main, PR bases, secrets, permissions and user data were not changed.


## 2026-11-29 20:07 MSK — durable history/memory forward synchronization

- Forward-synchronized Draft PR #125 with current authenticated API PR #121 using two-parent merge commit `57e1fbe9f91d951e5763fbd9f75d683865bb9525`; live compare is 6 ahead / 0 behind.
- Preserved the #121 JWT/rate-limit/security API tests and #125's append-turn persistence recorder/assertions in one additive test fixture; retained all encrypted SQLite store, memory contract and service regression files.
- Exact-head Lila Core Backend CI #46287711285 passed: **79 passed**, one existing Starlette/AnyIO deprecation warning.
- Recomputed the next edge: #126 is 38 ahead / 8 behind the new #125 base. It remains untouched until its own forward sync and exact-head CI.
- Updated the existing Knowledge Base branch only; no main, PR base, secrets, permissions, deployment, release or user data changed.


## 2026-11-29 — OpenAI-compatible Core composition forward synchronization

- Forward-synchronized Draft PR #126 onto current durable-history PR #125 HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525` using normal two-parent merge commit `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`.
- Verified that the parent-side delta from the previous #126 base was limited to two non-overlapping documentation files; retained all #126 backend composition, adapter, storage, deployment and regression-test paths.
- Exact-head Lila Core Backend CI #46293330272 passed on the new #126 HEAD: **129 passed**, one existing Starlette/AnyIO deprecation warning; Docker Compose validation, backend image build and named-volume recreation smoke passed.
- Recorded remaining product gates: no live provider request on this HEAD, Android chat client #127 not yet synchronized, canonical identity #145 not yet propagated, pending ambiguous idempotency reservation recovery remains open, and no physical Android/Windows/SDXL/Desktop acceptance.
- Refreshed P0-B/P0-C/P1 status and source register. All product changes remain in OPEN / Draft branches; main remains unchanged.


## 2026-11-29 23:00 MSK — P0-B chat and P0-C discovery synchronization

- Refreshed the existing Android chat Draft PR #127 to current #126 ancestry at HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f` (28 ahead / 0 behind). Exact-head push and PR Android CI both passed 3/3 jobs; backend 129 passed, Android unit tests and debug APK build/upload passed.
- Forward-synchronized provider-discovery Draft PR #128 with current #126 at HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63` (4 ahead / 0 behind). Exact-head Backend CI #46303867073 passed Compose/image/volume checks and 145 backend tests with one existing warning.
- Clarified that #128 verifies only the bounded `/models` catalog probe via MockTransport, not a live runtime or chat completion.
- Recorded #129 as 57 ahead / 10 behind the updated #128 branch; its provider registry/egress changes require review and sequential forward synchronization before #130/#132/#145 are revalidated.
- All implementation remains in OPEN / Draft branches. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`; no merge, base change, force-push, deployment, secret/permission change or user-data operation occurred.


## 2026-11-30 00:04 MSK — P0-C encrypted provider registry synchronization

- Forward-synchronized existing Draft PR #129 onto current provider-discovery PR #128 HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63` using two-parent merge commit `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`; previous #129 HEAD `0cc2276b80eb1b51589b6c1b3340db938b0b778f` is the second parent. Live compare: **58 ahead / 0 behind**.
- The 10-commit parent-side delta contained only `docs/architecture/LILA_CORE_ARCHITECTURE.md` and `docs/research/EMERGENT_FUNCTIONAL_PERSONHOOD.md`; the merge tree preserved all #129 provider registry, routing, egress, encrypted store and test paths.
- Exact-head Backend CI [#46309976608](https://github.com/pitgpt/project-galaxy-android/actions/runs/46309976608) passed: **226 passed, 1 existing Starlette/AnyIO deprecation warning**. Docker Compose validation, backend image build, mounted-secret validation and named-volume recreation smoke passed.
- Updated current branch evidence and blocker state: #130 is now 79 ahead / 11 behind #129 and requires the next forward synchronization; #132 and #145 must be propagated and revalidated afterwards. No live LM Studio/cloud or physical-device acceptance is claimed.
- Updated the Knowledge Base snapshot on its existing Draft branch. Main remains unchanged; no PR was merged/closed, no base was changed, and no force-push, deployment, release, secret/permission change or user-data operation occurred.


## 2026-11-30 00:09 MSK — Knowledge Base exact-head verification

- Refreshed the current snapshot metadata after the P0-C provider-registry update. Existing Knowledge Base PR #146 is at HEAD `3bfa1365aaf27e073005c58838aec86a357f909b`, **37 ahead / 0 behind** unchanged main.
- Exact-head Android CI [#46310244082](https://github.com/pitgpt/project-galaxy-android/actions/runs/46310244082) passed **3/3 jobs**: backend 22 passed / 1 warning, Android unit tests passed, Debug APK assembled and uploaded.
- APK artifact [#15329836932](https://github.com/pitgpt/project-galaxy-android/actions/runs/46310244082/artifacts/15329836932), 35,629,018 bytes; GitHub archive digest `sha256:c5d06de153bfe958d8ab5b9c5599d0ee84a265ec960882c3ba78478e91777344`. This is a build artifact, not a physical-device test.
- PR #146 remains OPEN / Draft. Main was not modified and no PR was merged or closed.


## 2026-11-30 04:03 MSK — P0-B identity synchronization and exact-head CI

- Forward-synchronized existing Draft PR #145 with current ComfyUI integration PR #132 at merge commit `ea0859f61892ebee09c9e92176888434d49616bb`; current #132 head is the first parent and prior #145 head is the second parent. Live compare: 24 ahead / 0 behind.
- Exact-head Backend CI #46326872686 passed. Exact-head Android CI #46326872679 passed 7/7 jobs in 22m31s, below the 30-minute delay threshold.
- The live API 33 E2E on the synchronized head exercised native Ollama, OpenAI-compatible llama.cpp, explicit fallback disclosure, canonical identity revision through remote history and encrypted Room, independent SQLCipher reopen, and same-conversation ComfyUI CPU image history.
- Updated the current state, feature matrix, Lila Core, Android, image-generation, source-register and canonical identity ADR records. The knowledge-base refresh is a separate Draft-branch documentation update; it does not change product code or main.
- APK artifact #15337176281: 40,294,188 bytes; archive digest `sha256:94c60eb0b2d6fdfd700e8603e5183b2c335b9086a2c96487cfde7b98d7940492`. Not downloaded or independently re-hashed locally.
- Remaining target gates: physical Android SQLCipher/Keystore/backup acceptance, live LM Studio and cloud-provider validation on Windows/runtime, SDXL GPU inference on RTX 5060 Ti, and a separate Desktop executable. Agentic Runtime Phase 1 remains gated.
- Main remains `fa790c1cfb30111463d469b00d056f107b448db2`; all PRs remain OPEN / Draft; no merge, base change, deployment, release, secret/permission change, force-push or user-data operation occurred.


## 2026-12-02 — authenticated live memory backfill E2E

- Extended the existing PR #145 API 33 companion E2E to exercise the real authenticated Android memory client against the production-composition Core, encrypted SQLite store and native Ollama embedding endpoint.
- The workflow now pulls the pinned `nomic-embed-text` model beside the chat model; the test server configures the existing `ManagedEmbeddingAdapter` with explicit 768 dimensions and a bounded timeout.
- The Android test creates two unique memories, runs one explicit 16-record batch, verifies both embeddings and durable COMPLETE checkpoint, confirms a repeated completed request performs zero new batch work, and retrieves a backfilled memory through the existing search API.
- The E2E shell requires route-only evidence for POST `127.0.0.1:11434/api/embed`; diagnostics do not capture bodies, prompts, memory text, credentials or vectors. Test-owned memories are removed in cleanup.
- Current product HEAD: `616e7f3d447935761f9e4b95edfefd7486932f64`. Exact-head Backend CI [#46772799532](https://github.com/pitgpt/project-galaxy-android/actions/runs/46772799532) and Android CI [#46772799575](https://github.com/pitgpt/project-galaxy-android/actions/runs/46772799575) are IN PROGRESS; implementation is not yet CI-verified.
- Previous Android run #46767466078 hit external Maven Central HTTP 429 for the SQLCipher POM after three attempts; instrumentation passed, but the overall workflow remained active. No retry or PASS is claimed for that run.
- PR #145 and Knowledge Base PR #146 remain OPEN / Draft. Main remains unchanged; no merge, base change, deployment, release, secret/permission change, force-push or user-data operation occurred.


## 2026-12-02 — live authenticated memory backfill E2E and compiler-size correction

- Extended the existing PR #145 API 33 companion E2E to exercise the real authenticated Android memory client against the production-composition Core, encrypted SQLite store and native Ollama embedding endpoint.
- The workflow downloads the dedicated `nomic-embed-text` model beside the chat model; the test server configures the existing `ManagedEmbeddingAdapter` with explicit 768 dimensions and a bounded timeout.
- The Android test creates two unique memories, runs one explicit 16-record batch, verifies both embeddings and durable COMPLETE checkpoint, confirms a repeated completed request performs zero new batch work, and retrieves a backfilled memory through the existing search API.
- The E2E shell requires route-only evidence for POST `127.0.0.1:11434/api/embed`; diagnostics do not capture bodies, prompts, memory text, credentials or vectors. Test-owned memories are removed in cleanup.
- The first exact-head Android run exposed `MethodTooLargeException` in the generated suspend method. The backfill scenario was extracted into a separate suspend helper in commit `341f0142f68bed31bfd8ffe24e29774167ae305a`.
- Current exact-head Backend CI [#46773460216](https://github.com/pitgpt/project-galaxy-android/actions/runs/46773460216) and Android CI [#46773460138](https://github.com/pitgpt/project-galaxy-android/actions/runs/46773460138) are IN PROGRESS; implementation is not yet CI-verified.
- PR #145 and Knowledge Base PR #146 remain OPEN / Draft. Main remains unchanged; no merge, base change, deployment, release, secret/permission change, force-push or user-data operation occurred.


## 2026-12-02 — installed APK backup-policy verification

- PR #145 commit `dc4594229e0edc261c8d3fb2f72359183a71c512` removes compile-time references to hidden Android `ApplicationInfo` backup resource fields.
- Instrumentation now verifies the installed APK's public backup flag and packaged legacy/cloud/device-transfer exclusion resources.
- Added a build-time merged-manifest verifier and four Python regression tests; its self-test passed in exact-head Android CI.
- Exact-head Backend CI #46824898258 PASS (387 passed, 2 skipped, 1 existing warning). Android CI #46824898213 remains IN PROGRESS at the snapshot; instrumentation and Live Android/Core E2E are not yet claimed as passing.
- No actual Android Backup Transport restore, physical device, main integration or user-data migration is claimed.


## 2026-12-02 — SQLite backup/restore publication cleanup hardening

- Removed pathname-based rollback deletion after backup/restore hard-link publication to close the `lstat()` → `unlink()` TOCTOU window.
- Added explicit uncertain-publication errors when post-link verification or directory fsync cannot confirm the outcome; destinations are preserved for inspection.
- Documented the signed manifest as the backup commit marker and the deliberate retention of non-restorable database-only orphans after a manifest collision.
- Added backup/restore race-injection regression coverage. Parent exact-head Backend CI passed; the new code HEAD still requires its own Backend CI.
- Android/Windows remain DEFERRED / NOT TESTED.


## 2026-12-02 — clarify main versus Draft integration state

- Corrected the root README so SQLCipher/Keystore, Gradle Wrapper and Redis-backed Lila Core turn limiting are described as present in the Draft integration chain but not merged into main.
- Replaced the stale architecture claim that rollback is device/inode-scoped; published backup/restore destinations are now preserved after uncertain publication rather than removed through a pathname check/unlink sequence.


## 2026-12-03 — fix legacy v11 backup restore migration invocation

- Exact-head Backend CI [#47048698769](https://github.com/pitgpt/project-galaxy-android/actions/runs/47048698769) exposed that `_restore_backup_sync()` called async `initialize()` without awaiting it while running in a worker thread. The coroutine never ran, so the copied v11 database remained schema 11 and the subsequent v12 verifier correctly rejected it. Suite result: 430 passed, 4 skipped, 1 failed; warning also reported the un-awaited coroutine.
- Fix commit [`1e21ed3`](https://github.com/pitgpt/project-galaxy-android/commit/1e21ed326590ad5fb211e534328ea308b2d3c0c4) invokes the existing synchronous `_ensure_initialized_sync()` on the isolated migration copy. This preserves the async public API, keeps migration work off the event loop, and lets the existing verification prove schema v12 before restore publication.
- The existing regression `test_restore_authenticated_v11_backup_migrates_isolated_copy_to_v12` directly exercises this path, asserts the original signed artifact remains unchanged, checks v12 seals and readable history, and checks temporary migration cleanup.
- New exact-head Backend CI on `1e21ed3` is not yet available at this update. No test PASS is claimed for this fix commit. Android/Windows remain DEFERRED / NOT TESTED.


## 2026-12-03 — finalize isolated v11 restore WAL

- Exact-head Backend CI [#47059400048](https://github.com/pitgpt/project-galaxy-android/actions/runs/47059400048) failed on `1e21ed3`: 430 passed, 4 skipped, 1 failed. The legacy-v11 migration correctly reached schema 12, but the subsequent single-file verifier observed WAL mode after migration initialization.
- Added a second, fresh SQLite connection to checkpoint the isolated migration copy and reassert `journal_mode=DELETE` after the migration connection closes; sidecars are removed before authenticated verification and publication.
- Extended the existing v11 restore regression to assert that the published restored database has no `-wal` or `-shm` sidecars. Signed source backup and manifest remain immutable.
- Fix commits: `e9e19659` (restore finalization), `73d1cc6b` (sidecar regression). New exact-head Backend CI required; no PASS is claimed yet. Android/Windows remain DEFERRED / NOT TESTED.


## 2026-12-03 — LM Studio headless CI repair

- Updated the Lila Core Backend CI setup to load the already-imported, checksum-verified GGUF by its exact LM Studio models-directory path, rather than deriving a CLI load key from a JSON listing that omitted the expected full path.
- Root cause and evidence recorded in `docs/knowledge/components/LILA_CORE.md`. Regression suite, Ollama and llama.cpp passed in failed run #47124407443; the LM Studio setup step alone failed. Exact-head CI for the repair is pending.
- No Core runtime/provider contract changed; Android/Windows remain DEFERRED / NOT TESTED.
