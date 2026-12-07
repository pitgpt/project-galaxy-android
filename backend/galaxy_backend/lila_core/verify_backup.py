"""Verify an offline Lila SQLite snapshot or prepare a verified recovery copy."""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from ..config import read_lila_storage_key
from .sqlite_store import SqliteLilaStore


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="Absolute path of a standalone backup file")
    parser.add_argument("--restore-to", type=Path, help="Absolute path of a new recovery copy")
    parser.add_argument(
        "--exclusions-from", type=Path, help="Absolute path of a newer database with owner memory exclusions"
    )
    args = parser.parse_args(argv)
    if args.exclusions_from is not None and args.restore_to is None:
        parser.error("--exclusions-from requires --restore-to")
    try:
        key, _ = read_lila_storage_key()
        if key is None:
            raise RuntimeError("Set the Lila storage key or its mounted secret file")
        store = SqliteLilaStore(args.snapshot, key)
        if args.restore_to is None:
            version = store.verify_backup()
            result = "Lila backup verified"
        else:
            version = store.stage_restore(args.restore_to, exclusions_from=args.exclusions_from)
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
