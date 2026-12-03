from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _models_from_payload(payload: object) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items: object | None = None
        for key in ("models", "data", "items"):
            if key in payload:
                items = payload[key]
                break
        if isinstance(items, dict):
            for key in ("models", "data", "items"):
                if key in items:
                    items = items[key]
                    break
    else:
        raise ValueError("LM Studio model listing must be a JSON array or object")

    if not isinstance(items, list):
        raise ValueError("LM Studio model listing does not contain a model array")
    return [item for item in items if isinstance(item, dict)]


def _normalize_path(value: object) -> str:
    if not isinstance(value, str):
        return ""
    normalized = value.strip().replace("\\", "/")
    while "//" in normalized:
        normalized = normalized.replace("//", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.lstrip("/")


def _matches_import_path(identity: str, expected: str) -> bool:
    # LM Studio's documented listing preserves the Hub path but normalizes
    # GGUF filenames to lowercase model keys on some llmster builds. Compare
    # path identity case-insensitively while still requiring the full path;
    # short aliases remain insufficient and duplicate matches fail closed.
    candidate = identity.casefold()
    target = expected.casefold()
    return candidate == target or candidate.endswith("/" + target)


def resolve_model_key(payload: object, expected_path: str) -> str:
    """Resolve one downloaded LLM by its exact repository-relative model path."""
    expected = _normalize_path(expected_path)
    if not expected or expected.startswith("../"):
        raise ValueError("expected model path must be a non-empty relative path")

    matches: list[str] = []
    for item in _models_from_payload(payload):
        model_type = item.get("type")
        if model_type is not None and str(model_type).casefold() not in {
            "llm",
            "language_model",
        }:
            continue
        if item.get("isEmbedding") is True or item.get("is_embedding") is True:
            continue

        identity_values = (
            item.get("path"),
            item.get("modelKey"),
            item.get("model_key"),
            item.get("key"),
            item.get("id"),
        )
        identities = tuple(_normalize_path(value) for value in identity_values)
        if not any(_matches_import_path(identity, expected) for identity in identities):
            continue

        model_key = item.get("modelKey") or item.get("model_key") or item.get("key")
        if not isinstance(model_key, str) or not model_key.strip():
            raise ValueError("matching LM Studio LLM has no model key")
        matches.append(model_key.strip())

    if len(matches) != 1:
        raise ValueError(
            f"expected exactly one local LLM at {expected!r}; found {len(matches)}"
        )
    return matches[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Resolve a downloaded LM Studio model key from lms ls --json."
    )
    parser.add_argument("listing_file", type=Path)
    parser.add_argument("expected_path")
    args = parser.parse_args(argv)

    try:
        payload = json.loads(args.listing_file.read_text(encoding="utf-8"))
        model_key = resolve_model_key(payload, args.expected_path)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        parser.exit(2, f"Unable to resolve the imported LM Studio model: {exc}\\n")

    print(model_key)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
