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

## 2026-11-28 — P0-B identity projection and live Android/Core acceptance

- Updated the PR #145 snapshot after exact HEAD c3114feadd7884911fca5cb8c794fb63e5255d04.
- Recorded the Android authenticated remote identity repository, strict turn identity metadata and provider-switch identity revision checks.
- Backend CI #161 passed (320 passed, 2 skipped, 1 warning); Android CI #1042 passed 7/7 jobs, including API 33 live Android/Core E2E with Ollama, llama.cpp, explicit fallback, same-conversation ComfyUI CPU image persistence, SQLCipher/WAL reopen and APK build.
- Recorded the 34m10s workflow duration and confirmed no job remained stuck; the long live E2E and final 55-second APK build completed successfully.
- Explicitly retained the limitations: no physical Android, user-Windows LM Studio, SDXL GPU inference, per-message Room identity-revision persistence or Desktop executable verification.


## 2026-11-29 — P0-B identity revision persistence and final exact-head CI

- Refreshed PR #145 to HEAD `941ca2d42ada829a3fe54d2836dbbb61d5c2f87c`, 20 ahead / 0 behind base #132.
- Added Core SQLite durable identity revision (schema 7→8), server-owned canonical/legacy provenance and Android encrypted Room per-assistant-message identity revision (schema 6→7), including legacy NULL preservation and remote-history reconciliation.
- Backend CI #168 passed: 325 passed, 2 skipped, 1 deprecation warning.
- Android CI #1050 passed 7/7 jobs, including 66 instrumentation tests, Live API 33 Android/Core E2E with Ollama and llama.cpp, explicit fallback, same-conversation ComfyUI CPU job, SQLCipher/WAL reopen and encrypted image readback.
- The Live Android/Core E2E took 33m17s and the full Android workflow 34m55s, exceeding the 30-minute threshold but completing successfully; no job remains pending.
- Updated P0-A/P0-B/P0-C/P1 acceptance state. Physical Android, Windows LM Studio, SDXL GPU and Desktop executable remain unverified; PRs are Draft and main is unchanged.


## 2026-11-29 — live branch-topology reconciliation

- Refreshed `PROJECT_STATE.md` from the current GitHub PR heads, base refs, compare results and exact-head workflow runs.
- Corrected the stale #124 comparison: current #124 → #123 is 5 ahead / 8 behind, not 5 / 0. Recorded #118 → #116 at 5 / 2 and #116/#117 → main at 13 / 1 and 6 / 1.
- Recorded that #124 is an older, partially superseded SQLCipher migration-test branch; no branch synchronization or PR retargeting was performed.
- Verified terminal exact-head success for the reviewed P0/Core/SQLCipher dependency heads and updated PR #146's description with the current evidence.
- PR #146 remains Draft; no product code, main, user data or repository settings changed.
