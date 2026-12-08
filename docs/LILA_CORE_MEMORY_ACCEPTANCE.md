# Lila Core long-term memory acceptance

Base: `a6164e1fcfd8e61fff7f865346aabb12ed8c26bf` (PR #154). Roadmap: issue #103. Run acceptance in a disposable Windows Core profile with synthetic data before deploying any changes to the existing profile.

## Current API for owner verification

Use the existing Core bearer token. `GET /v1/lila/memories/search?query=...&state=disputed` inspects disputed matches. The same filter accepts `active`, `superseded`, and `archived`. Without it, search and inference use active records. Follow `related_memory_ids` with `GET /v1/lila/memories/{memory_id}`. Review corrections using `GET /v1/lila/memories/{memory_id}/revisions`. To resolve a disputed pair, set the rejected record to `superseded` and the accepted record to `active` using `PUT /v1/lila/memories/{memory_id}/state` with a `state` field.

The upsert endpoint accepts optional `metadata`, including `valid_from_ms` and `valid_until_ms` in UTC epoch milliseconds. The start is inclusive and the end exclusive. Search defaults to the current time. Use `valid_at_ms` to apply the window to another time, or fetch a record by ID to inspect it regardless of validity. The time filter applies to the current record versions. Use the revision endpoint to inspect older record versions.

The owner inspection route includes server-owned `created_at_ms` and `updated_at_ms` timestamps in UTC epoch milliseconds. Search also accepts optional `kind` and `layer` filters that apply together to direct matches. These filters keep unclassified and related records outside the result when their metadata does not satisfy the request.

Use `GET /v1/lila/memories/{memory_id}/evidence` to resolve the current record's references into original committed messages, including their conversation IDs, sequence numbers and timestamps. The endpoint uses the same authenticated owner scope for both the memory and each source. It can resolve messages beyond the recent conversation window.

An upsert can set `related_memory_ids` to existing record IDs from the same owner. An empty list clears the links. When a lexical query leaves room in the result limit, active search can add up to two active, currently valid targets from those links. It follows one hop and keeps direct matches first.

`GET /v1/lila/continuity` returns the authenticated owner's character profile and an active continuity snapshot with `schema_version: 1`. Its working, autobiographical, semantic, and procedural sections each contain up to eight recent records with source references. User messages labeled `Goal:`, `Commitment:`, `Milestone:`, `Decision:`, or `Capability:`, or the supported Russian labels, can feed those sections. Archived and expired records stay available through the memory inspection API. The snapshot gives clients a versioned read interface without changing the owner profile or executing actions.

## Implementation order

1. Extend `lila_core/memory.py` and `lila_core/sqlite_store.py` in place. Add encrypted metadata and revisions, owner-scoped evidence references and links, and explicit correction and exclusion states. Verify migration from a populated PR #154 database and a backup/restore round trip using the existing backup tools.
2. Connect durable integration checkpoints to committed turns in `lila_core/service.py`. Replay unfinished work idempotently. Keep model-assisted extraction optional and validate its output, source and confidence. Preserve conversation history when integration fails.
3. Expand retrieval in `lila_core/context.py` and the existing search path. Filter scope and validity before ranking, use bounded linked evidence, and keep retrieved content untrusted. Assess targeted reuse from the existing review-only consolidation and semantic-memory branch. Its shared base with PR #154 predates Windows recovery and profile integration. Use the lexical implementation when a local embedding provider is absent.
4. Route authenticated inspection, correction, archive and deletion through the existing Core API. Make exclusions durable across replay, indexes and consolidation. Add bounded consolidation with provenance, versioned updates and recoverable checkpoints. Enforce an explicit backup retention and deletion policy. Reuse the Desktop client to exercise controls and recall.
5. Run the synthetic evaluation against history-only and memory-enabled Core with the same prompts, data, model settings and context budget. Run the Windows Desktop acceptance with GPT-OSS 20B and Qwen 9B, Internet disabled and loopback available. Reopen Core between cases and verify the actual provider and model on each inference.

## Initial release gates

- Require all 12 mission scenarios to pass. Test source links, ownership, restart, correction, deletion and no-resurrection with exact assertions. Require zero unauthorized disclosures or recalls in negative cases.
- On the fixed cross-session evaluation corpus, require evidence Recall@5 of at least 90%, at least 20 percentage points above its history-only baseline, and 100% matching provenance for returned source references. Record answer recall and unsupported claims separately, with zero unsupported memory claims in the fixed acceptance scenarios.
- Measure retrieval independently from generation with warm local storage and publish corpus size and p50/p95. For the lexical path on the target machine, require p95 under 250 ms on a documented corpus of at least 1,000 records. Assert every generated context fits its configured memory token budget. Record end-to-end generation latency separately for both models.
- Preserve the active Windows service and production data during testing. Verify migration and recovery on disposable copies with the necessary keys under the existing private permissions. Release only after regression tests and practical Desktop checks pass and a rollback backup is verified.

## Windows two-model acceptance

The table maps the 12 mission scenarios to their current evidence. Store and prompt tests verify those boundaries directly. The live-model and Desktop cases cover the inference and client boundaries.

| Scenario | Evidence and scope |
|---|---|
| 1. Recall across conversations | Two-model restoration test and the installed Desktop's two-chat Send run on the working Core. |
| 2. Recover older evidence | `test_real_local_semantic_model_recalls_older_paraphrased_memory` retrieves evidence outside the recent-memory window without a lexical match. |
| 3. Correct an old fact | `test_memory_corrections_preserve_owner_scoped_revisions` checks provenance and revision history at the store boundary. |
| 4. Separate confirmed facts from hypotheses | `test_user_confirmation_supersedes_an_identical_hypothesis_without_erasing_source` checks promotion and source preservation. `test_model_input_distinguishes_hypotheses_from_user_confirmed_facts` checks the resulting prompt representation. |
| 5. Reuse a procedural lesson | The live Qwen checklist case compares a new task with and without the original lesson. |
| 6. Restart and preserve memory | The cross-session restoration case reopens the store in a fresh Core instance with a queued memory job. |
| 7. Switch models and retain profile | The cross-session restoration case checks GPT-OSS and Qwen request model IDs, the preserved profile and the tone applied to both requests. |
| 8. Work with Internet disabled | The Core test process passes with non-loopback connections and DNS blocked. The Windows Desktop run with Internet disconnected is pending. |
| 9. Isolate owners | Owner-scoped store and API checks plus the live test's request inspection for a second owner's decoy. |
| 10. Back up, restore and migrate | The packaged Windows schema 7 to 15 rehearsal verifies migration and rollback. The working service created and verified its pre-upgrade backup. |
| 11. Forget deleted sources | The two-model test inspects same-chat and cross-chat provider requests and verifies that the owner can still read original history. One live batch failed before an isolated rerun passed. |
| 12. Improve on conversation history | The fixed-corpus retrieval benchmark and paired real-model comparison cover evidence recall, provenance, answer recall, tokens and latency. |

The `cross-session-memory` case in `backend/tests/test_lila_core_configured_local_provider_e2e.py` uses real local models with an isolated Core store and loopback authentication. It captures a memory through a streamed GPT-OSS turn, backs up the store with the memory job pending, restores it, and asks Qwen to recall the value in a new conversation. It checks the answer, source sequence, owner isolation, model IDs, and persisted conversation history.

Run from the backend directory with `LILA_LIVE_LOCAL_BASE_URL=http://127.0.0.1:1234/v1`, `LILA_LIVE_LOCAL_MODEL_ID=gpt-oss-20b`, `LILA_LIVE_LOCAL_SECOND_MODEL_ID=qwen3.5-9b`, and `LILA_LOCAL_REASONING_OFF_MODEL_ID=qwen3.5-9b`. The Windows run passed in 31.77 seconds with these settings. The preceding run with Qwen reasoning enabled reached the second model and ended with provider HTTP 503. The test only uses loopback endpoints. It does not change Windows network state or exercise the Desktop UI.

The separate Desktop UI run used Core `23906e74b8d50abc145a986cb6a64b198534ce63` and Desktop `3c84d989e7fe79562ad3fe9d24c5f0a280fbab4e`. A temporary Core on port 18768 with a disposable owner and database accepted a GPT-OSS seed turn in another conversation. The actual Desktop window started with empty history. Its Send action streamed a Qwen 3.5 9B reply of “Cobalt glass” and displayed confirmation that the reply was saved. The memory API returned the seed conversation and message sequence 1. The test window and Core were then stopped. The working Core on port 18766 returned HTTP 200 on its health endpoint. This run exercised Desktop text chat with both model calls confined to loopback. Windows Internet access was available, and voice was not exercised.

## Synthetic retrieval evaluation

From the backend directory, run `python -m pytest -q -s tests/test_lila_memory_evaluation.py`. The corpus has 12 target records and 988 lexical distractors for one owner, plus 12 decoy records under another owner. Six original exchanges are outside the 20-message history window, and six recall queries use a separate conversation. The test compares contexts with memory enabled and disabled using the same store and requests.

The Windows run found the expected evidence for 12 of 12 queries within five retrieved records, compared with 0 of 12 using recent history alone. All 12 matching records had the expected source chat and sequence. Across 36 warm retrievals, p50 was 8.56 ms and p95 was 9.46 ms. The longest serialized memory message was 371 UTF-8 bytes. These measurements cover the lexical retrieval stage with synthetic data. Generated answer quality, false claims, and model token counts require separate measurements.

After adding exact-phrase, importance, and confidence tie-breakers to lexical retrieval, a repeat run retained 12 of 12 expected results and provenance checks. Warm p50 was 8.68 ms and p95 was 9.32 ms across 36 requests. The longest serialized memory message was 366 UTF-8 bytes.

The real-model `test_local_model_applies_a_procedural_memory_in_a_new_chat` case compared the same task on Qwen 3.5 9B with and without memory. The history-only conversation returned `UNKNOWN`. With memory enabled, Qwen named the correct “Amber Finch” checklist from another conversation. The test verified that the provider request contained the lesson only in the memory-enabled case and that the stored procedural record still points to the original message. The Windows run passed in 9.97 seconds with Qwen reasoning disabled. This case measures one procedural answer, without estimating general answer accuracy or token counts.

The two-model `cross-session-memory` run passed in 28.50 seconds with a process-level network guard rejecting non-loopback TCP connects and socket address resolution in the Core test process. Guard probes verified both rejection paths before running the scenario. Authentication, backup and restoration, model calls, recall and evidence checks completed without any attempted non-loopback operation through those interfaces. The guard applies to the test process. It leaves Windows networking and the separately running model server unchanged.

The `test_real_model_recall_token_and_latency_comparison` case uses the same Core context assembly and OpenAI-compatible adapter with ordinary JSON completions to read token usage reported by LM Studio. Run it with the same four environment settings as the two-model acceptance case. Both models answered `UNKNOWN` in the history condition and recalled “cobalt glass” in the memory condition. The Windows run reported:

| Model | Input tokens, history → memory | Output tokens, history → memory | Generation seconds, history → memory |
|---|---:|---:|---:|
| GPT-OSS 20B | 159 → 194 | 191 → 145 | 14.23 → 4.11 |
| Qwen 3.5 9B | 104 → 143 | 2 → 20 | 7.35 → 2.32 |

These are two comparisons on one synthetic prompt. The history request ran first for each model, so timing includes warm-up effects and does not establish a speed change caused by memory. The initial run had correct recalled values in full sentences and exposed an overly strict exact-string assertion. The test now evaluates recall of the expected answer regardless of wrapper prose.

## Packaged Windows migration rehearsal

Export both application packages with `backend/Export-LilaCoreWindowsApp.ps1`. Extract each and point `LILA_TEST_BASELINE_PACKAGE_ROOT` and `LILA_TEST_CANDIDATE_PACKAGE_ROOT` to their respective `backend` directories. Run `python -m pytest -q -s tests/test_lila_packaged_upgrade.py` from the backend directory.

The Windows rehearsal used the original package from PR #154 (`a6164e1fcfd8e61fff7f865346aabb12ed8c26bf`) to create a schema-7 database containing history, a memory, an owner character profile and a provider registration. The packaged candidate (`6f98af1f25c23705ddca0e18367035eb73d3ab3c`) opened a verified recovery copy and migrated it to schema 13. The checks verified local authentication, source history, the original configuration and memory, a new revision, and a schema-13 backup. The old package then restored the original backup with fresh local authentication. Keep the pre-upgrade backup for rollback because the old application cannot open the migrated schema and post-upgrade writes are absent from the pre-upgrade snapshot.

The candidate ZIP has SHA-256 `94f77e799f0a6f66c4dc46f1489da4fbed392f2a07f0f5fb01884a2029c5ed43`. This rehearsal used the workstation test interpreter with SQLite 3.50.4. The installed service runtime and production data were outside the rehearsal. Access to the protected service directory was denied under the available account. The installed service remained running and returned HTTP 200 on health and readiness.

The repeat package rehearsal for Core `60b957ddf94ca83044a564e0d121c482c0294c87` passed migration from schema 7 to 15 and the original-package rollback with fresh authentication. The newer package ZIP has SHA-256 `7743ff0aec36a2d061c3ed276b2a12f15c761ece08d3b60c5b2df48fa7acde50`.

Release candidate `986367c2e4abe45ebc251ec5ceec63eb96aeec78` repeated the schema 7 to 15 upgrade and rollback on synthetic data. Its four packaged upgrade checks include the PR #154 character profile schema validation. The release ZIP was checked against its SHA-256 sidecar (`af9997121394a5657d75182b3d8bafaa4492f4244626f3ed2e00c1b4743040fa`). The production upgrade reported creating and verifying the schema-7 backup before switching application packages. After the upgrade, `LilaCore` reported running and `/ready` returned `{"status":"ready"}`.

On the updated production Core, the Windows client's local credentials could still read the existing conversation. Run `2140d4ee` used Qwen 3.5 9B to capture a synthetic fact in one conversation and recall it in a second conversation. The fact was searchable and both conversation histories were saved. The installed Windows release `b15e98e83cc4` was also exercised with a temporary local dialog registry against the same authenticated Core. The New Chat button opened a separate empty conversation, and the Dialogs menu reloaded the original history. This UI check sent no messages to Core.

A second acceptance run on the installed Windows release invoked New Chat and Send in the actual Tkinter application twice, using the existing local authorization and a temporary dialog registry. Qwen 3.5 9B remembered a synthetic material from the first conversation and returned it in the second. Both histories were saved in the working Core. This run used the local provider with the Windows network configuration unchanged.

The focused provider-registry suite (memory and continuity cases) passed 12 tests on Windows. The cases cover authenticated evidence and revisions, ownership, filters and validity, archive behavior, and the restriction on sending memory to non-loopback providers.

The follow-up Core change adds an explicit system-message signal when the provider request contains no retrieved memory. It applies to OpenAI-compatible and native Ollama requests, and it asks the model to abstain when the user requests an answer based only on saved memory. It does not remove the strict live check for unsupported replies. The backend regression passed 330 tests with 14 skipped, and two Docker Compose configuration checks passed separately with a synthetic key and a temporary empty environment file. This follow-up has not been installed on the working Core.

The final live batch for the follow-up passed all three cases in 82.34 seconds: restoration with GPT-OSS and Qwen, older semantic recall through Nomic, and strict forgetting on both chat models. The positive assertions accept Unicode spaces and hyphens between the expected words. The negative assertions still require `UNKNOWN` and independently inspect the provider request for excluded content.

The subsequent loopback-only Core regression on the release revision passed the two-model restoration case in both batches. In the repeated semantic case, GPT-OSS returned the right material with a narrow nonbreaking space. The assertion now normalizes Unicode whitespace. The strict live two-model forgetting test passed in isolation and failed in the repeated batch. GPT-OSS guessed “steel” in a fresh conversation, despite passing the captured-request assertions that excluded the forgotten value and both decoys. This reproduces an unsupported answer and does not demonstrate a return of the deleted record. The installed Desktop's offline acceptance harness checks the Windows network profile before sending and after receiving its synthetic GPT-OSS and Qwen turns. Its online negative control rejected the run before sending any messages. A successful Desktop run with Windows offline remains pending.

The real `test_real_local_semantic_model_recalls_older_paraphrased_memory` case uses `LILA_LIVE_LOCAL_EMBEDDING_MODEL_ID=text-embedding-nomic-embed-text-v1.5` and Qwen 3.5 9B on the same local LM Studio endpoint. It stores a source that is outside the 24 recent memory records, checks that the paraphrased query has no lexical matches, indexes it, and verifies that the streamed answer in a separate chat correctly recalls “cobalt glass.” Core external TCP connections and DNS were blocked in the test process. The Windows run passed in 8.86 seconds.

On the schema-15 application code, the two-model test additionally checked that the saved character profile survives restore and that its concise tone is applied to both GPT-OSS and Qwen. The private display name stays within Core. The Windows run passed in 25.17 seconds.

The Windows voice acceptance used Desktop `22d4f58f417b44f5713ebddcfd186dbff8550ac3` and Core application code at `60b957ddf94ca83044a564e0d121c482c0294c87`. Vosk recognized the synthetic Russian WAV question “Из чего сделан фонарь маяка?”. In a fresh chat, Qwen 3.5 9B retrieved “кобальтовое стекло” from a separate conversation. The Desktop saved the streamed reply and local Windows SAPI generated a 39.41-second WAV. The run took 13.026 seconds. Input and output used files in the private test fixture directory, independent of the physical microphone and speakers.
