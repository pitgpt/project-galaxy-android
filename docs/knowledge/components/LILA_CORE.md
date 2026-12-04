## Legacy restore provenance regression — 2026-12-03

- Existing v11→v12 restore test now verifies that migration preserves the assistant's lila_turn_metadata row and its 32-byte turn_metadata_mac, in addition to the rebuilt transcript seal, DELETE journal mode, and readable legacy conversation.
- This is a targeted regression for authenticated provider/model-selection provenance across recovery; it does not claim store-wide anti-rollback or deletion inventory.
- Test commit: [fe41cb52](https://github.com/pitgpt/project-galaxy-android/commit/fe41cb52d1e59da4c4ab28ff80d3727ae6313978).
- Prior exact-head CI evidence is confirmed below for the preceding code/test SHAs, but the new test commit requires its own Backend CI. No PASS is transferred to the new HEAD.
- Android and Windows remain **DEFERRED / NOT TESTED**.

## Restore migration CI closure — 2026-12-03

- Backend CI [#47069418529](https://github.com/pitgpt/project-galaxy-android/actions/runs/47069418529) completed PASS on code commit 4b96b780df382c8090d72df99e41f4cf12a026e7.
- Backend CI [#47069445312](https://github.com/pitgpt/project-galaxy-android/actions/runs/47069445312) completed PASS on regression commit fbdfb914c0f8a3fd5157d695426d23f2b72cf5d4.
- PR-triggered Backend CI [#47069454358](https://github.com/pitgpt/project-galaxy-android/actions/runs/47069454358) completed PASS on that regression SHA. All 19 job steps passed, including full backend regression, persistent named-volume recreation, authenticated production-composition Ollama, llama.cpp and LM Studio live E2E.
- This closes the previous pending status for the v11→v12 isolated migration-copy journal conversion. It does not validate the subsequently added provenance assertion at fe41cb52.
- No main merge or base change. PR #147 remains OPEN / Draft.

## Legacy restore migration journal-mode fix — 2026-12-03

The v11→v12 restore migration uses the normal store initializer, which enables WAL for live stores. Before restore validation/publication, the isolated migration copy is now checkpointed and switched to SQLite DELETE journal mode; checkpoint/journal conversion failures fail closed, and residual WAL/SHM sidecars are rejected. The original signed v11 backup remains immutable. Regression asserts the restored v12 database is self-contained and retains its conversation seal/history. Code: `4b96b780df382c8090d72df99e41f4cf12a026e7`; test: `fbdfb914c0f8a3fd5157d695426d23f2b72cf5d4`. Exact-head Backend CI pending.

## Recent-history provenance integrity — 2026-12-03

- Code commit `ac20e07a9d87e2e51623775a538e9850f4bf3fbd` restores verification of the schema-v11 assistant turn-metadata HMAC in `load_recent_messages`, the bounded recent-history path used independently of paginated history.
- The query now joins `lila_messages` with `lila_turn_metadata` and validates presence, owner/conversation/assistant-sequence binding, provider/model, fallback provenance and identity revision before decrypting/returning the message.
- Regression commit `f3293656d150264e0b1fff76b4394e65eb154bd5` adds a test that tampers the persisted model ID while leaving message ciphertext intact, then asserts recent-history retrieval fails closed with `LilaStoreIntegrityError`.
- This closes a read-path gap: paginated history already verified the MAC, but recent history previously checked only the transcript chain and AEAD message payload, allowing unauthenticated turn metadata to pass through that route.
- The test and code are implemented in the existing OPEN / Draft PR #147. Exact-head Backend CI on `f3293656d150264e0b1fff76b4394e65eb154bd5` has not yet been observed; no test pass is claimed.

## SQLite backup/restore publication cleanup — 2026-12-02

- Draft PR #147 code commit `53344d37a9110bea9fe9eacd8a16c5f5d2741680` removes pathname-based rollback deletion after a hard-link publication.
- A separate `lstat()` followed by `unlink()` is not an atomic compare-and-delete operation. If another writer replaces the destination between the calls, cleanup can remove the replacement.
- Published paths are now preserved after verification/fsync errors. `LilaStorePublicationUncertainError` tells the operator to inspect the destination before retrying.
- Backup database and signed manifest are still separate publications; the manifest is the restore commit marker. If manifest publication loses a race after the database link succeeds, the database-only orphan is not restorable and is not automatically removed.
- Restore validates the source and all encrypted records before publication. If the final directory fsync fails, the restored destination may already be visible; it is preserved and the caller receives an explicit uncertain-publication error.
- Regression tests inject a destination replacement between publication and fsync failure for both backup and restore, and prove that cleanup performs no subsequent pathname lookup/unlink. The competing-manifest test verifies that an orphan without a valid manifest is rejected by restore.
- Parent SHA `da29d5a757d21470d0072518816f44e54306b97e` passed Backend CI [#46929745744](https://github.com/pitgpt/project-galaxy-android/actions/runs/46929745744), including 420 backend tests and authenticated Ollama/llama.cpp/LM Studio E2E. New code commit requires exact-head Backend CI; no new-head pass is claimed.

# Component: Lila Core

## Authenticated turn-provenance integrity — SQLite schema v11 — 2026-12-02

- lila_messages.turn_metadata_mac stores a 32-byte HMAC for an assistant message with a corresponding lila_turn_metadata row. The HMAC uses the existing derived index key with a distinct lila-turn-metadata-v1 domain prefix.
- The authenticated payload binds the HMAC-derived owner and conversation keys, assistant sequence, provider ID, model ID, fallback source/provider/model/reason and identity revision. No storage key or plaintext message is copied into the MAC field.
- _insert_turn_metadata updates the assistant message MAC and inserts provenance in the same SQLite transaction. load_conversation_page verifies the MAC before returning provider/model/fallback/identity metadata. The backup/restore encrypted-record sweep verifies the same binding across all messages.
- A missing metadata row while the message MAC remains, or a metadata row without a matching MAC, is an integrity failure. Tampered provider/model/fallback/identity values are rejected even when the outer backup manifest is recomputed in a test.
- Schema v10→v11 migration adds the column and backfills existing metadata once. Because v10 had no authenticator for these fields, this migration authenticates the values present at upgrade time; it cannot establish their pre-upgrade history. The MAC does not detect deletion of an entire message plus its metadata; a separate append-only audit/checkpoint design would be needed for that threat.
- Regression coverage: history tamper rejection, metadata deletion rejection, v10 migration and re-signed-manifest restore rejection. Exact-head Backend CI [#46916423884](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916423884) and [#46916416117](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916416117) passed on code HEAD 063ebb08… (420 passed, 4 skipped, 1 warning).
- The same exact-head backend job passed authenticated production-composition chat/history/owner-isolation E2E with real Ollama, llama.cpp and LM Studio. This is Linux service-level evidence, not user Windows LM Studio validation.

## LM Studio headless provider E2E — local model-key resolution — 2026-12-02

- The existing provider-neutral Core scenario remains parameterized for llama.cpp and LM Studio. It exercises the production composition root, RS256 JWT/JWKS authentication, provider registration/probe, model discovery/selection, two real chat turns, encrypted SQLite history after application recreation and cross-owner isolation.
- Exact-head Backend CI [#46873078540](https://github.com/pitgpt/project-galaxy-android/actions/runs/46873078540) failed on prior HEAD `1bec48fcbe8ab10b9fa70ab4f31ffae67da9b8c9` because `lms load` was passed the Hugging Face repository slug. Import had succeeded; the CLI exposed the actual local key `qwen2.5-0.5b-instruct` and then waited at an interactive prompt.
- LM Studio documents `lms ls --json` as the machine-readable downloaded-model listing and `lms load <model_key>` as the load contract. The workflow now resolves `modelKey` by exact imported GGUF path, then loads that key under the stable API identifier `qwen2.5-0.5b-lmstudio`.
- Added a small CI-only resolver and six unit regressions. It ignores embedding models and rejects missing, ambiguous or keyless matches rather than selecting an arbitrary model.
- The exact-head Backend CI for the corrected commit must still prove LM Studio provisioning, loopback `/v1/models`, authenticated Core chat, history/model-selection persistence and owner isolation. No LM Studio live pass is claimed until that run is terminal PASS.
- This is Linux llmster service evidence, not validation of the user's Windows LM Studio desktop. Android/Windows client tests remain **DEFERRED / NOT TESTED**.


## Review-only Memory Engine consolidation planner — 2026-12-02

Draft PR #145 HEAD `9f3cfb5d330943590926c8d525ffe9e82432b65f`, OPEN / Draft, **71 ahead / 0 behind** #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`. Metadata BASE SHA is stale; live compare confirms the active ancestry.

- Existing memory contracts already provide episodic/semantic/identity/procedural types, provenance, confidence, importance, validity timestamps, typed links, corrections and owner-scoped durable timestamps. Retrieval already combines the encrypted HMAC term index, metadata ranking and encrypted semantic vectors; bounded keyset history and explicit durable vector backfill are implemented.
- Inspection found no prior consolidation planner. New `MemoryConsolidationProposal` and `MemoryConsolidationPlan` contracts in `memory.py` return immutable pair candidates with `requires_review=true` and `mutation_applied=false`.
- `SemanticMemorySearch.propose_consolidation` reads at most 128 already-indexed candidates for the authenticated owner and exact provider/model/dimension profile. It performs no embedding-provider request and no storage write.
- Candidate rules: normalized NFKC/casefold/whitespace exact duplicates, or cosine similarity at/above the conservative default 0.985; same memory type; overlapping validity intervals; not superseded or future-valid; and no existing direct link between the pair.
- The plan contains only memory IDs, type, similarity, reason and a truncation flag—no memory content, vector, owner ID, provider ID or model ID. It never creates a link, supersedes, merges or deletes a record.
- Four regressions cover exact duplicates without provider egress, semantic-overlap threshold/truncation, type/link/status/validity filtering and real SQLite owner isolation.
- Backend exact-head CI [#46843821691](https://github.com/pitgpt/project-galaxy-android/actions/runs/46843821691) **PASS**: 391 passed, 2 skipped, 1 existing warning. Android exact-head CI [#46843821692](https://github.com/pitgpt/project-galaxy-android/actions/runs/46843821692) remains IN PROGRESS.
- This is a review-candidate planner only, not a user-facing approval API, UI, scheduler or automatic consolidation. PR #145 remains OPEN / Draft; nothing is merged into main.

## Live verification boundary — 2026-12-02 11:35 MSK

- Main remains `fa790c1cfb30111463d469b00d056f107b448db2`; the SQLCipher/Keystore/backup stack is still Draft-only.
- Physical Android migration/recovery, hardware Keystore invalidation and real backup/restore remain NOT VERIFIED.
- Live LM Studio and cloud-provider execution on the user's Windows environment remain NOT VERIFIED.
- SDXL GPU inference on the RTX 5060 Ti remains NOT VERIFIED.
- PR #146 before this documentation refresh was at HEAD `cd8d96515c2a436fe22708791d683d3690ea8bc6`, 81/0 over main; exact-head CI [#46834755565](https://github.com/pitgpt/project-galaxy-android/actions/runs/46834755565) passed 3/3.

## Live Compose memory-backfill E2E lifecycle correction — 2026-12-02

Draft PR #145 current HEAD `069da4e14dd9adac9a4900c92e6697eaa50527e3`, OPEN / Draft, **66 ahead / 0 behind** #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`. The branch retains the existing Core, owner-scoped memory store, authenticated transport and Ollama embedding adapter.

- The previous exact-head Android run [#46792389928](https://github.com/pitgpt/project-galaxy-android/actions/runs/46792389928) failed only in the live API 33 E2E. The failing test's cleanup invoked `composeRule.setContent { }` after its initial `setContent`, which Compose rejects with `Cannot call setContent twice per test!`.
- Commit [`069da4e`](https://github.com/pitgpt/project-galaxy-android/commit/069da4e14dd9adac9a4900c92e6697eaa50527e3) keeps a single Compose content root and disposes `LilaMemorySettingsScreen` by toggling the existing `screenVisible` state in `finally`, followed by `waitForIdle()`. The test-owned memory cleanup remains in the outer E2E cleanup path.
- The UI instrumentation regression `explicitBatchSurvivesScreenRecreationWithoutAnAutomaticSecondBatch` now exercises the same state-based unmount path. The live scenario continues to assert GET-only entry, one explicit POST, two real Ollama embeddings, durable COMPLETE checkpoint, screen recreation without a second POST and semantic retrieval.
- The exact-head Android workflow [#46808059861](https://github.com/pitgpt/project-galaxy-android/actions/runs/46808059861) and Backend workflow [#46808059947](https://github.com/pitgpt/project-galaxy-android/actions/runs/46808059947) are IN PROGRESS on `069da4e`; no PASS is claimed until terminal status.
- The failure on `967a06a` is superseded; its Backend CI [#46792389817](https://github.com/pitgpt/project-galaxy-android/actions/runs/46792389817) passed 387 tests, 2 skipped and one existing warning. That result does not validate `069da4e`.
- No live Android/Core memory-screen E2E success, physical-device verification, production backfill or user-Windows verification is claimed yet. PR #145 remains OPEN / Draft.

## Isolated memory backfill API/control and provider budgets — 2026-12-01

Draft PR #145 HEAD `a55b7643a170f562751f87d1e3be7cc5a971b0c6` extends the existing schema-v10 Memory Engine. The change adds no second store, service or worker.

- Both `GET` and `POST /v1/lila/memory/vector-backfill` require the existing validated Bearer JWT and derive the owner exclusively from the authenticated server principal.
- Both routes use a separate owner-keyed API/control limiter: **30 requests/minute and 1,440/day**, Redis namespace `galaxy:lila:memory-backfill-api` in production and an injected/process-local limiter in development/tests.
- Neither route consumes the ordinary `lila_turn_rate_limiter`. Exhausting model-turn quota therefore does not block backfill progress reads or explicit maintenance control.
- `POST` additionally uses the existing provider-egress budget: **1 batch/minute and 32/day**, Redis namespace `galaxy:lila:memory-backfill`. Busy/completed responses consume the API/control budget but do not spend the embedding-batch budget.
- GET remains provider-free. POST still executes at most one explicit batch of 1–16 records; no scheduler, background loop or implicit provider egress is introduced.
- API-limit responses are sanitized and retain only the safe `Retry-After` header. Limiter infrastructure failures fail closed with a generic 503.
- The response projection remains limited to state/count/timestamp fields. Principal IDs, HMAC keys, cursor keys, lease data, provider/model IDs, endpoint URLs, plaintext memory and vector values are not exposed.

Regression coverage proves that a rejected chat-turn limiter does not block GET or POST, that the API/control limiter is independent from the provider batch budget, and that control-limit failures are redacted before reaching clients.

**Prior exact-head evidence:** the immediately preceding code HEAD `bc462bc432ed82458116829755e33b3a98dc0382` completed Backend CI [#46731830171](https://github.com/pitgpt/project-galaxy-android/actions/runs/46731830171) PASS and Android CI [#46731830190](https://github.com/pitgpt/project-galaxy-android/actions/runs/46731830190) PASS (7/7 jobs). The exact-head Backend CI [#46739323109](https://github.com/pitgpt/project-galaxy-android/actions/runs/46739323109) and Android CI [#46739323111](https://github.com/pitgpt/project-galaxy-android/actions/runs/46739323111) subsequently passed on `a55b7643` (Android 7/7); these runs do not validate the newer Android-client HEAD `aad7485a`. PR #145 remains OPEN / Draft and is not merged.

## Durable owner-scoped semantic vector backfill — 2026-12-01

PR #145 current code HEAD: [54d36206b31770c559c0a6644e505eae3c62e23a](https://github.com/pitgpt/project-galaxy-android/commit/54d36206b31770c559c0a6644e505eae3c62e23a), OPEN / Draft, 52 ahead / 0 behind live base #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`. PR metadata still carries stale base SHA `cb790efdbff1f23a66ef9cb4dbcc75fbf09587bc`; live compare confirms the actual merge base is current #132 HEAD.

- SQLite schema v10 adds `lila_memory_vector_backfills`. It stores only owner/profile HMAC keys, an HMAC memory-key cursor, a keyed lease digest, expiry, completion and scanned-count metadata. It stores no memory text, provider/model identifiers, raw cursor IDs, embeddings or lease tokens.
- `SemanticMemorySearch.backfill_once` is an explicit bounded maintenance operation; it is not called by chat retrieval and no background scheduler or public route is added. The caller supplies the expected embedding dimension, which is checked against provider output.
- Each claim scans at most 16 owner memories in stable HMAC-key order for one exact provider/model/dimension profile. A five-minute keyed lease prevents concurrent workers from claiming the same active batch. Provider failures leave the lease to expire rather than immediately repeating an ambiguous request.
- Vectors are written through the existing AES-GCM/HMAC `SqliteLilaStore.save_memory_vectors` path. The durable cursor advances only after vector persistence and a lease-token compare-and-swap. A crash between those operations is recoverable: already-indexed records are skipped on the next claim.
- Saving, correcting or deleting owner memory resets that owner's checkpoints and invalidates in-flight leases. A stale claim cannot advance after a memory mutation. Superseded memories are scanned but not embedded; the cursor still advances.
- Regression coverage: process/store reopen and checkpoint resume; owner isolation and absence of plaintext/provider/model/lease data in SQLite; concurrent lease rejection and expiry recovery; stale-claim invalidation after memory correction; schema v9→v10 migration preserving encrypted memories and vectors.
- Exact-head Backend CI [#46718605659](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718605659) **PASS** (375 passed, 2 skipped, 1 existing Starlette/AnyIO warning; Compose secret-file and named-volume checks passed). Exact-head Android CI [#46718606156](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718606156) is **IN PROGRESS**: backend, Android unit, Windows PowerShell self-tests and ComfyUI CPU lifecycle have passed; instrumentation and live Ollama/llama.cpp/ComfyUI Android E2E remain active.
- The backfill tests use a deterministic fake embedding adapter. No real-provider historical backfill, automatic scheduling, production migration, physical Android verification or user-Windows verification is claimed.

## Latest bounded keyset historical semantic retrieval slice — 2026-12-01

PR #145 commit [13846aee](https://github.com/pitgpt/project-galaxy-android/commit/13846aee6f3bf8f9dfc1f73cf63ede68632f5d74) extends the existing encrypted Memory Engine; no second store, index or Core is introduced.

- Adds immutable MemoryVectorCursor and IndexedMemoryCandidatePage contracts. Their representations do not expose decrypted memories, vectors or cursor keys.
- SqliteLilaStore.load_indexed_memory_candidates now performs keyset pagination using (updated_at_ms DESC, memory_key ASC). The query fetches limit+1 rows to determine whether another page exists and returns a cursor derived from the last scanned row, including when stale/superseded rows were filtered out.
- The cursor carries an HMAC-derived memory resource key and a scope key derived from the exact owner/provider/model/dimension profile. The store rejects a cursor from another owner or embedding profile before querying.
- SemanticMemorySearch follows at most **three pages of up to 128 records** (maximum 384 historical candidates per query), checks page size, cursor progress and duplicate memory IDs, and merges results with the existing recent 31-record window. Cached historical vectors do not trigger new provider embedding calls.
- Each returned candidate still passes the existing owner-bound memory key, source-content HMAC, AES-GCM associated-data, encrypted payload schema and dimension checks. Superseded/future-valid records remain excluded; stale source digests are skipped.
- Regression coverage includes second-page semantic retrieval, non-advancing cursor rejection, SQLite pagination across multiple pages without duplicates, and cross-owner/cross-profile cursor rejection.
- Exact-head Backend CI [#46710079174](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079174) passed **371 tests, 2 skipped, 1 existing warning**. Exact-head Android CI [#46710079171](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079171) is still **IN PROGRESS**; Windows self-tests, backend, unit tests and ComfyUI CPU lifecycle passed, while instrumentation and full live Android/Core E2E remain active.

**Boundaries:** this is a bounded 384-candidate scan, not an exhaustive history scan or a durable continuation across separate queries. It does not backfill old unindexed records, change embedding profiles, or consolidate memories. FTS5 with plaintext terms remains intentionally absent. PR #145 remains OPEN / Draft and is not integrated into main.

## Previous associative memory retrieval slice — 2026-12-01 14:43 MSK

PR #145 commit [`d47197f`](https://github.com/pitgpt/project-galaxy-android/commit/d47197fc896db5bcd32ea95c9ce2cd89bab0df00) adds bounded one-hop associative retrieval to the existing owner-scoped Core context:

- Introduces a typed `MemoryAssociation` envelope carrying the source record, relation and validated target record.
- After lexical/metadata retrieval, `ContextAssembler` resolves at most 8 linked records by default (configurable ceiling 16) through `get_memory(principal_id, memory_id)`; the owner is always the authenticated server principal.
- Missing/other-owner records are skipped. Already-direct results and duplicate targets are not repeated. The traversal is one hop only; linked records are never recursively expanded.
- `supersedes` edges and records already marked `superseded` are excluded from active context. `contradicts` remains an explicit typed relation rather than silently merging conflicting facts.
- Future-valid linked records are withheld from current context. Expired records retain their validity metadata and can still be represented as historical context.
- OpenAI-compatible and native Ollama adapters serialize the same untrusted memory envelope. Internal memory IDs are not sent to the model; associations use the direct-memory source index and relation label.
- Regression tests cover authenticated-owner propagation, missing and already-direct targets, superseded corrections, contradictory links, one-hop bounds, future validity, and both provider prompt shapes.

The existing encrypted owner-bound HMAC lexical index and metadata ranking are unchanged. The first bounded query-time semantic retrieval is now implemented in the later slice above; a persistent encrypted vector index and consolidation remain open.

**Exact-head status at this Knowledge Base snapshot:** PR #145 HEAD `d47197fc896db5bcd32ea95c9ce2cd89bab0df00`, OPEN / Draft, 44 ahead / 0 behind live #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`. Backend CI [#46639157032](https://github.com/pitgpt/project-galaxy-android/actions/runs/46639157032) and Android CI [#46639157240](https://github.com/pitgpt/project-galaxy-android/actions/runs/46639157240) are **IN PROGRESS** on this exact HEAD. Do not mark the slice exact-head CI-passed until both are terminal.

PR #145 remains OPEN / Draft; not merged into main. Physical Android and user-Windows verification are not claimed.

## Previous metadata retrieval slice — 2026-12-01 10:47 MSK

PR #145 commit [`ff9d298`](https://github.com/pitgpt/project-galaxy-android/commit/ff9d29830eaadd137f02ab67e65aca9559fc1416) adds deterministic metadata-aware retrieval on top of the existing encrypted owner-scoped store:

- The primary lexical index remains an owner-bound HMAC token table. Query candidates are rechecked against authenticated plaintext after decryption; raw query terms and memory content are not written to the index.
- Ranking combines lexical relevance (0.85) with a bounded metadata score (0.15): status, confidence and importance. Lexical relevance therefore remains dominant; metadata only reranks relevant candidates.
- A record whose `valid_from_epoch_millis` is in the future is excluded from current context. An expired record remains searchable as history, but receives a 0.60 validity multiplier.
- Empty-query retrieval stays bounded to the newest result window; metadata reranks only that bounded set. The existing candidate/decryption caps and owner scoping remain intact.
- Three regression tests cover status/confidence/importance ordering, lexical relevance dominance, and future/expired validity.
- Exact-head Backend CI [#46601182651](https://github.com/pitgpt/project-galaxy-android/actions/runs/46601182651) passed (**333 passed, 2 skipped**). Exact-head Android CI [#46601182649](https://github.com/pitgpt/project-galaxy-android/actions/runs/46601182649) is still **PENDING** at this snapshot.

**FTS5 decision:** FTS5 is not currently used. The existing HMAC index already provides bounded lexical retrieval without plaintext term storage. A plaintext FTS5 index would weaken the current encrypted-at-rest boundary; any future FTS5 evaluation must index opaque HMAC tokens and pass a separate privacy/performance review.

PR #145 remains OPEN / Draft and is not integrated into main.

## Latest exact-head reliability update — 2026-12-01 08:03 MSK

PR #145 HEAD `74c939c72a5f4aa731c066724058dd83bef50917` separates model-turn quota from status-reconciliation quota:

- Production creates a Redis-backed per-user status limiter under the independent namespace `galaxy:lila:turn-status`.
- Development/tests use a distinct injected or in-memory status limiter.
- The status endpoint remains authenticated, owner-scoped and rate-limited, using the existing configured per-user minute/day limits.
- Regression test `test_turn_status_reconciliation_uses_separate_quota_after_turn_limit` commits one turn, observes HTTP 429 on replay, retrieves the completed response through GET status and asserts the model adapter was called exactly once.
- Android handles a post-send 429 by reconciling the same idempotency key; it never creates a second model call for a completed result and preserves pending/unknown ambiguity.
- Exact-head Backend CI [#46573431893](https://github.com/pitgpt/project-galaxy-android/actions/runs/46573431893) passed 1/1; exact-head Android CI [#46573431636](https://github.com/pitgpt/project-galaxy-android/actions/runs/46573431636) passed 7/7. PR remains OPEN / Draft, not merged into main.


## Назначение

Lila Core — provider-neutral identity, context and coordination layer shared by Galaxy Android, future Lila Desktop and other clients. It is not a particular LLM, UI application or separate persona. The same Core identity must survive model/provider and client changes.

The target architecture is described in docs/architecture/LILA_CORE_ARCHITECTURE.md. The implementation is currently being developed through open Draft PRs and must not be described as merged into main.

## Responsibility boundary

Lila Core is intended to own:
- canonical identity and identity revision;
- authenticated principal and tenant boundaries;
- conversation turn contracts;
- bounded context assembly;
- owner-scoped history and memory;
- provider-neutral ModelAdapter interfaces;
- model/provider routing and explicit fallback rules;
- durable task orchestration only after the separate Agentic Runtime implementation;
- security policy, action audit, verification and reflection proposal boundaries.

Clients render the results and expose user controls. Providers execute requests but do not own Lila identity, memory or policy.

## Current development slices

- PR #116 — foundational Lila Core contracts, ModelAdapter boundary and fake adapter.
- PR #118 — bounded context and memory reader contracts.
- PR #119–#121 — turn orchestration/service and authenticated turn API slices.
- PR #125 — durable owner-scoped history and memory.
- PR #126 — compose encrypted history with OpenAI-compatible model adapter.
- PR #127 — parallel authenticated Galaxy Android chat integration; retained OPEN/Draft, not canonical for the active product chain.
- PR #128–#129 — provider discovery, registry, egress validation and routing.
- PR #130 — canonical Android chat/provider configuration, selection UI and encrypted client-side integration for the active product chain.
- PR #145 — canonical versioned identity snapshot and common prompt envelope.

See each PR for actual branch/base, changed files, current head and exact-head CI. The PR numbers describe development slices, not main integration.

## Android chat branch selection — 2026-12-01

PR #127 and PR #130 are parallel, not ancestor/descendant. Live compare #127→#130 is diverged (116 ahead / 2 behind). The shared Android CI workflow and nine Kotlin source/test paths were compared at both branch heads. The #130 versions retain the inspected #127 chat/history API and test surface while adding provider configuration, encrypted client storage, pending-turn commit/status reconciliation and ambiguous-outcome coverage. #130 is therefore the canonical Android path for #129→#130→#132→#145. #127 remains OPEN/Draft and untouched. The two #127-only commits were reviewed: one changes only the Android CI branch filter; the other is a merge commit whose two docs are byte-identical on #130. The net branch-only delta contains no unique Kotlin/backend product code. See issue #144 comments [#7297075835](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297075835) and [#7297149159](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297149159).

## Context and memory

The Core context model separates:
- current conversation messages;
- retrieved relevant memories;
- canonical global Lila identity.

Owner-specific preferences, goals, memories and history must be scoped by principal derived from validated JWT. They are not global identity fields and must not leak between owners.

Context assembly is bounded: the code in the identity development branch limits history and memory counts and validates the context model. The canonical identity is loaded and digest-validated before owner history/memory is assembled. The provider connection test path now follows the same fail-closed rule and resolves identity before owner-scoped provider configuration or egress. Do not remove the required identity field to weaken the contract.

## Identity

Canonical identity is owned only by Lila Core:
- stable agent ID: lila.primary;
- schema version 1;
- display name/persona, communication principles and safety boundaries;
- optional opaque visual/voice reference IDs;
- SHA-256 digest of the normalized provider-neutral snapshot.

The snapshot is global. Owner-specific memories, project context, user goals and preferences stay in per-owner storage derived from validated JWT. Identity is digest-validated before owner history/memory is read; failure is explicit and fail-closed.

Draft PR #145 HEAD `ea0859f61892ebee09c9e92176888434d49616bb` implements the server snapshot, authenticated GET /v1/lila/identity, shared Core-authored prompt envelope, fail-closed provider connection path, server-owned canonical/legacy provenance, Android HttpLilaIdentityRepository, and agent_id / identity_revision validation on normal and completed idempotent turn responses.

The Core durable history stores identity revision in SQLite schema 7→8. Android persists each assistant message's revision in encrypted Room history (schema 6→7); additive migration preserves older rows as NULL. Legacy remote rows retain locally stored revisions instead of erasing them.

Exact-head Backend CI run #46326872686 passed. Android CI run #46326872679 passed 7/7 jobs, including Android instrumentation and live API 33 Android/Core E2E. The live E2E verified the same revision across Ollama, llama.cpp and explicit fallback, remote history, Room persistence, independent encrypted database reopen and same-conversation ComfyUI CPU image history.

The Android repository is exposed through GalaxyApplication. GalaxyHome now offers a read-only identity-profile screen backed by that repository; failed reads are visible/retryable and never substitute a local profile. Two Compose tests cover rendering and fail-closed error/redaction/retry. Physical-device verification is not claimed. This is Implemented + exact-head CI-tested in Draft PR #145, not merged into main.

## Model/provider routing

Model Router selects execution provider/model using task requirements, capabilities, privacy, latency, cost and availability. It does not change Lila identity and does not grant tool permissions.

Provider adapters should normalize requests and results. Current development includes:
- OpenAI-compatible HTTP endpoint adapter;
- native Ollama adapter;
- provider registry/configuration;
- local egress controls and allow-lists;
- model discovery/probe;
- per-conversation provider/model selection.

Provider fallback must be explicit, bounded and based on a safe failure category. Ambiguous failures after request transmission must not be retried blindly.

## What is not yet a general Agentic Runtime

Normal chat turns, avatar events and ComfyUI image-generation jobs do not create a general-purpose agent executor. The general task lifecycle, Tool Registry, Policy Gate, plan-bound approvals, bounded Execution Engine and Verification Engine are still planned architecture work under PR #143 / issue #144.

## Sources

- docs/architecture/LILA_CORE_ARCHITECTURE.md in main.
- Draft PR #116 and PR #118–#130 for Core slices.
- Draft PR #145 for identity snapshot implementation and its exact-head CI evidence.
- Draft PR #143 for future Agentic Runtime ownership boundaries.


## Live branch state — 2026-11-29 17:58 MSK

- Foundation PR #116: HEAD `48bf3daab5a7607cded35b0bd16f7c7fa576af72`, 14 ahead / 0 behind main; exact-head Android CI #46265042683 PASS (3/3).
- Context/memory PR #118: HEAD `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`, 6 ahead / 0 behind #116; exact-head Backend CI #46270245081 PASS.
- Turn-service PR #119: HEAD `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`, 8 ahead / 0 behind #118; exact-head Backend CI #46275718155 PASS (47 passed, 1 deprecation warning). The merge tree includes the current #118 documentation ancestry and preserves #119's five non-overlapping adapter/service/test paths.
- Authenticated API PR #121 is 6 ahead / 6 behind the new #119 base. Reconcile this immediate child before editing its implementation or propagating the stack further.
- All these changes remain in OPEN / Draft branches. No main integration, physical-device verification or user-Windows verification is claimed.

## Live branch state — 2026-11-29 19:03 MSK

- Foundation PR #116: HEAD `48bf3daab5a7607cded35b0bd16f7c7fa576af72`, 14 ahead / 0 behind main; exact-head Android CI #46265042683 PASS (3/3).
- Context/memory PR #118: HEAD `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`, 6 ahead / 0 behind #116; exact-head Backend CI #46270245081 PASS.
- Turn-service PR #119: HEAD `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`, 8 ahead / 0 behind #118; exact-head Backend CI #46275718155 PASS (47 passed, 1 warning).
- Authenticated API PR #121: HEAD `4456fc58f86781461f5e7a7b93763577a20a29d6`, 7 ahead / 0 behind #119; exact-head Backend CI #46282105699 PASS (64 passed, 1 warning). The branch includes the current #119 tree and preserves all five #121-owned backend paths.
- Durable history/memory PR #125: HEAD `465955cac881e83f7466bff4131b03c70976ef98`, 5 ahead / 7 behind new #121. Its API test fixture overlaps #121's test path and must be merged additively before synchronization.
- PR #121 is only the authenticated API boundary and per-user limiter. The production app composition root still does not inject a real persistent/model-powered Core service; the endpoint returns 503 when the service is absent. #125/#126 must close persistence and real-provider composition before P0-B can be accepted.
- PR #146 prior HEAD `e368152fae3857f64570c488a16fd8c94b1a06ce` passed exact-head Android CI #46275870423 (3/3) after a targeted unit-job retry. This appended Knowledge Base update is a new HEAD and is not yet CI-tested.
- These remain Draft-branch implementation/test states only. Nothing is integrated into main or verified on a physical Android/Windows target.


## Live branch state — 2026-11-29 20:07 MSK

- Authenticated API PR #121: HEAD `4456fc58f86781461f5e7a7b93763577a20a29d6`, 7 ahead / 0 behind #119; exact-head Backend CI #46282105699 PASS (64 passed, 1 warning).
- Durable history/memory PR #125: synchronized HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525`, 6 ahead / 0 behind #121. Two-parent merge preserves #121 as first parent and old #125 as second; API tests were merged additively. Exact-head Backend CI #46287711285 PASS (79 passed, 1 warning).
- #125's service now requires `ConversationHistoryWriter`; the store encrypts message/memory content with AES-GCM, uses owner/resource HMAC keys, WAL/FULL commits and atomic paired turn writes. Wrong key, ciphertext tampering, cross-owner access, concurrent appends and migration/index bounds have regression tests.
- Immediate child PR #126 remains at `fbb99039733d81299fa91bdce0737dccbb8e3f13` and is 38 ahead / 8 behind the new #125 HEAD. It is the next dependency; its model-composition changes must be preserved during forward synchronization.
- #121's API service remains optional injection by design. A production Core composition root is not proven by #121 or #125 alone; do not mark the authenticated endpoint ready solely from these slices.
- These are OPEN / Draft branch and exact-head CI states. No main integration, production deployment, physical-device or user-Windows verification is claimed.


## Live P0-B composition update — 2026-11-29

### OpenAI-compatible composition (Draft PR #126)

- Previous HEAD `fbb99039733d81299fa91bdce0737dccbb8e3f13` was forward-synchronized with current durable-history PR #125 HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525` using merge commit `f5e9e2a5981308d708ca1b94d0da45a5a4c29109` (base first parent, prior #126 HEAD second parent).
- Current #126 branch compare is 39 ahead / 0 behind its live #125 base. Only the two parent-side architecture/research documentation files were absent from the old #126 tree; the backend composition and test paths were preserved.
- Exact-head Backend CI [#46293330272](https://github.com/pitgpt/project-galaxy-android/actions/runs/46293330272) passed: **129 passed, 1 existing Starlette/AnyIO warning**. It validates Compose configuration, backend image build, named-volume persistence across container recreation and the full backend regression suite.
- The adapter uses HTTPX and the OpenAI Chat Completions-compatible request/response shape. FastAPI lifespan composes the Core context assembler, encrypted SQLite store and configured provider. The Docker backend runs as non-root with a private named local volume. Credentials are runtime-injected and masked in CI; no provider/storage key is committed.
- SQLite idempotency stores an encrypted replayable response and prevents duplicate provider execution. A pending reservation after an ambiguous provider outcome or process crash is intentionally not auto-replayed; stale-reservation reconciliation remains open.
- No live cloud/local model request, Android chat E2E, physical device, production deployment or horizontal multi-instance SQLite acceptance is claimed for this HEAD.

### Identity and client reconciliation still required

- The generic default prompt in #126 is not the canonical identity contract. PR #145 carries the server-owned `lila.primary` snapshot, digest validation, provider-neutral identity envelope, provenance and Android projection on a separate downstream stack. Its earlier E2E results must be rerun after the relevant ancestry is synchronized.
- Android authenticated chat consumer is in PR #127. Current #127 HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f` is 28 ahead / 0 behind live #126 HEAD `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`; exact-head push and PR Android CI runs #46298135533 and #46298140866 both passed 3/3 jobs.
- Provider discovery PR #128 is now HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63`, 4 ahead / 0 behind live #126, with exact-head Backend CI #46303867073 PASS (145 passed, 1 warning); tests are protocol mocks only. PR #129 is now synchronized at HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`, 58 ahead / 0 behind current #128; exact-head Backend CI #46309976608 passed (226 passed, 1 warning). PR #130 is the next blocker at 79 ahead / 11 behind the new #129 head. #130–#132–#145 remain aligned with immediate parents but inherit the old #128 ancestry.

Status: PR #126 Implemented + exact-head Backend CI-tested in Draft; not integrated into main and not target-environment verified.


## Live branch state — 2026-11-29 23:00 MSK

- #126 current HEAD `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`, exact Backend CI #46293330272 PASS (129 passed, 1 warning).
- #127 current HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f`, 28/0 over #126; exact push and PR Android CI #46298135533 / #46298140866 PASS, 3/3 each.
- #128 current HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63`, 4/0 over #126; exact Backend CI #46303867073 PASS (145 passed, 1 warning). The route is a bounded non-generative `/models` probe and its LM Studio/Ollama/llama.cpp contracts use MockTransport.
- #129 is 57/10 diverged from updated #128; do not treat its old run as validation against the new parent. Inspect its overlapping registry/egress paths before forward synchronization.
- #130 → #132 → #145 remain 79/0, 163/0 and 23/0 over their immediate parents respectively, with prior exact-head CI PASS. Their full identity/provider/image E2E must be rerun after the refreshed root is propagated.
- All implementation remains in OPEN / Draft branches; nothing is integrated into main. No physical-device or user-Windows verification is claimed.


## Live P0-C provider registry synchronization — 2026-11-30 00:04 MSK

- PR #129 HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541` is a normal two-parent merge: current #128 HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63` first, previous #129 HEAD `0cc2276b80eb1b51589b6c1b3340db938b0b778f` second. Live compare: **58 ahead / 0 behind** #128. The parent delta was limited to two non-overlapping architecture/research documents; provider registry implementation and tests were retained.
- Exact-head Backend CI [#46309976608](https://github.com/pitgpt/project-galaxy-android/actions/runs/46309976608) passed **226 tests**, one existing Starlette/AnyIO deprecation warning, Compose validation, backend image build, mounted-secret validation and named-volume recreation smoke.
- The owner-managed catalog stores provider endpoint/model/credential payloads under AES-GCM with owner/resource-bound HMAC indexes. Per-conversation selection is encrypted and owner-scoped. The resolver requires an explicit selection when an owner has managed providers; deleted/disabled selections fail closed and are never silently replaced.
- Outbound provider traffic uses a custom DNS-pinned transport: cloud DNS answers must all be globally routable; local providers are limited to loopback or the explicit `host.docker.internal` gateway and operator-allowed ports; proxy environment and redirects are disabled. The connection-test route is non-generative; the separate chat-test route is explicit, rate-limited and distinguishes safe pre-send connect failures from ambiguous post-send outcomes.
- Regression coverage includes owner isolation, restart persistence, ciphertext tampering, endpoint validation, mixed public/private DNS rejection, redirect/port controls, provider selection, idempotent replay, no-silent-fallback behavior and local loopback socket execution. This is Draft CI evidence, not live LM Studio/cloud endpoint acceptance.
- PR #130 is now **79 ahead / 11 behind** #129 (merge base old #129 HEAD); synchronize it next while preserving SQLCipher/Keystore/encrypted-media tests. #132 (163/0 over #130) and #145 (23/0 over #132) remain aligned only with their immediate parents and require sequential propagation plus new exact-head CI.

Status: PR #129 Implemented + exact-head Backend CI-tested in OPEN / Draft; not integrated into main and not target-runtime verified.


## Live exact-head validation — 2026-11-30 04:03 MSK

- PR #145 HEAD `ea0859f61892ebee09c9e92176888434d49616bb`, branch `feature/lila-core-identity-snapshot`, is 24 ahead / 0 behind current #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`. The merge base equals the current #132 head.
- Exact-head Backend CI [#46326872686](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872686): PASS.
- Exact-head Android CI [#46326872679](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872679): PASS, 7/7 jobs — backend tests, Android unit tests, instrumentation, Windows PowerShell 5.1/7 self-tests, authenticated ComfyUI CPU lifecycle, live Ollama + llama.cpp + ComfyUI Android/Core E2E, and Debug APK build.
- The Android workflow ran from 00:06:05Z to 00:28:36Z (22m31s), below the 30-minute delay threshold. No job remains queued or in progress.
- Live API 33 E2E is CI/emulator evidence only. It is not physical Android, user-Windows LM Studio, live cloud-provider, SDXL GPU or Desktop executable verification.
- Ambiguous provider outcomes remain at-most-once: the status API exposes `outcome_unknown`, the reservation is not automatically released, and Android surfaces the warning instead of retrying a potentially billable generation.
- PR #145 remains OPEN / Draft, not merged. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`.
## Isolated memory backfill API/control and provider budgets — 2026-12-01

Draft PR #145 HEAD `a55b7643a170f562751f87d1e3be7cc5a971b0c6` extends the existing schema-v10 Memory Engine. The change adds no second store, service or worker.

- Both `GET` and `POST /v1/lila/memory/vector-backfill` require the existing validated Bearer JWT and derive the owner exclusively from the authenticated server principal.
- Both routes use a separate owner-keyed API/control limiter: **30 requests/minute and 1,440/day**, Redis namespace `galaxy:lila:memory-backfill-api` in production and an injected/process-local limiter in development/tests.
- Neither route consumes the ordinary `lila_turn_rate_limiter`. Exhausting model-turn quota therefore does not block backfill progress reads or explicit maintenance control.
- `POST` additionally uses the existing provider-egress budget: **1 batch/minute and 32/day**, Redis namespace `galaxy:lila:memory-backfill`. Busy/completed responses consume the API/control budget but do not spend the embedding-batch budget.
- GET remains provider-free. POST still executes at most one explicit batch of 1–16 records; no scheduler, background loop or implicit provider egress is introduced.
- API-limit responses are sanitized and retain only the safe `Retry-After` header. Limiter infrastructure failures fail closed with a generic 503.
- The response projection remains limited to state/count/timestamp fields. Principal IDs, HMAC keys, cursor keys, lease data, provider/model IDs, endpoint URLs, plaintext memory and vector values are not exposed.

Regression coverage proves that a rejected chat-turn limiter does not block GET or POST, that the API/control limiter is independent from the provider batch budget, and that control-limit failures are redacted before reaching clients.

**Prior exact-head evidence:** the immediately preceding code HEAD `bc462bc432ed82458116829755e33b3a98dc0382` completed Backend CI [#46731830171](https://github.com/pitgpt/project-galaxy-android/actions/runs/46731830171) PASS and Android CI [#46731830190](https://github.com/pitgpt/project-galaxy-android/actions/runs/46731830190) PASS (7/7 jobs). The exact-head Backend CI [#46739323109](https://github.com/pitgpt/project-galaxy-android/actions/runs/46739323109) and Android CI [#46739323111](https://github.com/pitgpt/project-galaxy-android/actions/runs/46739323111) subsequently passed on `a55b7643` (Android 7/7); these runs do not validate the newer Android-client HEAD `aad7485a`. PR #145 remains OPEN / Draft and is not merged.

## Durable owner-scoped semantic vector backfill — 2026-12-01

PR #145 current code HEAD: [54d36206b31770c559c0a6644e505eae3c62e23a](https://github.com/pitgpt/project-galaxy-android/commit/54d36206b31770c559c0a6644e505eae3c62e23a), OPEN / Draft, 52 ahead / 0 behind live base #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`. PR metadata still carries stale base SHA `cb790efdbff1f23a66ef9cb4dbcc75fbf09587bc`; live compare confirms the actual merge base is current #132 HEAD.

- SQLite schema v10 adds `lila_memory_vector_backfills`. It stores only owner/profile HMAC keys, an HMAC memory-key cursor, a keyed lease digest, expiry, completion and scanned-count metadata. It stores no memory text, provider/model identifiers, raw cursor IDs, embeddings or lease tokens.
- `SemanticMemorySearch.backfill_once` is an explicit bounded maintenance operation; it is not called by chat retrieval and no background scheduler or public route is added. The caller supplies the expected embedding dimension, which is checked against provider output.
- Each claim scans at most 16 owner memories in stable HMAC-key order for one exact provider/model/dimension profile. A five-minute keyed lease prevents concurrent workers from claiming the same active batch. Provider failures leave the lease to expire rather than immediately repeating an ambiguous request.
- Vectors are written through the existing AES-GCM/HMAC `SqliteLilaStore.save_memory_vectors` path. The durable cursor advances only after vector persistence and a lease-token compare-and-swap. A crash between those operations is recoverable: already-indexed records are skipped on the next claim.
- Saving, correcting or deleting owner memory resets that owner's checkpoints and invalidates in-flight leases. A stale claim cannot advance after a memory mutation. Superseded memories are scanned but not embedded; the cursor still advances.
- Regression coverage: process/store reopen and checkpoint resume; owner isolation and absence of plaintext/provider/model/lease data in SQLite; concurrent lease rejection and expiry recovery; stale-claim invalidation after memory correction; schema v9→v10 migration preserving encrypted memories and vectors.
- Exact-head Backend CI [#46718605659](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718605659) **PASS** (375 passed, 2 skipped, 1 existing Starlette/AnyIO warning; Compose secret-file and named-volume checks passed). Exact-head Android CI [#46718606156](https://github.com/pitgpt/project-galaxy-android/actions/runs/46718606156) is **IN PROGRESS**: backend, Android unit, Windows PowerShell self-tests and ComfyUI CPU lifecycle have passed; instrumentation and live Ollama/llama.cpp/ComfyUI Android E2E remain active.
- The backfill tests use a deterministic fake embedding adapter. No real-provider historical backfill, automatic scheduling, production migration, physical Android verification or user-Windows verification is claimed.

## Latest bounded keyset historical semantic retrieval slice — 2026-12-01

PR #145 commit [13846aee](https://github.com/pitgpt/project-galaxy-android/commit/13846aee6f3bf8f9dfc1f73cf63ede68632f5d74) extends the existing encrypted Memory Engine; no second store, index or Core is introduced.

- Adds immutable MemoryVectorCursor and IndexedMemoryCandidatePage contracts. Their representations do not expose decrypted memories, vectors or cursor keys.
- SqliteLilaStore.load_indexed_memory_candidates now performs keyset pagination using (updated_at_ms DESC, memory_key ASC). The query fetches limit+1 rows to determine whether another page exists and returns a cursor derived from the last scanned row, including when stale/superseded rows were filtered out.
- The cursor carries an HMAC-derived memory resource key and a scope key derived from the exact owner/provider/model/dimension profile. The store rejects a cursor from another owner or embedding profile before querying.
- SemanticMemorySearch follows at most **three pages of up to 128 records** (maximum 384 historical candidates per query), checks page size, cursor progress and duplicate memory IDs, and merges results with the existing recent 31-record window. Cached historical vectors do not trigger new provider embedding calls.
- Each returned candidate still passes the existing owner-bound memory key, source-content HMAC, AES-GCM associated-data, encrypted payload schema and dimension checks. Superseded/future-valid records remain excluded; stale source digests are skipped.
- Regression coverage includes second-page semantic retrieval, non-advancing cursor rejection, SQLite pagination across multiple pages without duplicates, and cross-owner/cross-profile cursor rejection.
- Exact-head Backend CI [#46710079174](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079174) passed **371 tests, 2 skipped, 1 existing warning**. Exact-head Android CI [#46710079171](https://github.com/pitgpt/project-galaxy-android/actions/runs/46710079171) is still **IN PROGRESS**; Windows self-tests, backend, unit tests and ComfyUI CPU lifecycle passed, while instrumentation and full live Android/Core E2E remain active.

**Boundaries:** this is a bounded 384-candidate scan, not an exhaustive history scan or a durable continuation across separate queries. It does not backfill old unindexed records, change embedding profiles, or consolidate memories. FTS5 with plaintext terms remains intentionally absent. PR #145 remains OPEN / Draft and is not integrated into main.

## Previous associative memory retrieval slice — 2026-12-01 14:43 MSK

PR #145 commit [`d47197f`](https://github.com/pitgpt/project-galaxy-android/commit/d47197fc896db5bcd32ea95c9ce2cd89bab0df00) adds bounded one-hop associative retrieval to the existing owner-scoped Core context:

- Introduces a typed `MemoryAssociation` envelope carrying the source record, relation and validated target record.
- After lexical/metadata retrieval, `ContextAssembler` resolves at most 8 linked records by default (configurable ceiling 16) through `get_memory(principal_id, memory_id)`; the owner is always the authenticated server principal.
- Missing/other-owner records are skipped. Already-direct results and duplicate targets are not repeated. The traversal is one hop only; linked records are never recursively expanded.
- `supersedes` edges and records already marked `superseded` are excluded from active context. `contradicts` remains an explicit typed relation rather than silently merging conflicting facts.
- Future-valid linked records are withheld from current context. Expired records retain their validity metadata and can still be represented as historical context.
- OpenAI-compatible and native Ollama adapters serialize the same untrusted memory envelope. Internal memory IDs are not sent to the model; associations use the direct-memory source index and relation label.
- Regression tests cover authenticated-owner propagation, missing and already-direct targets, superseded corrections, contradictory links, one-hop bounds, future validity, and both provider prompt shapes.

The existing encrypted owner-bound HMAC lexical index and metadata ranking are unchanged. The first bounded query-time semantic retrieval is now implemented in the later slice above; a persistent encrypted vector index and consolidation remain open.

**Exact-head status at this Knowledge Base snapshot:** PR #145 HEAD `d47197fc896db5bcd32ea95c9ce2cd89bab0df00`, OPEN / Draft, 44 ahead / 0 behind live #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`. Backend CI [#46639157032](https://github.com/pitgpt/project-galaxy-android/actions/runs/46639157032) and Android CI [#46639157240](https://github.com/pitgpt/project-galaxy-android/actions/runs/46639157240) are **IN PROGRESS** on this exact HEAD. Do not mark the slice exact-head CI-passed until both are terminal.

PR #145 remains OPEN / Draft; not merged into main. Physical Android and user-Windows verification are not claimed.

## Previous metadata retrieval slice — 2026-12-01 10:47 MSK

PR #145 commit [`ff9d298`](https://github.com/pitgpt/project-galaxy-android/commit/ff9d29830eaadd137f02ab67e65aca9559fc1416) adds deterministic metadata-aware retrieval on top of the existing encrypted owner-scoped store:

- The primary lexical index remains an owner-bound HMAC token table. Query candidates are rechecked against authenticated plaintext after decryption; raw query terms and memory content are not written to the index.
- Ranking combines lexical relevance (0.85) with a bounded metadata score (0.15): status, confidence and importance. Lexical relevance therefore remains dominant; metadata only reranks relevant candidates.
- A record whose `valid_from_epoch_millis` is in the future is excluded from current context. An expired record remains searchable as history, but receives a 0.60 validity multiplier.
- Empty-query retrieval stays bounded to the newest result window; metadata reranks only that bounded set. The existing candidate/decryption caps and owner scoping remain intact.
- Three regression tests cover status/confidence/importance ordering, lexical relevance dominance, and future/expired validity.
- Exact-head Backend CI [#46601182651](https://github.com/pitgpt/project-galaxy-android/actions/runs/46601182651) passed (**333 passed, 2 skipped**). Exact-head Android CI [#46601182649](https://github.com/pitgpt/project-galaxy-android/actions/runs/46601182649) is still **PENDING** at this snapshot.

**FTS5 decision:** FTS5 is not currently used. The existing HMAC index already provides bounded lexical retrieval without plaintext term storage. A plaintext FTS5 index would weaken the current encrypted-at-rest boundary; any future FTS5 evaluation must index opaque HMAC tokens and pass a separate privacy/performance review.

PR #145 remains OPEN / Draft and is not integrated into main.

## Latest exact-head reliability update — 2026-12-01 08:03 MSK

PR #145 HEAD `74c939c72a5f4aa731c066724058dd83bef50917` separates model-turn quota from status-reconciliation quota:

- Production creates a Redis-backed per-user status limiter under the independent namespace `galaxy:lila:turn-status`.
- Development/tests use a distinct injected or in-memory status limiter.
- The status endpoint remains authenticated, owner-scoped and rate-limited, using the existing configured per-user minute/day limits.
- Regression test `test_turn_status_reconciliation_uses_separate_quota_after_turn_limit` commits one turn, observes HTTP 429 on replay, retrieves the completed response through GET status and asserts the model adapter was called exactly once.
- Android handles a post-send 429 by reconciling the same idempotency key; it never creates a second model call for a completed result and preserves pending/unknown ambiguity.
- Exact-head Backend CI [#46573431893](https://github.com/pitgpt/project-galaxy-android/actions/runs/46573431893) passed 1/1; exact-head Android CI [#46573431636](https://github.com/pitgpt/project-galaxy-android/actions/runs/46573431636) passed 7/7. PR remains OPEN / Draft, not merged into main.


## Назначение

Lila Core — provider-neutral identity, context and coordination layer shared by Galaxy Android, future Lila Desktop and other clients. It is not a particular LLM, UI application or separate persona. The same Core identity must survive model/provider and client changes.

The target architecture is described in docs/architecture/LILA_CORE_ARCHITECTURE.md. The implementation is currently being developed through open Draft PRs and must not be described as merged into main.

## Responsibility boundary

Lila Core is intended to own:
- canonical identity and identity revision;
- authenticated principal and tenant boundaries;
- conversation turn contracts;
- bounded context assembly;
- owner-scoped history and memory;
- provider-neutral ModelAdapter interfaces;
- model/provider routing and explicit fallback rules;
- durable task orchestration only after the separate Agentic Runtime implementation;
- security policy, action audit, verification and reflection proposal boundaries.

Clients render the results and expose user controls. Providers execute requests but do not own Lila identity, memory or policy.

## Current development slices

- PR #116 — foundational Lila Core contracts, ModelAdapter boundary and fake adapter.
- PR #118 — bounded context and memory reader contracts.
- PR #119–#121 — turn orchestration/service and authenticated turn API slices.
- PR #125 — durable owner-scoped history and memory.
- PR #126 — compose encrypted history with OpenAI-compatible model adapter.
- PR #127 — parallel authenticated Galaxy Android chat integration; retained OPEN/Draft, not canonical for the active product chain.
- PR #128–#129 — provider discovery, registry, egress validation and routing.
- PR #130 — canonical Android chat/provider configuration, selection UI and encrypted client-side integration for the active product chain.
- PR #145 — canonical versioned identity snapshot and common prompt envelope.

See each PR for actual branch/base, changed files, current head and exact-head CI. The PR numbers describe development slices, not main integration.

## Android chat branch selection — 2026-12-01

PR #127 and PR #130 are parallel, not ancestor/descendant. Live compare #127→#130 is diverged (116 ahead / 2 behind). The shared Android CI workflow and nine Kotlin source/test paths were compared at both branch heads. The #130 versions retain the inspected #127 chat/history API and test surface while adding provider configuration, encrypted client storage, pending-turn commit/status reconciliation and ambiguous-outcome coverage. #130 is therefore the canonical Android path for #129→#130→#132→#145. #127 remains OPEN/Draft and untouched. The two #127-only commits were reviewed: one changes only the Android CI branch filter; the other is a merge commit whose two docs are byte-identical on #130. The net branch-only delta contains no unique Kotlin/backend product code. See issue #144 comments [#7297075835](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297075835) and [#7297149159](https://github.com/pitgpt/project-galaxy-android/issues/144#issuecomment-7297149159).

## Context and memory

The Core context model separates:
- current conversation messages;
- retrieved relevant memories;
- canonical global Lila identity.

Owner-specific preferences, goals, memories and history must be scoped by principal derived from validated JWT. They are not global identity fields and must not leak between owners.

Context assembly is bounded: the code in the identity development branch limits history and memory counts and validates the context model. The canonical identity is loaded and digest-validated before owner history/memory is assembled. The provider connection test path now follows the same fail-closed rule and resolves identity before owner-scoped provider configuration or egress. Do not remove the required identity field to weaken the contract.

## Identity

Canonical identity is owned only by Lila Core:
- stable agent ID: lila.primary;
- schema version 1;
- display name/persona, communication principles and safety boundaries;
- optional opaque visual/voice reference IDs;
- SHA-256 digest of the normalized provider-neutral snapshot.

The snapshot is global. Owner-specific memories, project context, user goals and preferences stay in per-owner storage derived from validated JWT. Identity is digest-validated before owner history/memory is read; failure is explicit and fail-closed.

Draft PR #145 HEAD `ea0859f61892ebee09c9e92176888434d49616bb` implements the server snapshot, authenticated GET /v1/lila/identity, shared Core-authored prompt envelope, fail-closed provider connection path, server-owned canonical/legacy provenance, Android HttpLilaIdentityRepository, and agent_id / identity_revision validation on normal and completed idempotent turn responses.

The Core durable history stores identity revision in SQLite schema 7→8. Android persists each assistant message's revision in encrypted Room history (schema 6→7); additive migration preserves older rows as NULL. Legacy remote rows retain locally stored revisions instead of erasing them.

Exact-head Backend CI run #46326872686 passed. Android CI run #46326872679 passed 7/7 jobs, including Android instrumentation and live API 33 Android/Core E2E. The live E2E verified the same revision across Ollama, llama.cpp and explicit fallback, remote history, Room persistence, independent encrypted database reopen and same-conversation ComfyUI CPU image history.

The Android repository is exposed through GalaxyApplication. GalaxyHome now offers a read-only identity-profile screen backed by that repository; failed reads are visible/retryable and never substitute a local profile. Two Compose tests cover rendering and fail-closed error/redaction/retry. Physical-device verification is not claimed. This is Implemented + exact-head CI-tested in Draft PR #145, not merged into main.

## Model/provider routing

Model Router selects execution provider/model using task requirements, capabilities, privacy, latency, cost and availability. It does not change Lila identity and does not grant tool permissions.

Provider adapters should normalize requests and results. Current development includes:
- OpenAI-compatible HTTP endpoint adapter;
- native Ollama adapter;
- provider registry/configuration;
- local egress controls and allow-lists;
- model discovery/probe;
- per-conversation provider/model selection.

Provider fallback must be explicit, bounded and based on a safe failure category. Ambiguous failures after request transmission must not be retried blindly.

## What is not yet a general Agentic Runtime

Normal chat turns, avatar events and ComfyUI image-generation jobs do not create a general-purpose agent executor. The general task lifecycle, Tool Registry, Policy Gate, plan-bound approvals, bounded Execution Engine and Verification Engine are still planned architecture work under PR #143 / issue #144.

## Sources

- docs/architecture/LILA_CORE_ARCHITECTURE.md in main.
- Draft PR #116 and PR #118–#130 for Core slices.
- Draft PR #145 for identity snapshot implementation and its exact-head CI evidence.
- Draft PR #143 for future Agentic Runtime ownership boundaries.


## Live branch state — 2026-11-29 17:58 MSK

- Foundation PR #116: HEAD `48bf3daab5a7607cded35b0bd16f7c7fa576af72`, 14 ahead / 0 behind main; exact-head Android CI #46265042683 PASS (3/3).
- Context/memory PR #118: HEAD `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`, 6 ahead / 0 behind #116; exact-head Backend CI #46270245081 PASS.
- Turn-service PR #119: HEAD `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`, 8 ahead / 0 behind #118; exact-head Backend CI #46275718155 PASS (47 passed, 1 deprecation warning). The merge tree includes the current #118 documentation ancestry and preserves #119's five non-overlapping adapter/service/test paths.
- Authenticated API PR #121 is 6 ahead / 6 behind the new #119 base. Reconcile this immediate child before editing its implementation or propagating the stack further.
- All these changes remain in OPEN / Draft branches. No main integration, physical-device verification or user-Windows verification is claimed.

## Live branch state — 2026-11-29 19:03 MSK

- Foundation PR #116: HEAD `48bf3daab5a7607cded35b0bd16f7c7fa576af72`, 14 ahead / 0 behind main; exact-head Android CI #46265042683 PASS (3/3).
- Context/memory PR #118: HEAD `401b8221e45fd5f454dfbcaf190a060ecbfc6d9a`, 6 ahead / 0 behind #116; exact-head Backend CI #46270245081 PASS.
- Turn-service PR #119: HEAD `52da7bc5f3f4d7970b9e569cce5320b9e1f1fcdd`, 8 ahead / 0 behind #118; exact-head Backend CI #46275718155 PASS (47 passed, 1 warning).
- Authenticated API PR #121: HEAD `4456fc58f86781461f5e7a7b93763577a20a29d6`, 7 ahead / 0 behind #119; exact-head Backend CI #46282105699 PASS (64 passed, 1 warning). The branch includes the current #119 tree and preserves all five #121-owned backend paths.
- Durable history/memory PR #125: HEAD `465955cac881e83f7466bff4131b03c70976ef98`, 5 ahead / 7 behind new #121. Its API test fixture overlaps #121's test path and must be merged additively before synchronization.
- PR #121 is only the authenticated API boundary and per-user limiter. The production app composition root still does not inject a real persistent/model-powered Core service; the endpoint returns 503 when the service is absent. #125/#126 must close persistence and real-provider composition before P0-B can be accepted.
- PR #146 prior HEAD `e368152fae3857f64570c488a16fd8c94b1a06ce` passed exact-head Android CI #46275870423 (3/3) after a targeted unit-job retry. This appended Knowledge Base update is a new HEAD and is not yet CI-tested.
- These remain Draft-branch implementation/test states only. Nothing is integrated into main or verified on a physical Android/Windows target.


## Live branch state — 2026-11-29 20:07 MSK

- Authenticated API PR #121: HEAD `4456fc58f86781461f5e7a7b93763577a20a29d6`, 7 ahead / 0 behind #119; exact-head Backend CI #46282105699 PASS (64 passed, 1 warning).
- Durable history/memory PR #125: synchronized HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525`, 6 ahead / 0 behind #121. Two-parent merge preserves #121 as first parent and old #125 as second; API tests were merged additively. Exact-head Backend CI #46287711285 PASS (79 passed, 1 warning).
- #125's service now requires `ConversationHistoryWriter`; the store encrypts message/memory content with AES-GCM, uses owner/resource HMAC keys, WAL/FULL commits and atomic paired turn writes. Wrong key, ciphertext tampering, cross-owner access, concurrent appends and migration/index bounds have regression tests.
- Immediate child PR #126 remains at `fbb99039733d81299fa91bdce0737dccbb8e3f13` and is 38 ahead / 8 behind the new #125 HEAD. It is the next dependency; its model-composition changes must be preserved during forward synchronization.
- #121's API service remains optional injection by design. A production Core composition root is not proven by #121 or #125 alone; do not mark the authenticated endpoint ready solely from these slices.
- These are OPEN / Draft branch and exact-head CI states. No main integration, production deployment, physical-device or user-Windows verification is claimed.


## Live P0-B composition update — 2026-11-29

### OpenAI-compatible composition (Draft PR #126)

- Previous HEAD `fbb99039733d81299fa91bdce0737dccbb8e3f13` was forward-synchronized with current durable-history PR #125 HEAD `57e1fbe9f91d951e5763fbd9f75d683865bb9525` using merge commit `f5e9e2a5981308d708ca1b94d0da45a5a4c29109` (base first parent, prior #126 HEAD second parent).
- Current #126 branch compare is 39 ahead / 0 behind its live #125 base. Only the two parent-side architecture/research documentation files were absent from the old #126 tree; the backend composition and test paths were preserved.
- Exact-head Backend CI [#46293330272](https://github.com/pitgpt/project-galaxy-android/actions/runs/46293330272) passed: **129 passed, 1 existing Starlette/AnyIO warning**. It validates Compose configuration, backend image build, named-volume persistence across container recreation and the full backend regression suite.
- The adapter uses HTTPX and the OpenAI Chat Completions-compatible request/response shape. FastAPI lifespan composes the Core context assembler, encrypted SQLite store and configured provider. The Docker backend runs as non-root with a private named local volume. Credentials are runtime-injected and masked in CI; no provider/storage key is committed.
- SQLite idempotency stores an encrypted replayable response and prevents duplicate provider execution. A pending reservation after an ambiguous provider outcome or process crash is intentionally not auto-replayed; stale-reservation reconciliation remains open.
- No live cloud/local model request, Android chat E2E, physical device, production deployment or horizontal multi-instance SQLite acceptance is claimed for this HEAD.

### Identity and client reconciliation still required

- The generic default prompt in #126 is not the canonical identity contract. PR #145 carries the server-owned `lila.primary` snapshot, digest validation, provider-neutral identity envelope, provenance and Android projection on a separate downstream stack. Its earlier E2E results must be rerun after the relevant ancestry is synchronized.
- Android authenticated chat consumer is in PR #127. Current #127 HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f` is 28 ahead / 0 behind live #126 HEAD `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`; exact-head push and PR Android CI runs #46298135533 and #46298140866 both passed 3/3 jobs.
- Provider discovery PR #128 is now HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63`, 4 ahead / 0 behind live #126, with exact-head Backend CI #46303867073 PASS (145 passed, 1 warning); tests are protocol mocks only. PR #129 is now synchronized at HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541`, 58 ahead / 0 behind current #128; exact-head Backend CI #46309976608 passed (226 passed, 1 warning). PR #130 is the next blocker at 79 ahead / 11 behind the new #129 head. #130–#132–#145 remain aligned with immediate parents but inherit the old #128 ancestry.

Status: PR #126 Implemented + exact-head Backend CI-tested in Draft; not integrated into main and not target-environment verified.


## Live branch state — 2026-11-29 23:00 MSK

- #126 current HEAD `f5e9e2a5981308d708ca1b94d0da45a5a4c29109`, exact Backend CI #46293330272 PASS (129 passed, 1 warning).
- #127 current HEAD `da66e03a471a7f9a57c5fb151c01bffd58c32a4f`, 28/0 over #126; exact push and PR Android CI #46298135533 / #46298140866 PASS, 3/3 each.
- #128 current HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63`, 4/0 over #126; exact Backend CI #46303867073 PASS (145 passed, 1 warning). The route is a bounded non-generative `/models` probe and its LM Studio/Ollama/llama.cpp contracts use MockTransport.
- #129 is 57/10 diverged from updated #128; do not treat its old run as validation against the new parent. Inspect its overlapping registry/egress paths before forward synchronization.
- #130 → #132 → #145 remain 79/0, 163/0 and 23/0 over their immediate parents respectively, with prior exact-head CI PASS. Their full identity/provider/image E2E must be rerun after the refreshed root is propagated.
- All implementation remains in OPEN / Draft branches; nothing is integrated into main. No physical-device or user-Windows verification is claimed.


## Live P0-C provider registry synchronization — 2026-11-30 00:04 MSK

- PR #129 HEAD `080eddbe7cdb1973a002bbc52bdb4785ef1f3541` is a normal two-parent merge: current #128 HEAD `f96f9704c317c4d6bc7758b35391d6076f424a63` first, previous #129 HEAD `0cc2276b80eb1b51589b6c1b3340db938b0b778f` second. Live compare: **58 ahead / 0 behind** #128. The parent delta was limited to two non-overlapping architecture/research documents; provider registry implementation and tests were retained.
- Exact-head Backend CI [#46309976608](https://github.com/pitgpt/project-galaxy-android/actions/runs/46309976608) passed **226 tests**, one existing Starlette/AnyIO deprecation warning, Compose validation, backend image build, mounted-secret validation and named-volume recreation smoke.
- The owner-managed catalog stores provider endpoint/model/credential payloads under AES-GCM with owner/resource-bound HMAC indexes. Per-conversation selection is encrypted and owner-scoped. The resolver requires an explicit selection when an owner has managed providers; deleted/disabled selections fail closed and are never silently replaced.
- Outbound provider traffic uses a custom DNS-pinned transport: cloud DNS answers must all be globally routable; local providers are limited to loopback or the explicit `host.docker.internal` gateway and operator-allowed ports; proxy environment and redirects are disabled. The connection-test route is non-generative; the separate chat-test route is explicit, rate-limited and distinguishes safe pre-send connect failures from ambiguous post-send outcomes.
- Regression coverage includes owner isolation, restart persistence, ciphertext tampering, endpoint validation, mixed public/private DNS rejection, redirect/port controls, provider selection, idempotent replay, no-silent-fallback behavior and local loopback socket execution. This is Draft CI evidence, not live LM Studio/cloud endpoint acceptance.
- PR #130 is now **79 ahead / 11 behind** #129 (merge base old #129 HEAD); synchronize it next while preserving SQLCipher/Keystore/encrypted-media tests. #132 (163/0 over #130) and #145 (23/0 over #132) remain aligned only with their immediate parents and require sequential propagation plus new exact-head CI.

Status: PR #129 Implemented + exact-head Backend CI-tested in OPEN / Draft; not integrated into main and not target-runtime verified.


## Live exact-head validation — 2026-11-30 04:03 MSK

- PR #145 HEAD `ea0859f61892ebee09c9e92176888434d49616bb`, branch `feature/lila-core-identity-snapshot`, is 24 ahead / 0 behind current #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`. The merge base equals the current #132 head.
- Exact-head Backend CI [#46326872686](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872686): PASS.
- Exact-head Android CI [#46326872679](https://github.com/pitgpt/project-galaxy-android/actions/runs/46326872679): PASS, 7/7 jobs — backend tests, Android unit tests, instrumentation, Windows PowerShell 5.1/7 self-tests, authenticated ComfyUI CPU lifecycle, live Ollama + llama.cpp + ComfyUI Android/Core E2E, and Debug APK build.
- The Android workflow ran from 00:06:05Z to 00:28:36Z (22m31s), below the 30-minute delay threshold. No job remains queued or in progress.
- Live API 33 E2E is CI/emulator evidence only. It is not physical Android, user-Windows LM Studio, live cloud-provider, SDXL GPU or Desktop executable verification.
- Ambiguous provider outcomes remain at-most-once: the status API exposes `outcome_unknown`, the reservation is not automatically released, and Android surfaces the warning instead of retrying a potentially billable generation.
- PR #145 remains OPEN / Draft, not merged. Main remains `fa790c1cfb30111463d469b00d056f107b448db2`.


## P0-A backup-policy evidence — 2026-12-02

The active Draft stack contains SQLCipher/Keystore-backed persistence and explicit legacy/cloud/device-transfer exclusions; main remains on the older unencrypted Room v2 baseline. PR #145 adds installed-APK resource checks and a merged-manifest verifier so source XML presence alone is not treated as proof of packaged policy.

Current exact-head evidence at HEAD `dc4594229e0edc261c8d3fb2f72359183a71c512`:
- Backend CI #46824898258 PASS: 387 passed, 2 skipped, 1 existing warning.
- Android CI #46824898213 IN PROGRESS; the verifier's own regression tests have passed, while instrumentation and Live Android/Core E2E are still running.

This does not close P0-A acceptance: physical-device SQLCipher migration/recovery, hardware Keystore invalidation and actual backup/restore remain unverified. No user database was accessed or modified.


## P0 durable Core SQLite backup/restore — 2026-12-02

SqliteLilaStore now supports explicit operator-initiated recovery of the existing encrypted conversation/memory/provider database.

- create_backup() snapshots the live database with SQLite's online backup API, including committed WAL data, then produces a single-file DELETE-journal snapshot and a storage-key-authenticated manifest.
- The manifest binds the exact database SHA-256, byte size, schema version and creation timestamp. Its HMAC key is derived from the existing 32-byte storage key; the key is never stored in the backup or manifest.
- restore_backup() verifies the HMAC, digest, SQLite structural integrity, foreign keys, schema and storage-key check before copying to a new destination. It refuses to overwrite an existing destination and does not replace an active database.
- Backend regressions cover encrypted history/memory round-trip after restore, owner isolation, WAL snapshotting, 0600 file permissions, wrong-key and tamper rejection, no-overwrite and insecure-directory failure.
- This is not a public API, scheduled backup service or off-site retention system. The separate image/media database and Redis are excluded; a production recovery drill remains open. PR #147 remains OPEN / Draft and is not integrated into main.



## Atomic no-clobber backup/restore publication — 2026-12-02

The previous `lexists()` preflight followed by `os.replace()` allowed a concurrent writer to create a final path in the gap and then be overwritten. The existing Core store now uses same-directory `os.link(source, destination, follow_symlinks=False)` for backup database, signed manifest and restored database publication.

- The link operation is the atomic create-if-absent gate. A racing target causes `FileExistsError`; there is no overwrite fallback.
- Rollback compares device/inode identity before unlinking, so it only removes a path that still refers to this operation's published temporary file.
- Temporary links are removed before directory fsync; the final private file returns to link count 1.
- Three regressions simulate a competing writer after the preflight check for the backup database, manifest and restore destination. They verify the competing bytes survive and no temporary files remain.
- The filesystem must support hard links within the private destination directory. The operation fails closed if publication is unsupported.
- Previous exact-head Backend CI on `3be98ab9…` passed (420 passed, 4 skipped, 1 warning; authenticated Ollama, llama.cpp and LM Studio E2E). New exact-head CI for this change is pending; no previous result is carried forward.


## Transcript completeness and authenticated conversation seals

SQLite schema v12 adds an HMAC chain for each owner-scoped conversation. Each message MAC binds owner/conversation indexes, sequence, role, creation timestamp, nonce and ciphertext digests, and the prior MAC. `lila_conversation_seals` stores an authenticated count/last-sequence/final-MAC head. Normal and idempotent turn writes extend the chain in the same transaction as the messages; history reads verify the complete chain in a consistent read snapshot. Backup/restore integrity sweeps verify every chain and seal.

The v11→v12 migration backfills existing rows without renumbering legacy sequence values, requiring only strict monotonicity so valid legacy conversations whose first retained sequence is greater than one remain readable. A detected gap, missing seal, invalid MAC, or head mismatch fails closed.

This does not detect deletion of an entire conversation together with its seal, rollback of the entire database to an earlier valid snapshot, or deletion of memory rows. Those need an external monotonic checkpoint/store-wide inventory. Full transcript verification is currently O(conversation length) on reads and appends.


### Authenticated v11 backup restore migration

Restore now accepts a signed schema-v11 backup manifest as a legacy source format. It authenticates the original manifest, database digest/size, SQLite integrity, schema shape, and storage-key check before any migration. The v11 artifact is copied into an exclusive private temporary file; the existing SQLite v11→v12 migration runs only against that copy. The migrated v12 database is then rechecked for schema, integrity, key check, AEAD records, transcript HMAC chains, and conversation seals before existing atomic no-replace publication to the new restore destination. The source backup and manifest are never rewritten.

Regression coverage downgrades a valid v12 backup fixture to the v11 shape, re-signs its test manifest with the test key, restores it, verifies the destination is v12 and readable, confirms source artifact bytes remain unchanged, and checks migration temporary cleanup. The returned manifest metadata describes the authenticated source artifact (schema 11); the published restored database is schema 12.

This is backend code/test evidence only until the exact feature-branch Backend CI completes. It does not provide external anti-rollback protection, media/Redis recovery, off-site retention, or a production restore drill.

## LM Studio CI model import resolver repair — 2026-12-03

- Exact-head Backend CI run [#47069494169](https://github.com/pitgpt/project-galaxy-android/actions/runs/47069494169) passed the full backend regression suite and authenticated Ollama + llama.cpp E2E, but the LM Studio setup step failed before live inference. The downloaded GGUF checksum and llmster install succeeded; resolver found zero entries because the listing did not expose the expected path field.
- Existing `backend/scripts/resolve_lmstudio_model_key.py` now checks exact repository-relative identity in `path`, `modelKey`, `model_key`, `key`, or `id`, while still requiring one unique match and never guessing from a short model alias.
- Regression adds current-style wrapped `models` JSON with `modelKey` as the imported path and a negative short-alias-only case. This is a focused resolver/test slice; live LM Studio inference remains unverified until exact-head CI reruns.
- Commits: resolver `e43db30d471c386d473ac82d131478087b0f5203`; tests `5d064238ae70fe47f2ac4ab3df885509927ef5ff`. No Android/Windows tests, merge or main change.


## LM Studio model-key resolver repair — exact-head Backend CI PASS — 2026-12-03

- The resolver regression commit `5d064238ae70fe47f2ac4ab3df885509927ef5ff` is validated by Backend CI run [#47077911091](https://github.com/pitgpt/project-galaxy-android/actions/runs/47077911091), terminal **success**.
- GitHub job `144153889755` completed all 19 functional steps successfully: pinned Python dependencies, Compose validation/backend image build, Compose secret-file contract, persistent volume recreation, complete backend regression suite, ephemeral Redis, authenticated Ollama production-composition E2E, pinned llama.cpp build/authenticated E2E, verified LM Studio llmster install/model load, and authenticated LM Studio production-composition E2E.
- LM Studio logs confirm imported model key resolution to the local key, model loaded successfully, then authenticated Core E2E passed. The test reports **1 passed, 1 skipped** for the provider-parameterized file (llama.cpp case is skipped in that LM Studio-specific invocation; its separate job passes).
- This run validates code/test HEAD `5d064238...`; the branch Knowledge Base blob currently includes later docs-only commits. No claim is made that every subsequent branch commit was itself the CI checkout SHA.
- The resolver now rejects short aliases, missing keys and ambiguous imported path matches; regression coverage includes current llmster JSON where `modelKey` itself carries import identity.
- P0 acceptance remains OPEN: live cloud OpenAI-compatible provider acceptance, store-wide anti-rollback/authenticated inventory, and operational full recovery remain unproven. Local provider E2E is not cloud acceptance.
- PR #147 stays OPEN / Draft; main/base unchanged. Android and Windows remain **DEFERRED / NOT TESTED**.


## LM Studio imported GGUF path normalization regression — 2026-12-03

- Backend CI run [#47084597811](https://github.com/pitgpt/project-galaxy-android/actions/runs/47084597811) completed with failure after backend regression suite and authenticated Ollama/llama.cpp E2E passed. LM Studio installation, checksum, daemon startup and GGUF import succeeded; resolver found zero entries because llmster normalized the imported GGUF filename casing in the listing.
- Existing `resolve_lmstudio_model_key.py` now compares the complete repository-relative import path using Unicode-safe `casefold()` normalization while retaining exact full-path/suffix matching. A short local alias alone still cannot select a model; duplicate matches and missing keys fail closed.
- Regression adds the observed lowercased GGUF filename with unchanged repo path and local model key. Existing ambiguous, short-alias, missing-key and path-traversal tests remain.
- Resolver commit `b73538cf87bfa230c80d8eeaf2ecb225905550af`; test commit `cdc3ed0bcc6c2204d314012662a0ebe04dbafe1d`. New exact-head Backend CI pending. No LM Studio live inference pass is claimed until CI reruns.
- PR #147 remains OPEN / Draft; main/base unchanged. Android and Windows DEFERRED / NOT TESTED.


## LM Studio resolver regression follow-up — 2026-12-03

- Exact-head Backend CI [#47095832732](https://github.com/pitgpt/project-galaxy-android/actions/runs/47095832732) completed FAIL on `cdc3ed0bcc6c2204d314012662a0ebe04dbafe1d`. Backend suite: 433 passed, 4 skipped, 1 failed. The sole regression was `test_accepts_wrapped_listing_and_absolute_model_path`: Windows-style path normalization converted each backslash to a separator but left doubled separators, so full-path suffix matching failed. Live provider steps were skipped after regression failure.
- Implemented in existing resolver: collapse repeated slash separators after backslash conversion, then retain the current full-path casefold matching and fail-closed ambiguity behavior. No short-alias fallback added.
- Fix commit: `b7199c69ba40b63b2ede6c791252f2bd028980e9`. Exact-head Backend CI must run on the resulting branch HEAD; no test PASS is claimed until it completes. PR remains OPEN / Draft; Android and Windows DEFERRED / NOT TESTED.


## 2026-12-03 — finalize isolated v11 restore WAL

- Exact-head Backend CI [#47059400048](https://github.com/pitgpt/project-galaxy-android/actions/runs/47059400048) failed on `1e21ed3`: 430 passed, 4 skipped, 1 failed. The legacy-v11 migration correctly reached schema 12, but the subsequent single-file verifier observed WAL mode after migration initialization.
- Added a second, fresh SQLite connection to checkpoint the isolated migration copy and reassert `journal_mode=DELETE` after the migration connection closes; sidecars are removed before authenticated verification and publication.
- Extended the existing v11 restore regression to assert that the published restored database has no `-wal` or `-shm` sidecars. Signed source backup and manifest remain immutable.
- Fix commits: `e9e19659` (restore finalization), `73d1cc6b` (sidecar regression). New exact-head Backend CI required; no PASS is claimed yet. Android/Windows remain DEFERRED / NOT TESTED.


## LM Studio headless CI model loading — 2026-12-03

- Exact-head Backend CI [#47124407443](https://github.com/pitgpt/project-galaxy-android/actions/runs/47124407443) failed only in the LM Studio setup step after the pinned llmster install, GGUF download, SHA-256 verification and import all succeeded. The resolver saw zero entries matching the imported repository-relative path in `lms ls --json`; Ollama, llama.cpp and the full regression suite had already passed in that run.
- LM Studio's documented CLI supports loading a local model by its file path. The CI now validates the exact copied file under the LM Studio models directory and passes that absolute path to `lms load`, assigning the same stable API identifier for the authenticated E2E. This avoids inferring a loadable key from a listing format that did not expose the expected path identity.
- The standalone resolver remains strict and regression-tested: full-path matching is case-insensitive, short aliases do not match, and duplicate matches fail closed. The change is confined to the headless CI harness, not provider selection or Core runtime behavior.
- New code/workflow HEAD requires exact-head Backend CI. No result from run #47124407443 is transferred to the repair commit.
- Android and Windows remain **DEFERRED / NOT TESTED**.


## LM Studio headless CI selection follow-up — 2026-12-03

- Exact-head Backend CI [#47136538384](https://github.com/pitgpt/project-galaxy-android/actions/runs/47136538384) failed after the complete backend regression suite and authenticated Ollama/llama.cpp E2E passed. LM Studio installation, model download, checksum and import also passed. `lms load` was then given the imported absolute GGUF path; llmster interpreted it as an unknown model key and opened an interactive picker, which timed out the job. The picker showed normalized key `qwen2.5-0.5b-instruct`.
- Updated the CI harness to parse the installed model listing, require exactly one occurrence of that exact normalized key, then load it headlessly and assign the stable Core E2E identifier. No runtime provider resolver or model selection behavior changed.
- Workflow fix commit: `ec38f02de2530368809bb8ca83e69088b9b30df1`. The resulting branch HEAD needs a new exact-head Backend CI run; no PASS is claimed until it finishes.
- PR #147 remains OPEN / Draft; main/base unchanged. Android and Windows remain **DEFERRED / NOT TESTED**.


## Trusted restore age floor — 2026-12-03

The existing SQLite restore API now accepts optional `minimum_backup_created_at_ms`. When supplied by a trusted monotonic checkpoint external to the backup artifact, restore rejects a correctly signed snapshot whose manifest creation time predates that floor, before any destination is published. Invalid checkpoint values fail closed. The option is intentionally optional for backward compatibility; a timestamp kept only inside the same SQLite database/manifest is not an independent anti-rollback authority. Regression test `test_backup_restore_rejects_snapshot_older_than_external_checkpoint` verifies rejection of an older valid snapshot, no destination publication on rejection, and successful restore at the exact trusted floor. This is a restore-policy primitive, not a complete checkpoint service or whole-store rollback guarantee until the production composition root supplies and durably advances an external trusted checkpoint.

Implemented in Draft PR #147; exact-head Backend CI pending. Android and Windows remain DEFERRED / NOT TESTED.


### Restore checkpoint input validation

The optional external restore age floor accepts only a non-negative integer timestamp; booleans, negative values, floats and string coercions are rejected before restore work begins. Omitting the floor (None) remains the backward-compatible path and does not provide rollback protection. Regression coverage validates these type/range boundaries and asserts invalid values never publish a restore destination. The floor is still only as trustworthy as the external checkpoint source supplied by the caller; this API does not create or persist that source.


## Provider registry input validation — 2026-12-04

The encrypted SQLite provider registry now validates the complete provider payload before store initialization, encryption, or database writes. Required fields, identifier grammar, provider type, endpoint/model string bounds, API-key type and maximum length, timeout range (excluding booleans), chat-only capability shape, and enabled flag are checked at the storage boundary. This complements API-layer validation and prevents direct Core callers from persisting records that later fail authenticated decode/list operations. Invalid input raises a generic validation error without persisting provider data or exposing credential contents. Regression tests cover missing required fields, boolean timeout values, and oversized API keys.

No new dependency or provider protocol was introduced. The validation is a defensive storage-boundary improvement within the existing encrypted owner-scoped provider catalog.


## Provider registry strict read validation — 2026-12-04

The encrypted provider registry now rejects boolean `timeout_seconds` values during both pre-persistence validation and authenticated record decoding. Python's bool/int relationship must not allow a malformed encrypted payload to pass the read-side numeric bounds check. Regression coverage injects a correctly authenticated but semantically invalid payload into the test SQLite store and verifies that listing providers fails closed with a sanitized integrity error. This does not alter provider schema, dependencies, owner scoping or endpoint policy.


## Provider capability guard at conversation model selection — 2026-12-04

The durable conversation model-selection transaction now checks that the authenticated owner's selected provider advertises the `chat` capability, in addition to requiring that the provider exists, is enabled, and passes authenticated decode validation. This is defensive at the selection boundary: the current encrypted provider storage contract only permits the `[\"chat\"]` capability, so the guard mainly protects against future capability expansion or test/in-memory adapters that surface a non-chat provider. Regression coverage injects a decoded provider without chat capability and verifies selection fails before a conversation-model row is persisted. No schema, provider protocol, dependency, Android/Windows client or public endpoint changed.


## Memory consolidation review threshold validation — 2026-12-04

The authenticated read-only consolidation proposals endpoint now rejects non-finite `min_similarity` values explicitly before store access, quota consumption or planner execution. Query range constraints remain 0.95–1.0; finite valid thresholds preserve the existing behavior. Regression coverage submits `NaN` and verifies HTTP 422, sanitized response detail, no embedding/planner inputs and no maintenance-budget consumption. This prevents a non-finite threshold from silently producing an empty or misleading review result. No new dependency, schema, mutation endpoint or architecture boundary was added.


## Consolidation threshold validation regression — 2026-12-04

- Exact-head Backend CI [#47246795527](https://github.com/pitgpt/project-galaxy-android/actions/runs/47246795527) failed on HEAD `6fa45dde42ce0c8d232647fe876361e48191f575`: 446 passed, 4 skipped, 1 failed. The failure was a regression assertion expecting the route's sanitized HTTP 422 detail, while FastAPI's `Query(ge/le)` rejected non-finite `NaN` before route execution and emitted its standard validation-detail list.
- The route now parses the threshold as a float, then explicitly checks finiteness and the existing [0.95, 1.0] contract inside the handler before storage lookup, maintenance budget use or planner invocation. Invalid thresholds consistently return the existing sanitized 422 error.
- Regression coverage checks NaN and both numeric bounds, plus confirms no embedding adapter or maintenance budget is touched for invalid input. No public contract range or planner behavior changed; no new dependency.
- Fix and tests are committed in the existing OPEN / Draft PR #147. Exact-head Backend CI is required; no pass is claimed yet.


## Provider API timeout strictness — 2026-12-04

Provider create and update request contracts now reject boolean `timeout_seconds` values before Pydantic numeric coercion. Python booleans are integer-like, but a JSON `true`/`false` is not a meaningful provider duration. The storage boundary already rejects booleans; this closes the earlier API-layer normalization gap so malformed input fails at request validation rather than being silently converted to 1.0/0.0. Regression coverage exercises both create and update contracts. No schema, provider protocol, dependency, or endpoint behavior for valid numeric timeouts changed.


## Provider API validation regression — 2026-12-04

- Exact-head Backend CI on PR #147 previously failed during pytest collection: a newly appended provider timeout regression had literal escaped `\\n` sequences in the Python source, producing `SyntaxError` before any tests ran.
- Corrected the test block to normal Python line breaks on the existing PR #147 feature branch. The intended regression rejects boolean `timeout_seconds` values in both provider create and update request contracts before numeric coercion.
- Fix commit: `d91b5e8d50b834d8730b1454466ac8716e9cc209`. New exact-head backend CI is required; no pass is claimed yet.
- Scope remains validation-only; provider API behavior and architecture are unchanged.



## Memory correction storage invariants — 2026-12-04

The encrypted SQLite MemoryWriter enforces the correction state transition independently of the HTTP layer: a replacement record cannot be submitted already marked `superseded`. This prevents direct internal callers from creating a new record that is born terminal while claiming to supersede an earlier record.

Concurrent corrections of the same owner-scoped source record are serialized by the existing `BEGIN IMMEDIATE` transaction. A regression now races two distinct replacements and verifies exactly one commit, one `MemoryCorrectionConflict`, one surviving replacement, and a superseded original. A separate regression verifies that a rejected terminal replacement leaves the original unchanged and stores no replacement. No schema, endpoint, dependency, or authorization boundary changed.


## Memory retrieval-index integrity during backup and restore — 2026-12-04

The encrypted-record verification pass now recomputes each memory's owner-bound HMAC term keys from the authenticated decrypted content and compares them with the complete persisted `lila_memory_terms` set. A missing, extra, or altered retrieval term causes backup/restore verification to fail closed. This protects retrieval correctness against silent index corruption; it does not provide whole-store anti-rollback protection or an independent trusted checkpoint.

A regression tampers a stored term key while leaving the encrypted memory intact and verifies that backup creation rejects the database. The check adds no schema, dependency, API, or new trust authority. Its work is bounded by the existing full-memory verification already performed for backups/restores.
