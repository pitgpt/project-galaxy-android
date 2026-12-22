# Galaxy Backend

A separate FastAPI service for authenticated, short-lived Realtime client secrets.

## Run locally

Python 3.11+ is recommended.

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export OPENAI_API_KEY="..."
export AUTH_JWKS_URL="https://YOUR_AUTH_ISSUER/.well-known/jwks.json"
export AUTH_ISSUER="https://YOUR_AUTH_ISSUER/"
export AUTH_AUDIENCE="galaxy-android"
export SAFETY_IDENTIFIER_HMAC_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
uvicorn galaxy_backend.main:app --host 127.0.0.1 --port 8000
```

The auth issuer, audience and JWKS URL must belong to the authentication provider selected for Galaxy. The service deliberately fails closed when those values or secrets are missing. Do not use a fake token verifier in production.

## Offline Core authentication

For a local Windows instance, set `LILA_LOCAL_AUTH_DATABASE_PATH` to an absolute path in a private directory and bind Core to `127.0.0.1`. The setting selects local bearer authentication. Leave it unset to use a JWT issuer such as Supabase. Use a separate SQLite file from the encrypted conversation database.

```powershell
python -m galaxy_backend.local_auth --database "C:\LilaData\auth.sqlite3" issue --owner local-owner --token-file "C:\LilaData\local-owner.token"
```

The CLI prints a token ID. Read the token from the private file and use it in the `Authorization: Bearer` header. Tokens default to 24 hours. To rotate a token, issue a new one with the same owner ID and revoke the old token with `python -m galaxy_backend.local_auth --database <absolute-path> revoke <token-id>`. Keep the auth database, the conversation database and its encryption key in protected storage.

After restoring history from a backup, create a fresh authentication database before starting Core on the restored copy. Restoring an old authentication database can bring revoked tokens back into use. Use the same owner IDs to retain access to their recovered conversations:

```powershell
python -m galaxy_backend.local_auth --database "C:\LilaRecovery\auth.sqlite3" issue --new-database --owner local-owner --token-file "C:\LilaRecovery\local-owner.token"
```

The command refuses an existing database or SQLite sidecars. Keep the recovered files in a private directory. Point `LILA_LOCAL_AUTH_DATABASE_PATH` at the new auth database and `LILA_DATABASE_PATH` at the restored history. Issue tokens for any additional owners against that new database, omitting `--new-database` after the first issuance.

## Native Ollama acceptance

Start a local Ollama server on `127.0.0.1:11434` and set `LILA_LIVE_OLLAMA_MODEL_ID` to an installed chat model. Run from `backend`:

```bash
python -m pytest -q tests/test_lila_core_configured_local_provider_e2e.py -k real_native_ollama
```

The test discovers the model through the owner registry, streams a synthetic turn, and reads the saved response after Core restarts. Pull request CI runs the same test with an isolated Ollama server in local-only mode and the small SmolLM2 test model.

## Live cloud provider acceptance

Set `LILA_LIVE_CLOUD_BASE_URL` to an approved public HTTPS OpenAI-compatible base URL, set `LILA_LIVE_CLOUD_MODEL_ID`, and supply the test credential as `LILA_LIVE_CLOUD_API_KEY` in the test process environment. Run from `backend`:

```bash
python -m pytest -q tests/test_lila_core_configured_local_provider_e2e.py -k real_cloud_runtime
```

The test uses disposable storage and a temporary identity issuer. It sends one synthetic generation request, which may be billable, and checks encrypted history and the saved response after Core restarts. The cloud test runs only when those three dedicated settings are supplied.

### Local models with long reasoning responses

For an operator-configured local OpenAI-compatible provider that accepts `reasoning_effort: "none"`, set `LILA_LOCAL_REASONING_OFF_MODEL_ID` to the exact model ID to opt out of reasoning for that model. For example, `LILA_LOCAL_REASONING_OFF_MODEL_ID=qwen3.5-9b` allows other models on the same LM Studio server to retain their defaults when switching. The option applies to chat requests sent through the operator provider, including a model explicitly selected in the turn request. The provider deadline still applies.

## Update the Python application of a native Windows service

Export the application from the repository root. Supply the reviewed commit and an existing output directory.

```powershell
.\backend\Export-LilaCoreWindowsApp.ps1 -Revision HEAD -OutputDirectory C:\LilaRelease
```

The command names the ZIP after the resolved commit and reports its SHA-256. It includes the committed `backend/galaxy_backend` package. The runtime, dependencies, service configuration, and machine data stay outside the package. Verify the SHA-256 against the expected release checksum before extracting it.

For the native `LilaCore` service, the application directory is `C:\ProgramData\LilaCore\app`. Perform the following steps in an elevated maintenance window:

1. Review dependency and database changes. If either database needs a migration or the runtime dependencies change, rehearse the release against an isolated verified recovery copy with the candidate runtime first. Record the current deployed commit and create a verified history backup under the service identity using the steps below.
2. Extract into a new staging directory under the protected service root. Place the extracted `backend\galaxy_backend` folder inside an `app-next` directory. Check the inherited ACL on the stage. Administrators and SYSTEM need full control, and the service identity needs read and execute access.
3. Stop `LilaCore` and wait for the service to report `Stopped`. Rename `app` to an unused rollback directory name, then rename `app-next` to `app`. Keep the service configuration, data, key, and backups in place. If the second rename fails, rename the original directory back before starting the service.
4. Start `LilaCore`, check `http://127.0.0.1:18766/ready`, then use the existing local credential to read a known conversation or saved turn. A readiness check alone does not verify authentication or history.
5. If verification fails and the release made no incompatible database changes, stop the service and restore the previous application directory before restarting. For an incompatible database change, follow the verified recovery procedure below with a compatible runtime and a fresh local authentication database.

## Create, verify, and stage a backup

Run these commands from `backend`. Supply the same `LILA_STORAGE_ENCRYPTION_KEY_FILE` or `LILA_STORAGE_ENCRYPTION_KEY` configuration as Core.

For persistent storage outside the supplied backend image, check the SQLite library loaded by the actual Core interpreter with `python -c "import sqlite3; print(sqlite3.sqlite_version)"`. Use a build with the [SQLite WAL-reset fix](https://sqlite.org/wal.html#walresetbug). The backend image and Windows storage CI use SQLite 3.54.1.

Run backup creation under the account that reads the existing database. Use its absolute `LILA_DATABASE_PATH` as the first argument and a new filename in private storage as the second.

```powershell
python -m galaxy_backend.lila_core.create_backup "C:\LilaData\lila.sqlite3" "C:\LilaBackups\lila.sqlite3"
```

Core may keep running while SQLite takes the snapshot, including committed writes in the write-ahead log. The command opens the existing database read-only, preserves its schema version, and publishes the snapshot after validating its structure and encrypted records.

Verify the finished snapshot under the account that will read the restored database.

```powershell
python -m galaxy_backend.lila_core.verify_backup "C:\LilaBackups\lila.sqlite3"
```

Use the absolute path of a finished, standalone backup in a private directory. Keep the file unchanged while it is being checked. The verifier checks the current account's storage permissions, SQLite structure and references, and the encrypted records with the supplied key. It reports the schema version without updating even an older supported snapshot. SQLite sidecars cause verification to fail. The command needs neither the running API nor a model or identity provider.

For a restore rehearsal, use an existing private directory and choose a new database filename. Keep the directory reserved for the rehearsal until the command finishes.

```powershell
python -m galaxy_backend.lila_core.verify_backup "C:\LilaBackups\lila.sqlite3" --restore-to "C:\LilaRecovery\lila.sqlite3"
```

The command verifies the staged copy before publishing it. It rejects a destination with an existing file or SQLite sidecars. Keep the backup for future recovery. Start a separate Core instance against the recovery copy, letting Core migrate older schemas on first launch, and check the expected owner's history, memory and replies.

When recovering to an older point in time and a newer database is available, pass
`--exclusions-from "C:\LilaData\lila.sqlite3"` to carry forward memory deletions.
Use the newest trusted database for the same installation and storage key, and
quiesce memory changes while staging the recovery. The command reads the newer
database without updating its records, applies exclusions to the staged copy,
and verifies the result before publishing. Excluded records and their revisions
are removed from the copy, and queued extraction cannot recreate the same
excluded record. With a schema-11 or newer exclusion ledger, recovery also
carries forward the exclusions for the associated conversation turns.

### REF-01 lesson recovery on the enrolled Windows installation

Set `LILA_REVOCATION_STATE_DIR` to an existing protected service directory outside the Core database and backup directories. Set `LILA_REVOCATION_INSTALLATION_ID` to the stable ID of that installation. Use the same values for Core and its maintenance commands. Keep this directory and the installation configuration outside the restore set.

During a maintenance window with Core stopped, enroll each owner from the verified live database. Use the authenticated Core owner ID. The `recover` subcommand replays a durable revocation intent after an interrupted write.

```powershell
python -m galaxy_backend.lila_core.ref01_maintenance enroll "C:\LilaData\lila.sqlite3" OWNER_ID
python -m galaxy_backend.lila_core.create_backup "C:\LilaData\lila.sqlite3" "C:\LilaBackups\lila.sqlite3" --ref01-owner OWNER_ID
python -m galaxy_backend.lila_core.verify_backup "C:\LilaBackups\lila.sqlite3" --restore-to "C:\LilaRecovery\lila.sqlite3" --ref01-owner OWNER_ID
```

Keep the `.ref01.json` binding alongside the backup file. Request owner activation only on the enrolled installation with continuously retained service state. A missing or mismatched binding or authority leaves the staged lessons quarantined. For a known move or full-machine rollback, stage the restore without `--ref01-owner`. That copy remains quarantined while ordinary history stays available.

Deleting a memory excludes its recorded source turns from future model context,
including the paired replies and references preserved in revisions. Original
messages remain visible in the owner's conversation history. Both the inference
history reader and the memory queue suppress exact recurrences recognized by
the deleted memory ID, including turns whose queue jobs are still pending.
Independent paraphrases in other messages are outside this source-based rule.

Without a newer exclusion ledger, recovery reflects the chosen backup's point
in time and can contain records deleted later. Backups are private historical
copies. Choose an explicit retention window for the installation and retire
older snapshots under the owner's storage policy. Restoring with exclusions
does not itself erase the source snapshots.

Set `LILA_MEMORY_CONTEXT_BYTES` to cap the UTF-8 bytes of the serialized memory
message sent to a model, including its framing text. The default is 8192.
This is a provider-independent size limit. Model token counts depend on the
tokenizer. Set it to 0 for a history-only comparison.

`LILA_MEMORY_RETRIEVAL_LIMIT` limits the number of records requested by
inference (default 8, range 0–20). Optionally set `LILA_MEMORY_CONTEXT_TOKENS`
to cap the estimated token cost of the memory message as well. This estimate
reserves 16 framing tokens and budgets one token per UTF-8 byte. It is
conservative for common byte-level tokenizers. Actual counts come from the
model provider. A zero value for either setting omits the memory message.

Core sends retrieved memory excerpts only to loopback model endpoints
(`localhost`, `127.0.0.0/8`, or `::1`). The rule applies to native Ollama and
OpenAI-compatible models. LAN, Docker host aliases, and cloud endpoints receive
the regular conversation payload without the retrieved memory block. The
conversation itself can include text a user or assistant previously put into
that chat.

Optional semantic recall before inference uses `LILA_EMBEDDING_BASE_URL` and
`LILA_EMBEDDING_MODEL_ID`. Configure both for a loopback OpenAI-compatible
embeddings endpoint. Core tests up to 24 recent active records after lexical
search and retains direct matches first. Record vectors are encrypted in the
same owner-scoped SQLite store and reused across restarts. Lookup queries'
vectors remain in memory. A record update invalidates its vector, deletion
removes it, and changing the embedding endpoint or model uses a different
cache namespace. A timeout, unavailable endpoint, or invalid embedding
response leaves the lexical results usable.

With embeddings and maintenance enabled, each tick checks up to eight records
for one owner and backfills missing vectors. The checkpoint persists across
Core restarts. On a query with room after lexical search, semantic recall
compares up to 256 additionally indexed records from the same owner.
The query does not re-embed those records. Expired and inactive records remain
outside the returned context.

The Core background worker processes at most 24 queued memory jobs from one
owner per maintenance tick, rotating among owners with pending jobs. The
default interval is 30 seconds. Set
`LILA_MEMORY_MAINTENANCE_INTERVAL_SECONDS=0` to disable background processing
while keeping the bounded processing that runs during retrieval.

Automatic archival is disabled unless `LILA_MEMORY_ARCHIVE_AFTER_DAYS` is set
above zero. Each maintenance tick then examines up to 32 old records. Active
records with explicit metadata and importance at or below
`LILA_MEMORY_ARCHIVE_MAX_IMPORTANCE` (default 0.25) are archived. Age is measured
since the last update. The sweep checkpoint, state changes, and revisions are
committed together. Owners can still inspect the records and their sources or
set the records back to active.

The queue consolidates repeated, exactly matching episodic observations into
semantic observations after evidence from two distinct conversations. Raw
messages, the record ID, and earlier revisions are preserved. Set
`LILA_MEMORY_CONSOLIDATION_MIN_SOURCES` to an integer from 2 through 32 to
choose the threshold, or 0 to disable the layer change. Repeated reports still
accumulate their source references when the layer change is disabled.

Optional model-assisted acquisition uses `LILA_MEMORY_EXTRACTION_BASE_URL` and
`LILA_MEMORY_EXTRACTION_MODEL_ID`. Configure both for a loopback
OpenAI-compatible chat endpoint and leave background maintenance enabled.
The worker processes at most one extra message per tick. It submits only a
bounded excerpt of the original user message. The model must return a JSON
object with one verbatim quote or a null value. Accepted quotes are marked as
unverified observations, and deterministic captures still take precedence.
Provider errors leave the job in SQLite for retry. This feature is off by
default and runs outside the interactive request path. A shared inference
server can still contend for CPU or GPU resources.

## API

- `GET /health`: liveness probe.
- `GET /ready`: readiness probe; returns 503 when configured Redis is unavailable.

`POST /v1/realtime/sessions`

Authenticated lifecycle endpoints: `POST /v1/realtime/sessions/{session_id}/heartbeat` renews a lease and `DELETE /v1/realtime/sessions/{session_id}` releases it. The returned session ID is generated by Galaxy and scoped to the authenticated account.

Requires `Authorization: Bearer <JWT>`.

Request body:

```json
{"character_id":"galaxy.default","voice_id":"alloy"}
```

The backend verifies the JWT signature (RS256 or ES256), issuer, audience, expiry and subject. Legacy Galaxy profile voice IDs are mapped server-side to supported provider voices (`voice.feminine_warm` → `coral`, `voice.feminine_calm` → `shimmer`, `voice.neutral` → `alloy`); new profiles should store provider voice IDs directly. It then applies per-user minute and daily credential-issuance quotas, validates the character against `GALAXY_ALLOWED_CHARACTER_IDS` and the voice against `GALAXY_ALLOWED_VOICES`, and creates a short-lived client secret using the server-only OpenAI API key.

The client cannot choose the model, instructions, tools, or arbitrary provider session fields. The character ID is currently an opaque application identifier; character-to-instruction policy is server-owned and must be added before custom character instructions are supported.

Response contains only `client_secret`, `expires_at_epoch_millis`, and `session_id`. Treat the client secret as sensitive and memory-only.

## Configuration

- `OPENAI_API_KEY`: server-side secret; never put this in Android or source control.
- `AUTH_JWKS_URL`, `AUTH_ISSUER`, `AUTH_AUDIENCE`: selected identity provider's JWT validation settings.
- `SAFETY_IDENTIFIER_HMAC_KEY`: independent random secret used to derive privacy-preserving OpenAI safety identifiers.
- `GALAXY_ALLOWED_VOICES`: comma-separated OpenAI voice allow-list (for example `alloy,coral,shimmer`).
- `GALAXY_ALLOWED_CHARACTER_IDS`: comma-separated character ID allow-list; defaults to `galaxy.default`.
- `REALTIME_MODEL`: server-selected model; defaults to `gpt-realtime`.
- `REALTIME_CLIENT_SECRET_TTL_SECONDS`: 10–7200 seconds; defaults to 600.
- `REALTIME_REQUESTS_PER_MINUTE`: per-user fixed-window limit; defaults to 5 per minute.
- `REALTIME_SESSIONS_PER_DAY`: per-user credential-issuance limit; defaults to 100 in a fixed 24-hour Redis window.
- `REALTIME_MAX_ACTIVE_SESSIONS`: active client lease limit per user; defaults to 2.
- `REALTIME_SESSION_LEASE_SECONDS`: lease duration; defaults to 90 seconds. Android should heartbeat every 30 seconds and close the lease when disconnecting.

## Container

Build and run with Docker:

```bash
docker build -t galaxy-backend .
docker run --rm -p 8000:8000 --env-file .env galaxy-backend
```

Create `.env` from the required configuration above. Never commit it. The image runs as a non-root user and exposes the service on port 8000. Put it behind a TLS-terminating reverse proxy or managed HTTPS ingress.

## Production hardening still required

Production uses a shared Redis-backed atomic minute and daily credential-issuance limiter. Development/test fallback is process-local and resets on restart. Deploy behind HTTPS, monitor lease expirations and provider-side session usage, configure secret rotation and monitoring, and choose a real identity provider before connecting Android. No production authentication provider or deployment is configured by this repository yet.

Request logs include only request ID, method, path, status and duration. Authorization headers, request/response bodies, user IDs and provider secrets are deliberately excluded.

Run tests with `pytest`.

## Lila Core continuity

The authenticated `GET /v1/lila/identity` endpoint returns the owner's stable identity ID and current revision. Use `PUT /v1/lila/identity` with `expected_revision` and `attributes` to replace the approved attributes. Read historical versions at `/v1/lila/identity/revisions/{revision}`. Post `expected_revision` and `restore_revision` to `/v1/lila/identity/rollback` to restore attributes from an earlier version. The character profile remains the source for display name and reply tone.

Submit an auditable suggestion to `POST /v1/lila/identity/proposals` with the expected identity revision, proposed attributes, proposal origin, rationale, significance, and lifetime. Optional evidence points to committed messages for the same owner. Review a proposal at `POST /v1/lila/identity/proposals/{record_id}/review` with a Boolean `accept`. Accepting a persistent proposal commits its review and the new identity version together. Temporary proposals can be inspected or rejected. Use a checkpoint for temporary operational state.

Use `GET /v1/lila/self-model?conversation_id=...` for a consistent read of durable identity, profile, and relevant continuity records. Core resolves the model and provider selection for the supplied conversation. This read does not probe model availability. Inference uses the adapter pinned to the current turn.

Core answers direct questions about its model, tools, and recognized external actions from runtime state. A structured chat request can name Core runtime fields in a JSON answer. Fields such as `selected_model_id`, `generation_tools`, and `file_write_tool_available` come from Core. Recognized action fields describe actions performed by the chat route, which generates text and runs no external actions. Core verifies these answers before delivery and history persistence. Structured answers are held until verification. Ordinary chat uses its existing incremental stream. Free-form model prose remains subject to model error.

Use `GET /v1/lila/continuity/state` to list records and pass the final `record_id` as `after` to read the next page. Use `GET /v1/lila/continuity/state/{record_id}?revision=...` to inspect a previous version. Use `PUT /v1/lila/continuity/state` to submit up to 16 distinct `changes`. Each change supplies `record_id`, `expected_revision`, and a typed `value` with a `kind` of `goal`, `decision`, `self_model_fact`, or `checkpoint`. Start a new record at expected revision zero. The active checkpoint uses the record ID `current`. Related updates commit together, with HTTP 409 for conflicting revisions or invalid state links.

The Self-Model can mark a skill or procedure evidence-backed when its exact statement and evidence match an active procedural fact in the same owner's memory. Archiving or changing that source removes the claim from the inference context. The historical Self-Model revision remains available for audit. Runtime permission and model information come from Core configuration.

Future Reflection and Experience Learning components can submit reviewable identity proposals and associate procedural and decision records with committed message evidence. An Agentic Runtime can read the Self-Model and versioned goal and commitment records. Motivation, affective state, and parallel work can share the checkpoint contract and commit related changes in one transition. Every writer supplies expected revisions. Model output remains reference data until it passes the relevant update boundary.

The default identity and continuity prompt budget is 2048 tokens. Set `LILA_IDENTITY_CONTEXT_TOKENS` from 0 to 8192. Core conservatively bounds rendered UTF-8 bytes when a tokenizer is unavailable. Personalized identity and continuity data follow the existing loopback restriction for retrieved memory. Continuity content enters model requests as quoted reference data.

SQLite schema 17 stores encrypted revision records in the existing Core database. Current Core backups verify both identity and continuity records. For deployment rehearsal, verify a pre-upgrade backup and migrate a copy before opening working data.

### Optional Core image provider (P1)

Image generation is disabled by default. On an isolated, backed-up Core database,
set `LILA_IMAGE_GENERATION_ENABLED=true` before starting Core to enable the
authenticated image routes and initialize encrypted image storage. The existing
`LILA_DATABASE_PATH` and storage encryption key are required. Configure the
owner's ComfyUI endpoint and workflow through the authenticated image-provider API.
Only the approved local endpoint allowlist is accepted; no provider credentials
are returned by the API. Turning the option off disables access, but does not
delete stored images. A database with image storage enabled requires the
image-aware backup and restore implementation.

For an interrupted client request, `GET /v1/lila/image-requests?conversation_id=...`
with the original `Idempotency-Key` header returns only the authenticated
owner's exact saved job. It never submits or refreshes a provider job. A 404
does not authorize resending or prove an earlier provider call did not occur.

### Recent text conversation directory

`GET /v1/lila/conversations?limit=30&offset=0` returns the authenticated
owner's recent chats that have committed, encrypted text-turn receipts and
retained message rows. Each entry contains only `conversation_id` and
`last_activity_epoch_millis`; `next_offset` is null at the end of the bounded
directory. Limits are 1–50 entries and offsets up to 10,000. Reading does not
contact a model, alter a selection, or migrate the storage schema. Clients
should keep the stable main conversation separately, deduplicate pages while
activity changes, and never treat the result as an exhaustive list of
pre-idempotency legacy or image-only chats. The directory fails closed if a
returned receipt cannot be authenticated and matched to its indexed chat.
