#!/usr/bin/env python3
"""Purge removed-source data and out-of-range prices from active and backup databases."""

import argparse
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from macro import boundaries, core, governance
from macro.store import Store


def clean_database(path, vacuum=False):
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        removed = boundaries.cleanup_connection(connection)
    if vacuum:
        with sqlite3.connect(path) as connection:
            connection.execute("PRAGMA secure_delete=ON")
            connection.execute("VACUUM")
    with sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        audit = boundaries.boundary_audit(connection)
    return {"path": str(path), "removed": removed, "audit": audit}


def remove_stale_sidecars(data_dir):
    removed = []
    exports = data_dir / "exports"
    if exports.exists():
        for child in list(exports.iterdir()):
            files = [child] if child.is_file() else [p for p in child.rglob("*") if p.is_file()]
            if any(boundaries.REMOVED_SOURCE.encode() in p.read_bytes().lower() for p in files):
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
                removed.append(str(child.relative_to(data_dir)))
    for path in list(data_dir.glob("*.json")):
        if boundaries.REMOVED_SOURCE.encode() in path.read_bytes().lower():
            path.unlink()
            removed.append(str(path.relative_to(data_dir)))
    return sorted(removed)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--include-backups", action="store_true")
    parser.add_argument("--vacuum", action="store_true")
    parser.add_argument("--remove-sidecars", action="store_true")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    data_dir = root / "data"
    # Apply schema 3 to the active database before using the timeout fields.
    store = Store(root)
    stale_runs_closed = governance.close_stale_runs(store)
    paths = [store.path]
    if args.include_backups:
        paths.extend(sorted((data_dir / "backups").glob("*.sqlite3")))
    results = [clean_database(path, vacuum=args.vacuum) for path in paths]
    sidecars = remove_stale_sidecars(data_dir) if args.remove_sidecars else []

    backup = data_dir / "backups" / (
        "post-boundary-cleanup-" + core.now().replace(":", "-") + ".sqlite3"
    )
    backup.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(store.path) as source, sqlite3.connect(backup) as target:
        source.backup(target)
    os.chmod(backup, 0o600)
    results.append(clean_database(backup, vacuum=False))

    output = data_dir / "governance" / "latest-boundary-cleanup.json"
    payload = {
        "at": core.now(),
        "stale_runs_closed": stale_runs_closed,
        "databases": results,
        "removed_sidecars": sidecars,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2))
    os.chmod(output, 0o600)
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
