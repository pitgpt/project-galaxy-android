"""Enroll a live owner or replay a retained REF-01 revocation during maintenance."""

import argparse
import sqlite3
from pathlib import Path

from ..config import read_lila_revocation_configuration, read_lila_storage_key
from .sqlite_store import SqliteLilaStore


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("enroll", "recover"))
    parser.add_argument("database", type=Path, help="Absolute path of the stopped service's existing Core database")
    parser.add_argument("owner", help="Authenticated owner ID for the installation")
    args = parser.parse_args(argv)
    try:
        key, _ = read_lila_storage_key()
        if key is None or not args.database.is_file():
            raise RuntimeError("REF-01 maintenance requires an existing Core database and its storage key")
        store = SqliteLilaStore(args.database, key, revocation_configuration=read_lila_revocation_configuration())
        authority = store.retained_revocation_authority(args.owner)
        if args.operation == "enroll":
            checkpoint = authority.enroll(
                store.build_revocation_enrollment(args.owner, authority.scope.installation_id),
                record_enrollment=store.record_revocation_enrollment,
            )
        else:
            checkpoint = authority.recover(lambda _, targets: store.project_retained_revocations(authority.scope, targets))
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        parser.exit(1, "REF-01 maintenance could not establish or reconcile the retained authority\n")
    print(f"REF-01 {args.operation} completed (sequence {checkpoint.sequence})")


if __name__ == "__main__":
    main()
