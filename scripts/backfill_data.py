#!/usr/bin/env python3
"""Plan, run, resume and inspect the approved historical backfill. No LLM calls."""

import argparse
import json
import os
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from macro import backfill, core
from macro.store import Store


def backup_database(root, job_id):
    source_path = root / "data" / "macro.sqlite3"
    destination = root / "data" / "backups" / f"pre-backfill-{job_id}.sqlite3"
    destination.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(destination.parent, 0o700)
    if source_path.exists() and not destination.exists():
        with sqlite3.connect(source_path) as source, sqlite3.connect(destination) as target:
            source.backup(target)
        os.chmod(destination, 0o600)
    return destination


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", action="store_true", help="Execute or resume incomplete chunks")
    parser.add_argument("--max-chunks", type=int, help="Stop after this many claimed chunks")
    parser.add_argument("--sources", help="Comma-separated: official,pboc,npr,news,major_news,price")
    parser.add_argument("--delay", type=float, default=0.35, help="Seconds between provider chunks")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    if args.run:
        planned_id = "bf-" + core.digest(backfill.approved_scope(date.today() + timedelta(days=1)))
        backup_database(root, planned_id)
    store = Store(root)
    job_id = backfill.ensure_job(store)
    if args.run:
        filters = set(args.sources.split(",")) if args.sources else None
        try:
            status, summary = backfill.run_job(
                store,
                job_id,
                max_chunks=args.max_chunks,
                source_filter=filters,
                delay=max(0, args.delay),
                progress=lambda message: print(message, flush=True),
            )
        except backfill.BackfillHalt as error:
            status, summary = backfill.finalize_job(store, job_id)
            summary["halted"] = str(error)
        except KeyboardInterrupt:
            backfill.recover_stale_chunks(store, job_id, stale_seconds=0)
            status, summary = backfill.finalize_job(store, job_id)
            summary["halted"] = "interrupted; running chunk returned to pending"
    else:
        status, summary = backfill.finalize_job(store, job_id)

    output = root / "data" / "governance" / "latest-backfill.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    os.chmod(output, 0o600)
    print(json.dumps({"job_id": job_id, "status": status, **summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
