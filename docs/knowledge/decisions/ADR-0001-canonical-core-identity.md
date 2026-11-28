# ADR-0001: Canonical Lila identity owned by Lila Core

**Status:** accepted architectural direction; implementation slice not yet verified  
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

PR #145 adds the server-side versioned identity snapshot, authenticated GET identity endpoint, digest validation and provider-neutral prompt envelope. Its exact-head CI currently fails: some ContextAssembler/test paths omit the newly required identity field, and provider-registry test paths reference PRIMARY_IDENTITY without a valid import/fixture. Therefore the design decision is recorded as accepted, but the code slice is not yet marked Tested or Integrated.

Acceptance requires exact-head backend and Android CI passes, identity digest/tamper tests, provider parity, cross-owner isolation and a real authenticated Android turn through the Core.
