"""The only SQLite opener. File lifetime is separate from per-page transactions."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from typing import Iterator, Literal


@contextmanager
def connection(path, *, mode: Literal["ro", "rw", "rwc"], timeout=5) -> Iterator[sqlite3.Connection]:
    """Close on every exit. Archive writers commit each receipt with an inner 'with db'."""
    if mode not in {"ro", "rw", "rwc"}:
        raise ValueError("SQLite mode must be ro, rw or rwc")
    uri = Path(path).resolve().as_uri() + "?mode=" + mode
    with closing(sqlite3.connect(uri, uri=True, timeout=timeout)) as db:
        db.row_factory = sqlite3.Row
        yield db


@contextmanager
def transaction(path, *, query_only=False) -> Iterator[sqlite3.Connection]:
    # Match the live writer's mode on macOS to avoid SQLITE_IOERR_LOCK.
    # Opening an existing database with rw cannot create a missing file.
    with connection(path, mode="rw" if query_only else "rwc", timeout=15) as db, db:
        if query_only:
            db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA foreign_keys=ON")
        yield db


def backup(source, destination):
    with connection(source, mode="ro") as src, connection(destination, mode="rwc") as dst:
        src.backup(dst)
