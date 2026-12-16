"""Verify an offline Lila SQLite snapshot or prepare a verified recovery copy."""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from ..config import read_lila_revocation_configuration, read_lila_storage_key
from .revocation_ledger import RevocationSnapshotBinding
from .sqlite_store import SqliteLilaStore


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="Absolute path of a standalone backup file")
    parser.add_argument("--restore-to", type=Path, help="Absolute path of a new recovery copy")
    parser.add_argument("--ref01-owner", help="Request lesson activation on the original enrolled installation")
    parser.add_argument(
        "--exclusions-from", type=Path, help="Absolute path of a newer database with owner memory exclusions"
    )
    args = parser.parse_args(argv)
    if args.exclusions_from is not None and args.restore_to is None:
        parser.error("--exclusions-from requires --restore-to")
    if args.ref01_owner is not None and args.restore_to is None:
        parser.error("--ref01-owner requires --restore-to")
    try:
        key, _ = read_lila_storage_key()
        if key is None:
            raise RuntimeError("Set the Lila storage key or its mounted secret file")
        configuration = read_lila_revocation_configuration() if args.ref01_owner is not None else None
        store = SqliteLilaStore(args.snapshot, key, revocation_configuration=configuration)
        if args.restore_to is None:
            version = store.verify_backup()
            result = "Lila backup verified"
        else:
            authority = None
            binding = None
            if args.ref01_owner is not None and configuration is not None:
                try:
                    authority = store.retained_revocation_authority(args.ref01_owner)
                    metadata = args.snapshot.with_name(args.snapshot.name + ".ref01.json")
                    binding = RevocationSnapshotBinding.model_validate_json(metadata.read_bytes())
                except (OSError, RuntimeError, ValueError):
                    pass
            version = store.stage_restore(
                args.restore_to, exclusions_from=args.exclusions_from, retained_authority=authority,
                authority_retained=authority is not None, snapshot_binding=binding, activate_lessons=binding is not None,
            )
            result = "Lila restore copy prepared"
    except FileExistsError:
        parser.exit(1, "Lila restore destination already exists or has SQLite sidecars\n")
    except (OSError, sqlite3.Error):
        parser.exit(1, "Could not access the Lila backup or recovery path\n")
    except (ValueError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
    print(f"{result} (schema {version})")


if __name__ == "__main__":
    main()
