"""Create a verified SQLite snapshot of an existing Lila database."""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from ..config import read_lila_storage_key
from .sqlite_store import SqliteLilaStore


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Absolute path of the existing Lila database")
    parser.add_argument("snapshot", type=Path, help="Absolute path of a new backup file")
    args = parser.parse_args(argv)
    try:
        key, _ = read_lila_storage_key()
        if key is None:
            raise RuntimeError("Set the Lila storage key or its mounted secret file")
        version = SqliteLilaStore(args.database, key).backup_existing_to(args.snapshot)
    except FileExistsError:
        parser.exit(1, "Lila backup destination already exists or has SQLite sidecars\n")
    except (OSError, sqlite3.Error):
        parser.exit(1, "Could not access the Lila database or backup path\n")
    except (ValueError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Lila backup created (schema {version})")


if __name__ == "__main__":
    main()
