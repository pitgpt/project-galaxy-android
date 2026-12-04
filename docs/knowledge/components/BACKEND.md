## SQLite backup publication and recovery failure semantics — 2026-12-02

- PR #147 code commit `53344d37a9110bea9fe9eacd8a16c5f5d2741680` removes pathname-based rollback deletion from the Core SQLite backup/restore adapter.
- Atomic hard-link publication still rejects an existing destination. Once a destination may have been published, the adapter does not attempt an `lstat()` → `unlink()` rollback because a competing same-directory replacement could be deleted.
- A failed manifest publication can leave a database-only orphan. Restore requires a valid signed manifest and therefore rejects the orphan. Operators must inspect before explicit cleanup.
- A directory-fsync or post-link verification failure raises `LilaStorePublicationUncertainError`; the destination may already be visible, so retry must follow inspection rather than blind overwrite.
- Parent exact-head Backend CI [#46929745744](https://github.com/pitgpt/project-galaxy-android/actions/runs/46929745744) passed on `da29d5a757d21470d0072518816f44e54306b97e`; the new code commit is not yet exact-head CI-verified.
- This adapter still covers only Core SQLite. It does not back up image/media files, Redis operational state or off-site replicas.

# Component: Galaxy Backend

## Current Lila Core service-level verification — 2026-12-02

- Production-composition authenticated chat and durable owner-scoped history were exercised against real Ollama, pinned llama.cpp and LM Studio llmster services. The live scenarios register/probe providers, discover/select a model, perform two real turns, recreate the application, verify persisted history/model selection and assert cross-owner isolation.
- Exact code HEAD 063ebb08fbfabfdc9c8c59b7f83727cd8f3533a2: Backend CI pull-request run [#46916423884](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916423884) PASS and push run [#46916416117](https://github.com/pitgpt/project-galaxy-android/actions/runs/46916416117) PASS. Regression suite: 420 passed, 4 skipped, 1 warning. Each live provider E2E passed.
- SQLite schema v11 authenticates assistant-turn provenance with a message-bound HMAC. History reads and backup/restore verify the provider/model/fallback/identity metadata against the owning assistant message. The v10→v11 migration backfills legacy rows once; pre-migration authenticity cannot be reconstructed.
- The existing operator backup/restore remains limited to the Core SQLite store. It does not include image/media files or Redis state and does not provide off-site replication, rotation or a production restore drill.
- A live cloud OpenAI-compatible provider has not yet been accepted. The local OpenAI-compatible llama.cpp and LM Studio endpoints are verified in Linux CI; this does not verify the user's Windows desktop.
- **Android and Windows client verification: DEFERRED / NOT TESTED** by explicit user decision.


## LM Studio headless provider E2E — local model-key resolution — 2026-12-02

- Backend CI uses the same production FastAPI composition root with real local inference services: Ollama, pinned llama.cpp and the official LM Studio llmster runtime.
- The prior exact-head run [#46873078540](https://github.com/pitgpt/project-galaxy-android/actions/runs/46873078540) passed backend regression, Ollama E2E and llama.cpp E2E, then failed during LM Studio model loading. The imported GGUF was present, but the workflow supplied the Hub slug where `lms load` expects a local model key.
- The workflow now reads `lms ls --json`, resolves the unique local key by the pinned repository-relative GGUF path and loads it with a fixed API identifier. The server remains bound to `127.0.0.1:1234`.
- The existing parameterized Core E2E verifies `GET /v1/models`, two `POST /v1/chat/completions` requests through authenticated Core turns, model selection, encrypted SQLite persistence across application recreation and cross-owner isolation. Request diagnostics capture route metadata only; prompts, headers and secrets are not logged.
- The resolver and its six unit regressions are included in the backend regression suite. The corrected exact-head Backend CI is pending; live LM Studio acceptance is not yet claimed. Android/Windows remain **DEFERRED / NOT TESTED**.

## Назначение

## Назначение

Backend — отдельный FastAPI сервис в backend/galaxy_backend. В main его подтверждённая задача — аутентифицированная выдача ephemeral Realtime credentials, quotas и session leases. В открытой разработке он расширяется до размещения Lila Core API.

## Подтверждённая структура main

- main.py — FastAPI application, health/readiness endpoints и Realtime session routes.
- config.py — environment-based Settings.
- security.py — JWT validation, safety identifier, in-memory/Redis rate limiter.
- session_registry.py — in-memory/Redis session lease registries.
- Dockerfile — Python 3.11 slim image, non-root runtime user, health check.
- docker-compose.yml — backend + Redis service; Redis data volume.
- tests/test_sessions.py — backend session/security regression tests.

## Authentication and trust boundary

- Client authenticates with Galaxy bearer access token.
- JwtAuthenticator resolves signing key from configured JWKS URL and validates issuer, audience, required exp/iat/sub claims.
- Application code supports RS256 and ES256.
- Principal comes from validated JWT subject; client-supplied user ID must not be trusted.
- Provider long-lived API key belongs only to server configuration/environment.
- Backend must not log authorization headers, client secrets, provider keys or raw request/response bodies.

The exact production identity-provider product/configuration is not confirmed by the current main documentation.

## Realtime API in main

- GET /health — process health.
- GET /ready — readiness, including Redis ping when configured.
- POST /v1/realtime/sessions — create provider ephemeral client secret and reserve session slot.
- POST /v1/realtime/sessions/{session_id}/heartbeat — renew owner session lease.
- DELETE /v1/realtime/sessions/{session_id} — close lease.

Defaults in current config/docs:
- client secret TTL: 600 seconds;
- per-user request quota: 5 per minute;
- daily issuance quota: 100;
- active sessions: 2;
- lease: 90 seconds;
- Android heartbeat: 30 seconds.

Production requires Redis-backed limits/registry. Development/test may use in-memory implementations. In-memory implementations are not suitable for horizontally scaled production.

## Deployment status

Dockerfile and docker-compose.yml exist. The README states that the backend is not production-deployed; no production deployment or configured identity provider is claimed. Containerization alone does not mean service is publicly available or production-ready.

## Lila Core expansion in Draft PRs

Core implementation is being developed under backend/galaxy_backend/lila_core:
- normalized provider-neutral turn contracts;
- context assembly;
- conversation history and owner-scoped memory;
- ModelAdapter interfaces;
- OpenAI-compatible and native Ollama adapters;
- provider registry, endpoint validation and model routing;
- CoreTurnService and idempotent turn persistence;
- image-generation contracts/store/service.

PR #116 is the initial foundation; #118–#129 add context, memory, turn service and provider functionality. PR #145 adds the Core-owned versioned identity snapshot, authenticated `GET /v1/lila/identity` and common provider-neutral prompt envelope.

At PR #145 HEAD `941ca2d42ada829a3fe54d2836dbbb61d5c2f87c`, Backend CI #168 passed (325 passed, 2 skipped, 1 deprecation warning) and Android CI #1050 passed 7/7 jobs. The Core-owned versioned identity snapshot is returned by authenticated GET /v1/lila/identity; load_lila_identity_or_503 is reused by context assembly and provider connection chat. The Core resolves and validates identity before reading owner-scoped history/memory or provider configuration/performing egress. Identity failure returns a safe 503 with no generic/provider persona fallback.

Server-owned `identity_provenance` classifies new canonical turns and historical legacy idempotent replays without rewriting encrypted cached payloads or inventing a revision. Core SQLite schema 7→8 persists the per-turn identity revision; Android encrypted Room schema 6→7 persists the revision on each assistant message and preserves legacy rows as NULL. The live API 33 E2E confirmed the same revision across Ollama, llama.cpp, explicit fallback, remote history, Room persistence and independent encrypted database reopen.

The PR remains Draft and is not in main. No production deployment is claimed. A dedicated identity-profile UI consumer, physical-device verification and user-Windows LM Studio verification remain open.

Do not state these Core capabilities are present in main until integrated.


## Security and operations

- Fail closed on JWT validation and production Redis failures.
- Validate provider endpoints and constrain local network egress.
- Use TLS at the public edge.
- Apply per-owner quotas and isolation.
- Keep secrets out of client builds, logs, database plaintext and model prompts.
- Monitor request IDs, latency, quotas, lease expiry and provider failure categories without collecting sensitive payloads.
- Keep an explicit retry policy: retry is safe only when failure occurred before provider send or the operation has an idempotency guarantee.

## Primary sources

- backend/README.md
- backend/galaxy_backend/main.py
- backend/galaxy_backend/config.py
- backend/galaxy_backend/security.py
- backend/galaxy_backend/session_registry.py
- docs/architecture/realtime-session-security.md
- docs/architecture/realtime-session-lifecycle.md


## Lila Core encrypted SQLite backup/restore

The existing SqliteLilaStore now provides an operator-only backup/restore primitive without introducing a second store or HTTP administration route.

- create_backup() uses SQLite's online backup API, so committed WAL pages are included in a consistent snapshot. The target is converted to DELETE journal mode to remain a single-file database.
- The snapshot is accompanied by a bounded JSON manifest containing schema version, creation timestamp, byte size and SHA-256 digest. An HMAC derived from the existing storage key authenticates the manifest; neither the key nor plaintext Core content is written to it.
- Both files are published in a private service-account directory with 0600 permissions. Symlinks, hard links, group/world-readable paths and pre-existing targets fail closed.
- restore_backup() checks manifest authentication, file digest, SQLite integrity_check, foreign-key consistency, current schema and the existing lila_meta.key_check. It restores only to a new path; it never replaces the configured live database.
- This covers the Core SQLite store only. The separate image/media store and Redis state are not included. Backup scheduling, off-site retention and a production restore drill remain operational follow-ups.



## Core SQLite backup/restore no-clobber publication — 2026-12-02

The existing backup/restore primitive now closes the preflight-to-publication race. Database, manifest and restored database are linked into their final same-directory names with `os.link(..., follow_symlinks=False)`. This operation is atomic and refuses any existing destination, including one created after `lexists()` preflight. No clobbering rename fallback is used.

Rollback is bound to the published device/inode and will not unlink a path that no longer names this operation's file. Temporary names are removed before the directory is fsynced. The destination filesystem must support hard links; unsupported filesystems fail closed.

Three backend regressions inject a competing writer at each publication point. Exact-head CI for the new commit remains pending; prior successful provider E2E results apply only to the previous SHA.


## SQLite transcript integrity (schema v12)

The Core store now persists per-message HMAC chain values and a per-conversation authenticated head. The backend validates transcript completeness before serving history, before extending a conversation, and during backup/restore integrity sweeps. The v11→v12 migration backfills chains while preserving existing sequence numbers. Regression coverage includes middle-row deletion, tail truncation, missing seals, and v11 migration.

The integrity chain supplements (does not replace) AES-GCM authentication of each message and HMAC protection of turn provenance. It does not provide whole-database anti-rollback or a store-wide inventory for memory deletions.
