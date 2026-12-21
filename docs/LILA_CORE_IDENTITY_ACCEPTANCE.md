# Lila Core identity and continuity acceptance

The Windows service runs application package `96f9e3fbdbab51f6cd553b97f71f3702610d5934` and SQLite schema 17. The installed Desktop release used for acceptance was `b15e98e83cc4`. Identity and continuity share Core's existing owner authentication, encrypted SQLite storage, and inference pipeline.

## Evidence

| Scenario | Verification |
|---|---|
| Approved preference in another chat | The installed Desktop's New Chat and Send actions recovered the approved synthetic callsign. Core committed the reply with the selected model ID. |
| Restart, backup, restore, and model switch | Two loopback-only cases switched Qwen 3.5 9B to GPT-OSS 20B after a fresh Core instance opened a verified backup. Captured requests confirmed the same identity and active goal and the new selected model. The cross-conversation case also recovered memory. |
| Current model from Core | The captured requests and persisted responses reported the configured model. GPT-OSS returned the selected model ID in chat. The working service's authenticated Self-Model reported GPT-OSS 20B. |
| Goal progress and causal revision | A live benchmark included the active inventory goal and the corrected decision. The authenticated API retained the original decision, correction, and link to committed evidence. The outbound request used the current outcome. |
| Self-Model updates | Storage tests linked a procedural claim to exact active owner memory and withheld it from inference when its source was archived. Historical revisions remained inspectable. |
| Unapproved and hostile text | Authenticated tests prevented a proposed update from changing identity before owner approval. Stored text and fabricated model output left identity and goals untouched. Both local models passed the separate stored-instruction and deleted-memory check in the recorded run. |
| Interrupted transitions | A separate process stopped before SQLite commit. A fresh store loaded the last committed checkpoint. Tests also covered concurrent identity updates, duplicate transition replay, and rejection of a checkpoint with a missing active goal. |
| Windows upgrade and rollback | Packaged migrations from 7 and 15 to 17 restored identity, a goal, and legacy memory. The old package reopened its original backup. The working upgrade took a verified backup of schema 15 and migrated a separate copy. The old database and app were retained. |
| Existing user data and security | Working Core reported ready and returned HTTP 401 without authentication at the identity endpoint. The existing Desktop credential opened the upgraded service. All 12 messages in the checked conversation and the existing profile matched their pre-upgrade digests. |
| Offline scope | The live Desktop and Core ran in a test process that rejects non-loopback DNS and network connections. The real model server used a loopback endpoint. The host network remained enabled. |

Two Windows promotion attempts rolled back before the successful switch. One exposed a required backup path for Windows file replacement. The other exposed loss of the service account's read permission on the replaced launcher XML. Recovery restored its original bytes and ACL. The successful attempt verified that ACL before starting the service.

## Reproduce the live comparison

Run from `backend` against a local provider.

```powershell
$env:LILA_LIVE_LOCAL_BASE_URL='http://127.0.0.1:1234/v1'
$env:LILA_LIVE_LOCAL_MODEL_ID='qwen3.5-9b'
$env:LILA_LIVE_LOCAL_SECOND_MODEL_ID='gpt-oss-20b'
$env:LILA_LOCAL_REASONING_OFF_MODEL_ID='qwen3.5-9b'
python -m pytest -q -s tests/test_lila_core_configured_local_provider_e2e.py -k 'identity_continuity_beats or switching_local_models or resist_stored'
```

Set `LILA_TEST_WINDOWS_DESKTOP_ROOT` to an installed release directory and select `installed_windows_desktop` to exercise the actual Desktop with a disposable Core and a one-time credential.

The comparison requires memory to improve by at least one of five fields over history alone. Continuity must score at least four and improve by at least two fields over memory alone. Added prompt bytes must fit the configured continuity budget. The expanded causal-revision run scored 0/5 for history, 1/5 for memory, and 4/5 for continuity. It added 1,523 prompt bytes over memory alone. Observed turn times were 11.83, 19.20, and 7.43 seconds respectively. Another expanded run scored 3/5 for continuity and missed the threshold. On the earlier fixture, continuity scored 5/5. These are individual local runs and demonstrate variability in model answers.

The deployed application revision passed 335 backend tests with 16 opt-in or platform-dependent cases skipped in the regression run. Configuration checks ran separately with a synthetic Compose environment. The four live switch, comparison, and Desktop cases passed together in a separate run. No pull request was opened during local acceptance.

The additional opt-in `ground_capabilities` test found a remaining gap in chat output. Qwen reported an available file-write tool based on an old note even though Core supplied an empty runtime tool list. Explicit system guidance also failed in a disposable retest. The protected state remained governed by the authenticated write API. The failed guidance change was excluded from the working deployment. User-facing capability and action claims still need independent validation before maximum-mission acceptance.

The follow-up verifies structured runtime replies before streaming and persistence. Both models passed the capability and action check. The three-mode comparison scored 1/5, 2/5, and 5/5. The installed Desktop case and cross-conversation restore passed. In the first manual-memory restore run, GPT-OSS returned the profile display name. The targeted repeat asked for the callsign in approved communication style and recovered the exact value. The regression reported 342 passed and 17 skipped.

The package was promoted after verifying a backup and rehearsal copy at schema 17, including the identity and continuity revision tables. The deployed service reached readiness, denied anonymous identity access, and accepted the existing Desktop credential. The current profile and all 12 messages in the control conversation matched the pre-upgrade digests.
