"""Create a verified SQLite snapshot of an existing Lila database."""
from __future__ import annotations

import argparse
import os
import sqlite3
import tempfile
from pathlib import Path

from ..config import read_lila_revocation_configuration, read_lila_storage_key
from .sqlite_store import SqliteLilaStore


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Absolute path of the existing Lila database")
    parser.add_argument("snapshot", type=Path, help="Absolute path of a new backup file")
    parser.add_argument("--ref01-owner", help="Owner of a bound backup on the enrolled installation")
    args = parser.parse_args(argv)
    try:
        key, _ = read_lila_storage_key()
        if key is None:
            raise RuntimeError("Set the Lila storage key or its mounted secret file")
        if args.ref01_owner is None:
            version = SqliteLilaStore(args.database, key).backup_existing_to(args.snapshot)
        else:
            configuration = read_lila_revocation_configuration()
            store = SqliteLilaStore(args.database, key, revocation_configuration=configuration)
            authority = store.retained_revocation_authority(args.ref01_owner)
            metadata = args.snapshot.with_name(args.snapshot.name + ".ref01.json")
            if os.path.lexists(metadata):
                raise FileExistsError(metadata)
            binding = store.backup_with_revocation_binding(args.snapshot, authority, authority_retained=True)
            fd, name = tempfile.mkstemp(prefix=f".{metadata.name}.", suffix=".tmp", dir=metadata.parent)
            temporary = Path(name)
            try:
                with os.fdopen(fd, "wb") as target:
                    target.write(binding.model_dump_json().encode("utf-8"))
                    target.flush()
                    os.fsync(target.fileno())
                os.link(temporary, metadata)
            finally:
                temporary.unlink(missing_ok=True)
            version = SqliteLilaStore(args.snapshot, key).verify_backup()
    except FileExistsError:
        parser.exit(1, "Lila backup destination already exists or has SQLite sidecars\n")
    except (OSError, sqlite3.Error):
        parser.exit(1, "Could not access the Lila database or backup path\n")
    except (ValueError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Lila backup created (schema {version})")


if __name__ == "__main__":
    main()
