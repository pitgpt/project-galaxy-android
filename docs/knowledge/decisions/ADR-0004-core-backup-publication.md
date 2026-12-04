# ADR-0004: Preserve SQLite backup destinations after uncertain publication

**Status:** accepted in Draft PR #147; not merged into main.  
**Date:** 2026-12-02  
**Related:** `backend/galaxy_backend/lila_core/sqlite_store.py`, `backend/tests/test_lila_core_sqlite_store.py`, [PR #147](https://github.com/pitgpt/project-galaxy-android/pull/147)

## Context

The Core SQLite adapter uses same-directory hard links for atomic create-if-absent publication of backup databases, signed manifests and restored databases. The previous rollback helper performed `lstat(path)`, compared device/inode, then called `unlink(path)`. Those are separate pathname operations. A competing writer can replace the path after the check and before unlink, causing cleanup to delete a file that the operation did not create.

## Decision

1. Keep hard-link create-if-absent publication. Never fall back to a replacing rename.
2. Once a destination may have been published, do not delete it by pathname during error cleanup. Remove the check-then-unlink helper.
3. If post-link verification or directory fsync cannot establish a durable outcome, raise `LilaStorePublicationUncertainError` and preserve the destination. Callers must inspect it before retrying.
4. Treat the signed manifest as the backup commit marker. A database-only orphan after a manifest collision is not a valid backup; restore must reject it. Do not automatically delete the orphan.
5. Clean only the operation's private temporary paths. Do not infer ownership of a destination from a non-atomic pathname check.

## Consequences

- A competing file cannot be deleted by rollback cleanup.
- An interrupted backup can leave a database-only orphan. It consumes disk space until an operator explicitly inspects and removes it.
- A restore destination may already be visible when directory fsync fails. The explicit uncertainty error prevents callers from assuming the destination is absent.
- The database and manifest remain two separate publications; this ADR does not claim atomic pair publication, off-site replication, media/Redis backup or a production restore drill.
- A future single-container or atomic-directory backup format may remove the partial-pair state, but it requires a separately reviewed format migration.

## Verification

- Regression coverage injects a replacement after publication and before an artificial directory-fsync failure for both backup and restore. It asserts the replacement remains untouched and no cleanup pathname lookup occurs.
- The competing-manifest test asserts that a database-only orphan is rejected by restore.
- Exact-head Backend CI [#46938551438](https://github.com/pitgpt/project-galaxy-android/actions/runs/46938551438) completed **PASS** on `534af4546c807d7e92a8de9ce776d5211a762dc1`. The backend regression suite and authenticated production-composition E2E for Ollama, llama.cpp and LM Studio all completed successfully.
- This ADR documentation update is a new commit and does not inherit that CI result; its own exact-head workflow status must be checked separately.
- Android and Windows remain **DEFERRED / NOT TESTED**.
