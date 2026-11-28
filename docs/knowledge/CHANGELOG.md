# Knowledge Base Changelog

## 2026-11-28 — Initial Knowledge Base

- Added the repository-native wiki entry point under docs/knowledge.
- Recorded the main baseline and separated implementation in main from work in open Draft PRs.
- Added the architecture map, feature status register and mandatory development/update procedure.
- Added component notes for Android, backend, Lila Core, image generation and Lila Desktop.
- Added ADRs for canonical identity, Agentic Runtime ownership and the Desktop client boundary.
- Added exact SHA / CI evidence for selected active PRs and recorded the current PR #145 identity-integration blocker.
- Added source register and rules for keeping knowledge synchronized with code and CI.

Initial snapshot base: main commit fa790c1cfb30111463d469b00d056f107b448db2.

## 2026-11-28 — CI snapshot refresh

- Refreshed the PR #132 integration status after Android CI run #1028 reached terminal success: 7/7 jobs passed, including the live Ollama + llama.cpp + ComfyUI Android companion E2E.

- Added a root README entry point to the Knowledge Base and reconciled legacy backend/voice/rate-limiter wording with the inspected main source.
