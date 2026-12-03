# Lila Core Prompt Library — first implementation slice

**Base:** ComfyUI integration PR #132, commit `f0fb9f74a7cc64759e54190c272946d3ad795e21`
**Feature branch:** `feature/lila-prompt-library`

## Scope

This slice adds prompt preset persistence and integrates a minimal save/apply/browse surface into the existing image-generation panel. It extends the existing Room/SQLCipher database and does not add a separate gallery, provider, or plaintext storage.

## Data and privacy

- Presets are scoped to a stable Lila conversation; list and delete operations are scope-bound.
- Positive and negative prompts are persisted in the existing SQLCipher Room database.
- Prompt contents are redacted from entity/domain `toString()` representations.
- IDs, title, prompt, negative prompt, tag count, favorite, and timestamps are validated with bounded lengths.
- Tags are stored as JSON in the same encrypted database.
- Existing schema v6 is upgraded to v7 with an additive table and indexes; no existing rows are rewritten.

## UI

- Save current positive and negative prompts under a user-entered title.
- Browse presets scoped to the current conversation.
- Apply a preset to both prompt fields.
- Delete requires an explicit confirmation dialog.
- Prompt fields stay editable until a generation request is created, matching the current panel's state constraints.

## Validation

Robolectric tests cover conversation scoping, ordering, updates, deletion isolation, persistence round-trip, and prompt redaction. GitHub CI and live device testing are still required; no physical Android device or live ComfyUI server was exercised by this implementation report.
