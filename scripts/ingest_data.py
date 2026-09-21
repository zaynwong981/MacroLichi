#!/usr/bin/env python3
"""Collect public/provider evidence without an LLM call; output only safe counts."""
import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from macro import core, governance, sources
from macro.service import Service


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--collect', action='store_true', help='Perform a real bounded collection')
    p.add_argument('--export', action='store_true', help='Export local tables to JSONL plus portable SQL')
    args = p.parse_args()
    root = Path(__file__).resolve().parents[1]
    db = root / 'data/macro.sqlite3'
    backup = root / 'data/backups' / ('pre-v0.3-' + core.now().replace(':', '-') + '.sqlite3')
    backup.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(backup.parent, 0o700)
    if db.exists():
        with sqlite3.connect(db) as source, sqlite3.connect(backup) as dest:
            source.backup(dest)
        os.chmod(backup, 0o600)
    service = Service(root)
    governance.close_stale_runs(service.store)
    governance.normalize_events(service.store, [e for versions in service.store.events().values() for e in versions])
    if args.collect:
        capture = governance.Capture(service.store)
        try:
            events, prices, fx, statuses = sources.collect(service.store.get('profile')['assets'], lambda msg: print(msg, flush=True), capture=capture)
            capture.ingest(events, prices, fx, statuses)
            service.remember_snapshot('source_status', statuses, core.now())
            if fx:
                service.remember_snapshot('fx', fx, fx['fetched_at'])
        except Exception as error:
            capture.fail(type(error).__name__)
            raise
    report = governance.profile(service.store)
    output = root / 'data/governance/latest-profile.json'
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    os.chmod(output, 0o600)
    if args.export:
        directory = root / 'data/exports' / core.now().replace(':', '-')
        directory.mkdir(parents=True)
        os.chmod(directory, 0o700)
        import hashlib
        manifest = {'schema_version':3,'created_at':core.now(),'files':{}}
        with service.store.connect() as c:
            tables = ['events','event_records','prices','fx_observations','ingest_runs','raw_responses','raw_rows','lineage','quality_issues','backfill_jobs','backfill_chunks']
            for table in tables:
                file = directory / (table + '.jsonl')
                with file.open('w') as handle:
                    for row in c.execute('SELECT * FROM '+table):
                        handle.write(json.dumps(dict(row), ensure_ascii=False)+'\n')
                os.chmod(file, 0o600)
                manifest['files'][file.name] = hashlib.sha256(file.read_bytes()).hexdigest()
            file = directory / 'database.sql'
            file.write_text('\n'.join(c.iterdump()))
            os.chmod(file, 0o600)
            manifest['files'][file.name] = hashlib.sha256(file.read_bytes()).hexdigest()
        (directory/'manifest.json').write_text(json.dumps(manifest,indent=2))
        print('Local export:', directory)
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
