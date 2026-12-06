"""Verify an offline Lila SQLite snapshot under the current account."""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from ..config import read_lila_storage_key
from .sqlite_store import SqliteLilaStore


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="Absolute path of a standalone backup file")
    args = parser.parse_args(argv)
    try:
        key, _ = read_lila_storage_key()
        if key is None:
            raise RuntimeError("Set the Lila storage key or its mounted secret file")
        version = SqliteLilaStore(args.snapshot, key).verify_backup()
    except (OSError, sqlite3.Error):
        parser.exit(1, "Could not read the Lila backup file\n")
    except (ValueError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Lila backup verified (schema {version})")


if __name__ == "__main__":
    main()
