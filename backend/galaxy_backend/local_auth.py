"""Offline owner authentication using administrator-issued bearer tokens."""

import argparse
from contextlib import closing, contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time
from uuid import uuid4

from fastapi import HTTPException

from .lila_core.sqlite_store import _check_private_directory, _has_sqlite_sidecars


_TOKEN = re.compile(r"lila_[A-Za-z0-9_-]{43}")


class LocalTokenStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not self.path.is_absolute() or self.path.name in {"", ".."}:
            raise ValueError("Local authentication database must be an absolute file path")

    @contextmanager
    def _connect(self, *, write: bool = False):
        _check_private_directory(self.path.parent)
        info = self.path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise RuntimeError("Local authentication database must be a private regular file")
        _check_private_directory(self.path)
        mode = "rw" if write else "ro"
        with closing(sqlite3.connect(self.path.as_uri() + f"?mode={mode}", uri=True)) as connection:
            yield connection

    def verify_ready(self) -> None:
        with self._connect() as connection:
            connection.execute("SELECT id, digest, owner, expires_at FROM local_tokens LIMIT 0")

    def issue(self, owner: str, *, ttl_seconds: int, new_database: bool = False) -> tuple[str, str]:
        if not owner or owner != owner.strip() or len(owner) > 128:
            raise ValueError("Owner must be a non-empty identifier of up to 128 characters")
        if not 1 <= ttl_seconds <= 31 * 86400:
            raise ValueError("Token lifetime must be between 1 second and 31 days")
        _check_private_directory(self.path.parent)
        if new_database and _has_sqlite_sidecars(self.path):
            raise FileExistsError("New local authentication database has existing SQLite sidecars")
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if new_database:
                raise
        else:
            os.close(descriptor)
        token_id = uuid4().hex
        token = "lila_" + secrets.token_urlsafe(32)
        digest = sha256(token.encode("ascii")).digest()
        with self._connect(write=True) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS local_tokens ("
                "id TEXT PRIMARY KEY, digest BLOB NOT NULL UNIQUE, "
                "owner TEXT NOT NULL, expires_at INTEGER NOT NULL)"
            )
            connection.execute(
                "INSERT INTO local_tokens VALUES (?, ?, ?, ?)",
                (token_id, digest, owner, int(time.time()) + ttl_seconds),
            )
        return token_id, token

    def revoke(self, token_id: str) -> bool:
        with self._connect(write=True) as connection, connection:
            return connection.execute("DELETE FROM local_tokens WHERE id = ?", (token_id,)).rowcount == 1

    def authenticate(self, token: str) -> str:
        if _TOKEN.fullmatch(token):
            try:
                with self._connect() as connection:
                    row = connection.execute(
                        "SELECT owner FROM local_tokens WHERE digest = ? AND expires_at > ?",
                        (sha256(token.encode("ascii")).digest(), time.time()),
                    ).fetchone()
            except (OSError, RuntimeError, sqlite3.Error):
                raise HTTPException(503, "Local authentication temporarily unavailable") from None
            if row:
                return row[0]
        raise HTTPException(401, "Invalid or expired access token", headers={"WWW-Authenticate": "Bearer"})


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    issue = commands.add_parser("issue")
    issue.add_argument("--owner", required=True)
    issue.add_argument("--token-file", type=Path, required=True)
    issue.add_argument("--ttl-seconds", type=int, default=86400)
    issue.add_argument("--new-database", action="store_true", help="Require a new database for recovery")
    revoke = commands.add_parser("revoke")
    revoke.add_argument("token_id")
    args = parser.parse_args(argv)
    try:
        store = LocalTokenStore(args.database)
        if args.command == "revoke":
            if not store.revoke(args.token_id):
                parser.exit(1, "Local token ID not found\n")
            return
        if not args.token_file.is_absolute() or args.token_file.resolve() == store.path.resolve():
            raise ValueError("Token file must be an absolute path distinct from the authentication database")
        _check_private_directory(args.token_file.parent)
        descriptor = os.open(args.token_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        token_id = None
        try:
            with os.fdopen(descriptor, "w", encoding="ascii") as output:
                _check_private_directory(args.token_file)
                token_id, token = store.issue(
                    args.owner, ttl_seconds=args.ttl_seconds, new_database=args.new_database,
                )
                output.write(token + "\n")
        except (OSError, ValueError, RuntimeError, sqlite3.Error):
            if token_id is not None:
                store.revoke(token_id)
            args.token_file.unlink(missing_ok=True)
            raise
        print(token_id)
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        parser.exit(1, "Local token operation failed. Check the private paths and arguments.\n")


if __name__ == "__main__":
    main()
