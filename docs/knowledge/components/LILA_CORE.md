# Component: Lila Core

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
- PR #127 — authenticated Galaxy Android chat integration.
- PR #128–#129 — provider discovery, registry, egress validation and routing.
- PR #130 — Android provider configuration, selection UI and encrypted client-side integration.
- PR #145 — canonical versioned identity snapshot and common prompt envelope.

See each PR for actual branch/base, changed files, current head and exact-head CI. The PR numbers describe development slices, not main integration.

## Context and memory

The Core context model separates:
- current conversation messages;
- retrieved relevant memories;
- canonical global Lila identity.

Owner-specific preferences, goals, memories and history must be scoped by principal derived from validated JWT. They are not global identity fields and must not leak between owners.

Context assembly is bounded: the code in the identity development branch limits history and memory counts and validates the context model. The latest identity PR #145 introduces a required identity field; some integration/test paths still omit it, which explains part of its failing exact-head CI. Do not remove the required field just to suppress tests.

## Identity

Canonical identity proposal:
- stable agent ID: lila.primary;
- schema version;
- display name/persona;
- communication principles;
- safety boundaries;
- optional visual/voice reference IDs;
- SHA-256 digest of normalized snapshot.

The snapshot is global and provider-neutral. Owner-specific memories, project context, user goals and preferences stay in per-owner storage. Identity should be loaded and digest-validated before owner history/memory is read. Failure should be explicit and fail closed; an arbitrary provider prompt or bundled client persona must not silently replace it.

PR #145 is the implementation slice. Exact-head CI failed on SHA e60529d... because ContextAssembler identity was missing in some test call paths and provider registry tests referenced undefined PRIMARY_IDENTITY. The identity implementation is therefore not marked Tested until fixed and both CI workflows pass for the new exact head.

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
