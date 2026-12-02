#!/usr/bin/env python3
from pathlib import Path
import runpy
import tempfile
import unittest

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
VERIFIER = runpy.run_path(str(REPOSITORY_ROOT / "scripts/verify-android-backup-manifest.py"))
validate_manifest = VERIFIER["validate_manifest"]


class VerifyAndroidBackupManifestTest(unittest.TestCase):
    def write_manifest(self, directory: str, attributes: str) -> Path:
        path = Path(directory) / "AndroidManifest.xml"
        path.write_text(
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
            f'<application {attributes} />'
            '</manifest>',
            encoding="utf-8",
        )
        return path

    def test_accepts_all_required_merged_manifest_attributes(self) -> None:
        attributes = (
            'android:allowBackup="true" '
            'android:fullBackupContent="@xml/backup_rules" '
            'android:dataExtractionRules="@xml/data_extraction_rules"'
        )
        with tempfile.TemporaryDirectory() as directory:
            validate_manifest(self.write_manifest(directory, attributes))

    def test_rejects_missing_legacy_backup_rules(self) -> None:
        attributes = (
            'android:allowBackup="true" '
            'android:dataExtractionRules="@xml/data_extraction_rules"'
        )
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "fullBackupContent"):
                validate_manifest(self.write_manifest(directory, attributes))

    def test_rejects_missing_device_transfer_rules(self) -> None:
        attributes = (
            'android:allowBackup="true" '
            'android:fullBackupContent="@xml/backup_rules"'
        )
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "dataExtractionRules"):
                validate_manifest(self.write_manifest(directory, attributes))

    def test_rejects_backup_enabled_without_device_only_policy(self) -> None:
        attributes = (
            'android:allowBackup="false" '
            'android:fullBackupContent="@xml/backup_rules" '
            'android:dataExtractionRules="@xml/data_extraction_rules"'
        )
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "allowBackup"):
                validate_manifest(self.write_manifest(directory, attributes))


if __name__ == "__main__":
    unittest.main(verbosity=2)
