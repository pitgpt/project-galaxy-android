# Lila Core long-term memory acceptance

Base: `a6164e1fcfd8e61fff7f865346aabb12ed8c26bf` (PR #154). Roadmap: issue #103. Run acceptance in a disposable Windows Core profile with synthetic data before deploying any changes to the existing profile.

## Current API for owner verification

Use the existing Core bearer token. `GET /v1/lila/memories/search?query=...&state=disputed` inspects disputed matches. The same filter accepts `active`, `superseded`, and `archived`. Without it, search and inference use active records. Follow `related_memory_ids` with `GET /v1/lila/memories/{memory_id}`. Review corrections using `GET /v1/lila/memories/{memory_id}/revisions`. To resolve a disputed pair, set the rejected record to `superseded` and the accepted record to `active` using `PUT /v1/lila/memories/{memory_id}/state` with a `state` field.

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

The `cross-session-memory` case in `backend/tests/test_lila_core_configured_local_provider_e2e.py` uses real local models with an isolated Core store and loopback authentication. It captures a memory through a streamed GPT-OSS turn, backs up the store with the memory job pending, restores it, and asks Qwen to recall the value in a new conversation. It checks the answer, source sequence, owner isolation, model IDs, and persisted conversation history.

Run from the backend directory with `LILA_LIVE_LOCAL_BASE_URL=http://127.0.0.1:1234/v1`, `LILA_LIVE_LOCAL_MODEL_ID=gpt-oss-20b`, `LILA_LIVE_LOCAL_SECOND_MODEL_ID=qwen3.5-9b`, and `LILA_LOCAL_REASONING_OFF_MODEL_ID=qwen3.5-9b`. The Windows run passed in 31.77 seconds with these settings. The preceding run with Qwen reasoning enabled reached the second model and ended with provider HTTP 503. The test only uses loopback endpoints. It does not change Windows network state or exercise the Desktop UI.
