# ADR-0001: Canonical Lila identity owned by Lila Core

**Status:** accepted; canonical identity implementation remains unchanged by the backup-policy test slice. Current Draft PR #145 HEAD is `dc4594229e0edc261c8d3fb2f72359183a71c512`; exact-head Backend CI #46824898258 PASS, Android CI #46824898213 IN PROGRESS. Not merged into main.  
**Date:** 2026-11-28  
**Related:** docs/architecture/LILA_CORE_ARCHITECTURE.md, Draft PR #143, Draft PR #145

## Context

Galaxy must preserve one coherent Lila identity while switching among cloud/local models and Android/Desktop clients. If each application, provider or model prompt owns a separate persona and memory, identity and behaviour will drift. Global identity must also be kept separate from private owner-specific preferences, goals, history and memories.

## Decision

Lila Core is the single canonical owner of identity. The stable agent identifier is lila.primary. Core exposes a versioned, provider-neutral identity snapshot to authorized clients and includes the same identity in every model adapter context.

The snapshot is intended to include:
- stable agent ID;
- schema version and canonical revision digest;
- display name and persona;
- communication principles;
- safety boundaries;
- optional opaque visual/voice reference IDs.

The global snapshot must not contain a particular owner's private goals, preferences, memories, account identifier or conversation history. Those data remain owner-scoped and are retrieved using the principal derived from validated server authentication.

Clients may cache a verified snapshot for display/offline rendering, but must not silently replace a failed Core response with a bundled persona when creating a model turn.

## Consequences

- Provider/model changes do not create a new Lila identity.
- Android and Desktop consume a common Core contract.
- Core must validate schema and revision digest before using the snapshot.
- Context assembly must fail clearly when canonical identity cannot be loaded.
- Owner-specific memory and preferences remain separately scoped.
- Identity changes require provenance, versioning and review; no silent cross-owner propagation.

## Implementation and verification state

Draft PR #145 implements the accepted decision at HEAD `ea0859f61892ebee09c9e92176888434d49616bb`:
- immutable server-owned lila.primary snapshot with schema version and SHA-256 revision;
- authenticated GET /v1/lila/identity and fail-closed Core context/provider paths;
- one Core-authored provider-neutral prompt envelope for OpenAI-compatible and Ollama adapters;
- server-owned canonical/legacy provenance for idempotent replay without rewriting historical encrypted payloads;
- durable Core SQLite identity revision (schema 7→8);
- Android remote snapshot repository and strict agent_id / identity_revision validation;
- encrypted Room per-assistant-message identity revision (schema 6→7), additive legacy NULL migration and remote-history reconciliation.

Exact-head Backend CI #46326872686 passed. Android CI #46326872679 passed 7/7 jobs, including Android instrumentation and live API 33 Android/Core E2E. The E2E confirmed the same identity revision across Ollama, llama.cpp and explicit fallback in one conversation, remote history, Room persistence, independent SQLCipher/WAL reopen and same-conversation ComfyUI CPU image persistence.

GalaxyHome now exposes a read-only identity-profile consumer backed by the authenticated Core repository; two Compose tests cover rendering and fail-closed error/redaction/retry. Status: Implemented + exact-head CI-tested in Draft PR #145; not merged into main; not physical-device verified.

Acceptance still requires physical-device validation, user-Windows LM Studio and SDXL GPU tests. The PR remains OPEN / Draft.


## Latest verification — 2026-11-30 04:03 MSK

- Current Draft PR #145 HEAD `ea0859f61892ebee09c9e92176888434d49616bb`, 24 ahead / 0 behind current #132 head `f0fb9f74a7cc64759e54190c272946d3ad795e21`.
- Exact-head Backend CI #46326872686 PASS; exact-head Android CI #46326872679 PASS 7/7, including identity UI instrumentation and live Android/Core E2E with Ollama, llama.cpp, explicit fallback and ComfyUI CPU image history.
- The Android CI run lasted 22m31s and completed below the 30-minute delay threshold.
- Status remains Implemented + exact-head CI-tested in OPEN / Draft #145; not merged into main and not physical-device verified. Live LM Studio on user Windows, live cloud provider, SDXL GPU and Desktop executable remain unverified.


## Latest branch verification — 2026-12-02

- Current Draft PR #145 HEAD: `616e7f3d447935761f9e4b95edfefd7486932f64`; live compare with #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`: 58 ahead / 0 behind; merge base equals #132.
- The canonical identity implementation and Android identity projection are unchanged by this memory-backfill E2E increment.
- Previous identity exact-head evidence remains the successful run on `ea0859f61892ebee09c9e92176888434d49616bb`; do not transfer that PASS to the new branch HEAD.
- Current exact-head Backend CI [#46772799532](https://github.com/pitgpt/project-galaxy-android/actions/runs/46772799532) and Android CI [#46772799575](https://github.com/pitgpt/project-galaxy-android/actions/runs/46772799575) are IN PROGRESS.
- PR #145 remains OPEN / Draft and is not merged into main. No physical-device identity or backup/restore acceptance is claimed.


## Latest branch verification — 2026-12-02

- Current Draft PR #145 HEAD: `341f0142f68bed31bfd8ffe24e29774167ae305a`; live compare with #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`: 59 ahead / 0 behind; merge base equals #132.
- The canonical identity implementation and Android identity projection are unchanged by this memory-backfill E2E increment.
- Previous identity exact-head evidence remains the successful run on `ea0859f61892ebee09c9e92176888434d49616bb`; do not transfer that PASS to the new branch HEAD.
- Current exact-head Backend CI [#46773460216](https://github.com/pitgpt/project-galaxy-android/actions/runs/46773460216) and Android CI [#46773460138](https://github.com/pitgpt/project-galaxy-android/actions/runs/46773460138) are IN PROGRESS.
- PR #145 remains OPEN / Draft and is not merged into main. No physical-device identity or backup/restore acceptance is claimed.


## Live branch verification — 2026-12-02 07:10 MSK

- Current Draft PR #145 HEAD: `069da4e14dd9adac9a4900c92e6697eaa50527e3`; live compare with #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`: 66 ahead / 0 behind; merge base equals #132.
- The identity implementation, canonical prompt envelope and identity revision persistence are unchanged by this Compose memory-screen lifecycle correction.
- Superseded exact-head Android CI [#46792389928](https://github.com/pitgpt/project-galaxy-android/actions/runs/46792389928) failed in the memory-screen live E2E because cleanup called Compose setContent twice; backend CI [#46792389817](https://github.com/pitgpt/project-galaxy-android/actions/runs/46792389817) passed 387 tests, 2 skipped and one existing warning.
- Commit [`069da4e`](https://github.com/pitgpt/project-galaxy-android/commit/069da4e14dd9adac9a4900c92e6697eaa50527e3) retains one Compose root and hides the screen through the existing state in finally. New exact-head Android CI [#46808059861](https://github.com/pitgpt/project-galaxy-android/actions/runs/46808059861) and Backend CI [#46808059947](https://github.com/pitgpt/project-galaxy-android/actions/runs/46808059947) are IN PROGRESS; no new-head PASS is claimed.
- PR #145 remains OPEN / Draft, not merged into main and not physical-device verified. The accepted identity ADR is unchanged; no identity contract or fallback behavior was modified.


## Latest verification — 2026-12-02

- Current Draft PR #145 HEAD: `dc4594229e0edc261c8d3fb2f72359183a71c512`, 68 ahead / 0 behind current #132 HEAD `f0fb9f74a7cc64759e54190c272946d3ad795e21`.
- Canonical identity code and its provider-neutral prompt envelope are unchanged by the P0-A backup-policy verification slice.
- Backend CI #46824898258 PASS; Android CI #46824898213 IN PROGRESS at this snapshot. Do not transfer a PASS from earlier HEADs to this commit.
- PR #145 remains OPEN / Draft and is not merged into main. Physical-device identity, backup/restore and Keystore recovery are not verified.
