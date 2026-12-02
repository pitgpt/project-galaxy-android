# ADR-0002: Agentic Runtime extends the existing Lila Core

**Status:** approved for staged implementation; execution implementation gated by prerequisites  
**Date:** 2026-11-28  
**Related:** Draft PR #143, GitHub issue #144, ADR-0001

## Context

Lila needs to accept goals, plan actions, request approval, execute tools, verify results and recover interrupted work. A separate agent service or framework as the primary orchestrator could duplicate identity, memory, authorization and task state, splitting the system into competing authorities.

## Decision

Implement Agentic Runtime as a first-class functional contour inside the existing Lila Core. Do not create a second Core, independent identity store, parallel memory system or primary external orchestrator.

Lila Core owns:
- goal interpretation and planning orchestration;
- typed task/plan/action contracts;
- durable owner-scoped task state;
- Tool Registry;
- server-side Policy Gate;
- plan-bound approvals;
- bounded execution and cancellation;
- evidence-based verification;
- audit and controlled memory/reflection proposals.

Model-generated plans, memory retrieval and tool outputs are untrusted data. A model may propose an action but cannot authorize it. Every tool invocation must pass an independent server-side authorization check.

The first execution path is sequential, bounded and supervised. Read-only workspace tools precede any write-capable operation. No unrestricted shell, full-disk access or arbitrary network access is included in the initial MVP.

## Required approval semantics

Approvals bind to an immutable plan digest, exact step/tool/arguments/scope and expiry. A changed plan or arguments invalidate prior approval. Policy must be revalidated immediately before each execution.

## Delivery order

The approved plan in Draft PR #143 / issue #144 requires:
1. readiness and dependency reconciliation;
2. typed agent protocol and durable Task Store;
3. Policy Gate and digest-bound approvals;
4. read-only native workspace tools;
5. supervised executor, recovery and verification;
6. Android task UX;
7. paired Windows Desktop Agent;
8. constrained MCP/external runtime adapters;
9. subagents, bounded parallelism, scheduler and reflection only after their dependencies.

P0-A (encrypted storage), P0-B (real authenticated Core chat/history/identity), P0-C (provider routing) and P1 (same-conversation ComfyUI) remain ahead of execution implementation.

## Consequences

- Existing Core services are reused rather than duplicated.
- Tool security and autonomy are controlled centrally.
- Task history remains separate from semantic memory.
- Hidden model reasoning and secret payloads are not persisted.
- Autonomy level does not increase automatically; every capability has a defined scope, expiry and audit trail.
- External runtimes remain replaceable adapters and cannot become the owner of policy or memory.

## Verification state

PR #143 is an approved architecture/design/documentation PR with successful Android CI run #1025. It does not implement a general Task Store, Tool Registry, Policy Gate, Approval Workflow or execution engine. Any code implementation must be a separate reviewable vertical slice after prerequisites pass.
