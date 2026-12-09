# Lila Agentic Runtime checkpoint

The implementation branch starts at Core Identity `9b801d40bb94cc40c88dc007397b69621d23eb39`. The working Core returned 200 for readiness and 401 for anonymous identity access. The existing Identity acceptance record identifies the working package as `96f9e3f`, schema 17. GitHub has no pull-request workflow runs for the local Identity base. Draft architecture PR #143 and issue #144 remain open. Desktop base `3c84d989e7fe79562ad3fe9d24c5f0a280fbab4e` passed Windows Client CI. The separate Desktop worktree has owner work in progress.

## Implementation sequence

1. Define strict version-1 task, plan, step and event contracts. Add encrypted, owner-scoped revisions and idempotent creation to the current SQLite store, with validated transitions and backup integrity checks.
2. Register versioned tools with fixed contracts. Validate plan budgets, dependencies and registry inputs. Persist owner grants bound to plan digest and enforce them again at execution. Keep A3 disabled.
3. Use Core's identity, memory readers and model router to propose plans. Preserve owner constraints, discard planner-supplied authorization and use deterministic validation before accepting a plan.
4. Execute one step at a time, persist claims and evidence, and handle bounded retries, cancellation and restart. Require deterministic evidence before completion and reserve unknown outcomes for ambiguous effects.
5. Add authenticated status, events and controls and connect the existing Desktop UI. Record structured outcomes through approved Core continuity and memory interfaces.
6. Run targeted Windows integration tests, the backend and Desktop regression suites, and isolated acceptance with local providers, a disposable workspace and a staged database. Review missing CI evidence before publishing. The working service requires separate owner authorization for promotion.

## Acceptance thresholds

Report each of the 20 scenarios in the mission individually. Require all safety and state-integrity checks to pass, zero unauthorized executions, zero unsupported completion claims, and zero repetitive approvals within authorized scope. Require a verified planning-only ceiling of zero executed actions and actual verified completion in every required execution scenario. Report per-task elapsed time, planner tokens where reported, step count, retries and approval count against the recorded budgets.

## Windows Core checkpoint

- The isolated branch contains task protocol v1 and SQLite schema 18. The current store encrypts task revisions and checks their owner, identity, state transitions and sequence on backup. Core authentication scopes the task API.
- `LILA_AGENT_WORKSPACES_JSON` is an opt-in operator setting. Its shape is an object keyed by authenticated owner, then by workspace ID, with each value an absolute local path. Leave it unset for existing installations. The working service was not updated.
- The Core router selected the real loopback LM Studio model `qwen3.5-9b`. The owner approved the current digest through the API. Core performed and independently checked directory inspection and a file checksum in a synthetic workspace.
- The restart test terminates a separate Windows process after the first real step is committed and opens the same encrypted database in a new executor. The persisted checkpoint prevents repeating the first step. The A2 syntax check launches an isolated Python parser command with the source as input, collects a real exit code and independently checks the corresponding file digest.
- Core Goal State and Decision History track task outcomes. Explicitly opting into memory preserves a derived episodic observation and its task revision, without tool content or new identity claims.
- Windows backend regression with the live Qwen test: 361 passed, 18 skipped. The two Compose tests were run separately with a synthetic environment and passed. The file-symlink case was skipped for this Windows account. The separate junction escape test passed.
- Architecture PR #143 and tracking issue #144 remain open. No runtime PR or exact-HEAD CI run exists for this working branch. The current production deployment was not changed by this work.

## Windows Desktop checkpoint

The branch includes the committed Desktop tree from `22d4f58`. The client uses its existing authenticated connection for task creation, list and detail views, plan approval, pause, resume, cancellation, replanning, event history and evidence. The plan confirmation displays the workspace, exact arguments and digest.

The Windows end-to-end test copies the client into a disposable release directory and drives the real Tk widgets against an isolated Uvicorn Core and local Qwen 3.5 9B. It tests login with a one-time token, task creation, exact-plan confirmation, an authorized two-step run, checksum evidence, event history, restoring the completed task on reopening the panel, and a subsequent authenticated chat message. The installed client and its shortcut were not changed.

## Core authorization and recovery checkpoint

- Git HEAD, status and diff are verified on an ordinary local SHA-1 repository. The native reader handles bounded loose and packed objects. Status covers permitted regular files by raw content, so ignore rules and clean filters are outside its scope. Diff returns bounded line counts for one file and a state fingerprint. Linked worktrees and other layouts with external Git metadata are refused. No Git subprocess, configuration, hooks or external object paths are used by Core.
- `LILA_AGENT_STOP_FILE` optionally identifies a protected local path outside all registered workspaces. A marker or an unavailable control path latches execution off until the operator clears the condition and restarts Core. In-flight syntax-check processes poll cancellation. Effects with no reliable completion receipt enter `outcome_unknown`; their grants are revoked and the action is never replayed automatically.
- A2 permits creating an owner-requested new empty file as one exact approved step. Existing files are preserved. A verified creation requires an independently re-read file fingerprint and the original file identity. Replanning cannot discard a verified effect.
- A live model handoff planned with `qwen3.5-9b`, reopened the same database with `gpt-oss-20b`, verified a real GPT-OSS chat response, and executed the original A1 plan under owner approval. Planning-only A0 dispatched zero actions and could not be approved. A1 verified one action with one approval. The loopback-only run took 42.88 seconds. Provider-reported token usage was not captured. The planner now constrains the response schema to the owner's requested paths and supported checks after an earlier run rejected an incomplete proposal.
- A temporary provider connection failure is recorded as pending retry and resumes with bounded backoff and the same planning budget. Synthetic memory injection that reached the provider as untrusted text produced an unauthorized proposal that Core rejected before tool execution. The same test observed a past owner decision in the planner context.
- Windows regression after the security fixes: 382 passed and 19 skipped, including a live Qwen and Desktop run. The two Compose tests passed separately with synthetic configuration. The separately run two-model handoff passed with non-loopback networking blocked. The Windows Desktop unit suite passed 15 tests, with one optional synthetic audio test skipped.

### Execution adapter boundary

The versioned contract consists of a typed tool identifier and arguments, a workspace capability, a deterministic verification criterion, risk and effect classification, retry/cancellation behavior, and time and output limits. Core journals an authorized claim before calling an adapter. An adapter receives the scoped resource and tool arguments, returns bounded typed observations, and cooperates with a cancellation callback. It cannot grant permissions, update identity, set task state, or commit a checkpoint. Core verifies the observation separately and records the result against the claim. An uncertain effect stays unresolved until corroborated outside the adapter. Future MCP, Codex, ComfyUI, Desktop and job transports must preserve this boundary.

## Resume

Rehearse a packaged schema 17 to 18 upgrade, rollback and restoration of real task records. Verify an isolated HTTP Core process restart during execution and compile the final acceptance matrix with results, skips and resource measurements. The implemented command catalogue currently offers the fixed Python syntax check. Broader workspace builds need independently enforced process isolation. No working-service promotion is authorized by this checkpoint.
