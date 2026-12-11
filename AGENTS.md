# Repository guidance for contributors and coding agents

## Research before implementation

Before implementing a new capability or replacing an existing component, read the [architecture](docs/architecture/LILA_CORE_ARCHITECTURE.md), [Research & Reuse Registry](docs/research/REUSE_REGISTRY.md) and relevant specifications. Compare existing implementation and tests with registered candidates; prefer reuse or adaptation only when it reduces verified cost/risk. Record reuse/adapt/build/defer/reject rationale, source revision, licensing, dependency and security constraints, and acceptance tests in the relevant issue/ADR. If nothing fits, explicitly record that finding; do not block urgent fixes or invent dependencies.

Preserve owner isolation, existing secure memory, shared identity, provider neutrality, local-first operation and policy-gated tools. No copying third-party code before license and dependency review. Do not treat generated statements as verified memories or turn research notes into an implementation authorization.

The [roadmap](https://chatgpt.com/space/page_b40d10df5c5081918a95eb6b2b94f288) determines priority and gates. Do not displace an active Maximum Mission or begin a client experiment before its gate. Respect single-writer coordination; read-only audit tasks remain read-only. Report tests on the exact commit, limitations and any unverified claims. Update research registry with evidence and decision status when authorized to edit documentation.
