#!/usr/bin/env python3
"""
P1 Bundle Inspector — offline acceptance verification for Galaxy reflection bundles.
Validates a trusted manifest against a staging directory without unpacking or executing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


EXPECTED_NAMES = ("reflection-memory-source.zip", "reflection-memory-deps.zip")
EXPECTED_SCHEMA = 1
MAX_STREAM_CHUNK = 1024 * 1024  # 1 MiB streaming chunks


@dataclass(frozen=True)
class ManifestEntry:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class CheckResult:
    name: str
    code: int  # 0=ok, 2=mismatch, 3=missing/access
    detail: str


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Verify P1 offline bundle manifest vs staging dir")
    ap.add_argument("manifest", type=Path, help="Path to trusted manifest JSON")
    ap.add_argument("staging", type=Path, help="Path to staging directory")
    return ap.parse_args()


def load_manifest_strict(path: Path) -> dict[str, Any]:
    """Load JSON with strict duplicate-key rejection."""
    try:
        raw = path.read_bytes()
    except OSError as e:
        sys.exit(f'{{"error": "manifest_read_failed", "detail": "{e}"}}')

    class DupKeyDecoder(json.JSONDecoder):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(object_pairs_hook=self._reject_dupes, *args, **kwargs)

        @staticmethod
        def _reject_dupes(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            seen = set()
            for k, _ in pairs:
                if k in seen:
                    raise ValueError(f"duplicate JSON key: {k}")
                seen.add(k)
            return dict(pairs)

    try:
        return json.loads(raw.decode("utf-8"), cls=DupKeyDecoder)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as e:
        sys.exit(f'{{"error": "manifest_parse_failed", "detail": "{e}"}}')


def validate_manifest_structure(doc: dict[str, Any]) -> list[ManifestEntry]:
    """Validate schema, exact two entries, required fields, no extras."""
    if not isinstance(doc, dict):
        sys.exit('{"error": "manifest_not_object"}')

    if doc.get("schema") != EXPECTED_SCHEMA:
        sys.exit(f'{{"error": "schema_mismatch", "expected": {EXPECTED_SCHEMA}, "got": {doc.get("schema")}}}')

    entries_raw = doc.get("entries")
    if not isinstance(entries_raw, list) or len(entries_raw) != 2:
        sys.exit(f'{{"error": "entries_invalid", "expected_count": 2, "got": {len(entries_raw) if isinstance(entries_raw, list) else "not_list"}}}')

    seen_names = set()
    entries: list[ManifestEntry] = []

    for idx, e in enumerate(entries_raw):
        if not isinstance(e, dict):
            sys.exit(f'{{"error": "entry_not_object", "index": {idx}}}')

        allowed_keys = {"name", "size", "sha256"}
        extra = set(e.keys()) - allowed_keys
        if extra:
            sys.exit(f'{{"error": "entry_extra_fields", "index": {idx}, "extra": {sorted(extra)}}}')

        name = e.get("name")
        size = e.get("size")
        sha256 = e.get("sha256")

        if not isinstance(name, str) or name not in EXPECTED_NAMES:
            sys.exit(f'{{"error": "entry_name_invalid", "index": {idx}, "expected_one_of": {list(EXPECTED_NAMES)}}}')
        if name in seen_names:
            sys.exit(f'{{"error": "duplicate_entry_name", "name": "{name}"}}')
        seen_names.add(name)

        if not isinstance(size, int) or size < 0:
            sys.exit(f'{{"error": "entry_size_invalid", "index": {idx}, "got": {size}}}')

        if not isinstance(sha256, str) or len(sha256) != 64 or not all(c in "0123456789abcdef" for c in sha256):
            sys.exit(f'{{"error": "entry_sha256_invalid", "index": {idx}, "got": "{sha256}"}}')

        entries.append(ManifestEntry(name=name, size=size, sha256=sha256))

    if seen_names != set(EXPECTED_NAMES):
        sys.exit(f'{{"error": "missing_expected_names", "expected": {list(EXPECTED_NAMES)}, "got": {sorted(seen_names)}}}')

    return entries


def safe_join_staging(staging: Path, name: str) -> Path:
    """Resolve file path inside staging, rejecting traversal, absolute, symlinks."""
    # Reject any path manipulation in name
    if name != Path(name).name or os.path.isabs(name) or ".." in Path(name).parts:
        raise ValueError("path_traversal_attempt")

    target = (staging / name).resolve()
    staging_resolved = staging.resolve()

    # Ensure target stays within staging directory
    try:
        target.relative_to(staging_resolved)
    except ValueError:
        raise ValueError("path_escape_staging")

    # Reject symlinks at any level
    for part in target.parents:
        if part == staging_resolved:
            break
        if part.is_symlink():
            raise ValueError("symlink_in_path")
    if target.is_symlink():
        raise ValueError("target_is_symlink")

    return target


def compute_sha256_streaming(path: Path, expected_size: int) -> str:
    """Compute SHA-256 with streaming read, enforcing size limit."""
    h = hashlib.sha256()
    total = 0
    try:
        with path.open("rb") as f:
            while True:
                chunk = f.read(MAX_STREAM_CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > expected_size:
                    raise ValueError("size_exceeds_manifest")
                h.update(chunk)
    except OSError as e:
        raise ValueError(f"read_error: {e}")

    if total != expected_size:
        raise ValueError(f"size_mismatch: expected {expected_size}, got {total}")

    return h.hexdigest()


def verify_entry(staging: Path, entry: ManifestEntry) -> CheckResult:
    """Verify a single manifest entry against staging file."""
    try:
        file_path = safe_join_staging(staging, entry.name)
    except ValueError as e:
        return CheckResult(name=entry.name, code=3, detail=f"path_validation_failed: {e}")

    if not file_path.exists():
        return CheckResult(name=entry.name, code=3, detail="file_missing")
    if not file_path.is_file():
        return CheckResult(name=entry.name, code=3, detail="not_a_regular_file")

    try:
        actual_sha256 = compute_sha256_streaming(file_path, entry.size)
    except ValueError as e:
        return CheckResult(name=entry.name, code=2, detail=str(e))

    if actual_sha256 != entry.sha256:
        return CheckResult(name=entry.name, code=2, detail="sha256_mismatch")

    return CheckResult(name=entry.name, code=0, detail="ok")


def main() -> int:
    args = parse_args()

    doc = load_manifest_strict(args.manifest)
    entries = validate_manifest_structure(doc)

    results: list[CheckResult] = []
    for entry in entries:
        results.append(verify_entry(args.staging, entry))

    # Machine-readable JSON output
    output = {
        "schema": EXPECTED_SCHEMA,
        "results": [
            {"name": r.name, "code": r.code, "detail": r.detail}
            for r in results
        ],
        "summary": {
            "total": len(results),
            "passed": sum(1 for r in results if r.code == 0),
            "mismatch": sum(1 for r in results if r.code == 2),
            "missing_or_error": sum(1 for r in results if r.code == 3),
        },
    }

    json.dump(output, sys.stdout, separators=(",", ":"), ensure_ascii=False)
    sys.stdout.write("\n")

    # Exit code: 0 if all passed, 1 if any mismatch, 2 if any missing/error
    if any(r.code == 3 for r in results):
        return 2
    if any(r.code == 2 for r in results):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())