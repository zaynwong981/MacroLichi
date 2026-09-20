#!/usr/bin/env python3
"""Read-only quality audit for the approved historical backfill."""

import gzip
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from macro import backfill, core
from macro.store import Store


def scalar(connection, sql, params=()):
    return connection.execute(sql, params).fetchone()[0]


def main():
    root = Path(__file__).resolve().parents[1]
    store = Store(root)
    with store.connect() as connection:
        job = connection.execute("SELECT id,status,scope_code,scope_json,summary FROM backfill_jobs ORDER BY created_at DESC LIMIT 1").fetchone()
        if not job:
            raise SystemExit("No backfill job")
        job_id = job["id"]
        chunk_summary = backfill.job_summary(store, job_id)
        corpus = [dict(row) for row in connection.execute("""SELECT source_name,count(*) AS versions,count(DISTINCT event_id) AS ids,min(event_date) AS first,max(event_date) AS last FROM event_records WHERE source_name IN ('中国人民银行','Tushare · npr','Tushare · news','Tushare · major_news','Federal Reserve','国家统计局','BEA') GROUP BY source_name ORDER BY source_name""")]
        prices = [dict(row) for row in connection.execute("""SELECT asset_id,source_name,adjustment,count(*) AS trading_days,min(date) AS first,max(date) AS last FROM price_facts WHERE asset_id IN ('600036.SH','300750.SZ','00700.HK','09988.HK','BABA','PDD') AND date>='2020-01-01' GROUP BY asset_id,source_name,adjustment ORDER BY asset_id,source_name,adjustment""")]
        price_assets = [dict(row) for row in connection.execute("""SELECT asset_id,count(DISTINCT date) AS trading_days,min(date) AS first,max(date) AS last FROM price_facts WHERE asset_id IN ('600036.SH','300750.SZ','00700.HK','09988.HK','BABA','PDD') AND date>='2020-01-01' GROUP BY asset_id ORDER BY asset_id""")]
        duplicate_price_facts = scalar(connection, """SELECT count(*) FROM (SELECT asset_id,date,source_name,adjustment,count(*) n FROM price_facts GROUP BY asset_id,date,source_name,adjustment HAVING n>1)""")
        raw_rows = dict(connection.execute("SELECT count(*) AS rows,sum(entity_id IS NOT NULL) AS linked_rows,count(DISTINCT response_id) AS responses FROM raw_rows").fetchone())
        request_meta_secret_hits = scalar(connection, "SELECT count(*) FROM raw_responses WHERE lower(request_meta) LIKE '%token%' OR lower(request_meta) LIKE '%authorization%' OR lower(request_meta) LIKE '%api_key%'")
        hash_mismatches = 0
        for row in connection.execute("SELECT sha256,gzip_body FROM raw_objects"):
            if hashlib.sha256(gzip.decompress(row["gzip_body"])).hexdigest() != row["sha256"]:
                hash_mismatches += 1
        integrity = scalar(connection, "PRAGMA integrity_check")
        foreign_keys = len(connection.execute("PRAGMA foreign_key_check").fetchall())
        database_bytes = store.path.stat().st_size
    result = {
        "at": core.now(),
        "job_id": job_id,
        "scope_code": job["scope_code"],
        "job_status": job["status"],
        "scope": json.loads(job["scope_json"]),
        "chunks": chunk_summary,
        "event_coverage": corpus,
        "price_coverage": prices,
        "price_asset_coverage": price_assets,
        "quality": {
            "integrity_check": integrity,
            "foreign_key_issues": foreign_keys,
            "raw_hash_mismatches": hash_mismatches,
            "request_meta_secret_hits": request_meta_secret_hits,
            "duplicate_price_fact_grains": duplicate_price_facts,
            "raw_row_lineage": raw_rows,
        },
        "database_bytes": database_bytes,
    }
    output = root / "data" / "governance" / "latest-backfill-audit.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    os.chmod(output, 0o600)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
