# ADR-0001: Canonical Lila identity owned by Lila Core

**Status:** accepted; implemented and exact-head CI-tested in Draft PR #145; not merged into main  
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

Draft PR #145 implements the accepted decision at HEAD `941ca2d42ada829a3fe54d2836dbbb61d5c2f87c`:
- immutable server-owned lila.primary snapshot with schema version and SHA-256 revision;
- authenticated GET /v1/lila/identity and fail-closed Core context/provider paths;
- one Core-authored provider-neutral prompt envelope for OpenAI-compatible and Ollama adapters;
- server-owned canonical/legacy provenance for idempotent replay without rewriting historical encrypted payloads;
- durable Core SQLite identity revision (schema 7→8);
- Android remote snapshot repository and strict agent_id / identity_revision validation;
- encrypted Room per-assistant-message identity revision (schema 6→7), additive legacy NULL migration and remote-history reconciliation.

Exact-head Backend CI #168 passed (325 passed, 2 skipped, 1 warning). Android CI #1050 passed 7/7 jobs, including 66 instrumentation tests and live API 33 Android/Core E2E. The E2E confirmed the same identity revision across Ollama, llama.cpp and explicit fallback in one conversation, remote history, Room persistence, independent SQLCipher/WAL reopen and same-conversation ComfyUI CPU image persistence.

Status: Implemented + exact-head CI-tested in Draft PR #145; not merged into main; not physical-device verified. A dedicated identity-profile UI consumer is not claimed.

Acceptance still requires physical-device validation, user-Windows LM Studio and SDXL GPU tests. The PR remains OPEN / Draft.


- immutable server-owned lila.primary snapshot with schema version and SHA-256 revision;
- authenticated GET /v1/lila/identity and fail-closed Core context/provider paths;
- one Core-authored provider-neutral prompt envelope for OpenAI-compatible and Ollama adapters;
- Android remote snapshot repository over the existing authenticated transport;
- strict agent_id / identity_revision validation for normal turns and completed idempotent replay.

Exact-head Backend CI #161 passed (320 passed, 2 skipped, 1 warning). Android CI #1042 passed 7/7 jobs, including live API 33 Android/Core E2E. The E2E confirmed the same identity revision across Ollama, llama.cpp and explicit fallback in one conversation, plus same-conversation ComfyUI CPU image persistence and SQLCipher/WAL reopen.

Status: Implemented + exact-head CI-tested in Draft PR #145; not merged into main; not physical-device verified. Android turn results carry identity revision, but per-message Room persistence and a dedicated identity-profile UI consumer are not yet claimed.

Acceptance still requires physical-device validation and, when identity revision is stored per message, a migration/recovery regression for that metadata. The PR remains OPEN / Draft.


