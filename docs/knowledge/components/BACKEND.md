# Component: Galaxy Backend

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

PR #116 is the initial foundation; #118–#129 add context, memory, turn service and provider functionality. PR #145 adds Core-owned identity snapshot but currently fails exact-head CI.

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
