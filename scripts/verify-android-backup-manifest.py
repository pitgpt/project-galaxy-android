#!/usr/bin/env python3
"""Verify backup-policy attributes in the Android Gradle merged manifest."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ANDROID_NS = "{http://schemas.android.com/apk/res/android}"
EXPECTED_APPLICATION_ATTRIBUTES = {
    "allowBackup": "true",
    "fullBackupContent": "@xml/backup_rules",
    "dataExtractionRules": "@xml/data_extraction_rules",
}


def validate_manifest(manifest_path: Path) -> None:
    try:
        root = ET.parse(manifest_path).getroot()
    except (OSError, ET.ParseError) as exc:
        raise ValueError(f"Cannot parse merged Android manifest: {manifest_path}") from exc

    application = root.find("application")
    if application is None:
        raise ValueError("Merged Android manifest has no application element")

    for attribute, expected in EXPECTED_APPLICATION_ATTRIBUTES.items():
        actual = application.get(f"{ANDROID_NS}{attribute}")
        if actual != expected:
            raise ValueError(
                f"Expected android:{attribute}={expected!r} in merged manifest; got {actual!r}"
            )


def find_merged_manifest(repository_root: Path) -> Path:
    candidate_roots = (
        repository_root / "app/build/intermediates/merged_manifests/debug",
        repository_root / "app/build/intermediates/merged_manifest/debug",
    )
    for candidate_root in candidate_roots:
        if not candidate_root.is_dir():
            continue
        candidates = sorted(candidate_root.rglob("AndroidManifest.xml"))
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            raise ValueError(
                f"Expected one debug merged manifest under {candidate_root}; found {len(candidates)}"
            )
    raise FileNotFoundError(
        "Debug merged AndroidManifest.xml was not found under app/build/intermediates"
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, help="Verify an explicit merged-manifest file")
    arguments = parser.parse_args()

    repository_root = Path(__file__).resolve().parents[1]
    manifest_path = arguments.manifest or find_merged_manifest(repository_root)
    validate_manifest(manifest_path)
    print(f"Merged Android backup manifest verified: {manifest_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (FileNotFoundError, ValueError) as exc:
        print(f"Backup manifest verification failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
