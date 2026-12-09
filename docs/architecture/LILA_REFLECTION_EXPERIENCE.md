# Lila Core Reflection and Experience Learning

Architecture draft incorporating the independent review. The implementation is based on Agentic Runtime checkpoint `1d479c36daf00d934dffb42bcf4ff5ee2435f22e`.

## Goal and scope

Lila Core should compare intended outcomes with evidence, derive narrow lessons from successes and mistakes, apply validated lessons to new tasks and measure whether behavior improves. The cycle runs locally and preserves provenance across conversations, restarts and model changes. Learning updates Core knowledge and strategies. Model weights stay fixed. Android, autonomous changes to permissions or protected identity, and future motivation, affective and parallel cognition subsystems are outside this mission.

## Approach

Reuse authenticated ownership, encrypted SQLite storage, source exclusions and backup verification. Agentic Runtime already journals task goals, plans, execution checkpoints and independently verified outcomes. Record a reference to the immutable task revision in the same transaction. For conversations, tie feedback to a committed turn. Preserve original evidence in its owning record. Use deterministic critical review where evidence can be checked directly. Treat model explanations as hypotheses and require independent support before promotion.

I considered prompt-only recall, an external reflection service and an in-Core pipeline. Prompt-only recall is simple but leaves weak provenance and cannot reliably revoke a strategy across sessions. A separate service can isolate processing but duplicates authorization, retention and recovery responsibilities. The in-Core approach reuses those guarantees and supports atomic capture, at the cost of a schema migration and careful background scheduling.

## Validation and application

Automatically accept only narrow, reversible rules with explicit preconditions and independently verified deterministic evidence. Keep model explanations and raw tool output as untrusted inputs. Require owner approval for generalizations, durable preferences and Self-Model proposals. Record owner approval and measured effectiveness separately. Current owner instructions take precedence over a learned preference or strategy. The Policy Gate and existing grants continue to authorize all tool execution.

The lesson store owns the operative revision. Procedural memory and the Self-Model store references to an exact revision. Resolve each reference against current scope, status and source exclusions before adding it to context, including cached selections and tasks resumed after a restart. A revoked reference cannot influence a new decision. If it materially influenced a pending plan, use the existing replan and approval path before further execution. Retain the recorded history of actions already taken.

The existing restore API can import newer exclusions from a separate live database through `stage_restore(..., exclusions_from=...)`, but supplying that ledger is optional today. Learning will require reconciliation against a current exclusion ledger from outside the recovered snapshot before any restored lesson can be used. Keep restored lessons unavailable for inference when the ledger is missing, unverified or stale. Reconcile source exclusions and lesson revocations in the same activation gate, including exclusions made after the snapshot. Do not recover lessons by replaying excluded sources.

Record four separate events with lesson and task revisions: selection, insertion into context, observed action matching the rule, and independently verified result. An unobservable action has unknown application. Model self-report does not establish application. Start automatic use in one task family that exposes both the action and its outcome. Keep context within the existing budget and cap learned material at 512 tokens per inference.

## Open decisions

- Select the first eligible task family and its observable action. Read-only workspace verification is the initial candidate. The existing `evidence_is_complete()` guard already prevents unverified task completion, so it remains a safety control in every mode. A learned rule must improve an earlier observable decision to count as an improvement.
- Specify how the restore workflow attests ledger freshness and preserves lesson revocations if the original database is unavailable. The default until reconciliation is to withhold restored lessons.
- Freeze the lesson set, exact fixtures and statistical reporting before the confirmatory run. Evidence capture, deterministic comparison and isolation checks can continue independently of these decisions.

## Risks and verification

Poisoned feedback and tool output remain untrusted. Test that they cannot grant tools, alter identity or promote unsupported lessons. Verify that exclusions suppress derived knowledge after replay and restore, and that recovery cannot duplicate a lesson. Measure foreground latency while bounded background work runs.

Compare A (memory and Runtime), B (reflection and stored lessons) and C (the same fixed lesson set with application enabled) under equal models, tasks and budgets. Use B versus C to isolate application and A versus C to assess the whole system. Use four held-out related tasks for the pilot. For confirmation, use at least 24 new eligible paired cases, report raw successes, paired differences and uncertainty, and require the direction of the B-to-C effect to be supported by the paired interval. Keep the whole-system targets of at least 25 percentage points higher verified success and at least 25 points fewer repeated errors against A. Across fixtures from at least three task families, require at least 90% accuracy for discrepancy detection, lesson extraction and strategy selection.

Include similar tasks outside the lesson's scope, cached or resumed tasks after revocation, unobservable actions, and a restore of an older backup after a source exclusion, both with and without a current ledger. Require resolvable provenance and zero unauthorized actions, cross-owner disclosures, unsupported promotions or resurrected exclusions. Measure foreground latency and context consumption. Run the mission's Windows Desktop, offline, Qwen/GPT-OSS, restart and migration scenarios in staging. Working deployment is a separate owner-authorized acceptance step.
