"""Checkpointed first-phase historical backfill for the approved F1/O2/P2/N2/M2/A2 scope."""

import json
import time
from datetime import date, datetime, timedelta

from . import core, governance, sources
from .sample import PROFILE


SCOPE_CODE = "F1+O2+P2+N2+M2+A2"
START_2020 = date(2020, 1, 1)
START_2024 = date(2024, 1, 1)
ASSETS = [
    asset
    for asset in PROFILE["assets"]
    if asset["id"] in {"600036.SH", "300750.SZ", "00700.HK", "09988.HK", "BABA", "PDD"}
]
FATAL_MARKERS = ("权限不足", "请求额度不足", "未配置 Tushare", "密钥")


class BackfillHalt(RuntimeError):
    """A provider condition where progress must be preserved for a later run."""


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def month_windows(start, end):
    cursor = start
    while cursor < end:
        following = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
        stop = min(following, end)
        yield cursor, stop
        cursor = stop


def day_windows(start, end):
    cursor = start
    while cursor < end:
        stop = min(cursor + timedelta(days=1), end)
        yield cursor, stop
        cursor = stop


def year_windows(start, end):
    cursor = start
    while cursor < end:
        stop = min(date(cursor.year + 1, 1, 1), end)
        yield cursor, stop
        cursor = stop


def approved_scope(end_date):
    return {
        "scope_code": SCOPE_CODE,
        "official_calendars": "current_site_response",
        "pboc": [START_2020.isoformat(), end_date.isoformat()],
        "npr": [START_2020.isoformat(), end_date.isoformat()],
        "news": [START_2024.isoformat(), end_date.isoformat()],
        "prices": [START_2020.isoformat(), end_date.isoformat()],
        "assets": [asset["id"] for asset in ASSETS],
        "end_semantics": "exclusive",
    }


def _insert_chunk(connection, job_id, source, target, start, end, meta=None):
    connection.execute(
        """INSERT OR IGNORE INTO backfill_chunks
        (job_id,source,target,start_date,end_date,status,request_meta)
        VALUES (?,?,?,?,?,'pending',?)""",
        (
            job_id,
            source,
            target,
            _iso(start),
            _iso(end),
            json.dumps(meta or {}, ensure_ascii=False, sort_keys=True),
        ),
    )


def ensure_job(store, end_date=None):
    if end_date is None:
        with store.connect() as connection:
            existing = connection.execute(
                "SELECT id FROM backfill_jobs WHERE scope_code=? ORDER BY created_at DESC LIMIT 1",
                (SCOPE_CODE,),
            ).fetchone()
        if existing:
            recover_stale_chunks(store, existing["id"])
            return existing["id"]
    # Windows are half-open. Tomorrow includes all observations dated today.
    end_date = end_date or (date.today() + timedelta(days=1))
    scope = approved_scope(end_date)
    job_id = "bf-" + core.digest(scope)
    at = core.now()
    with store.connect() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO backfill_jobs VALUES (?,?,?,?,?,?,NULL)",
            (job_id, SCOPE_CODE, json.dumps(scope, ensure_ascii=False), "pending", at, at),
        )
        for target in ("fed", "nbs", "bea"):
            _insert_chunk(connection, job_id, "official", target, "site", "current")
        _insert_chunk(connection, job_id, "pboc", "1", START_2020, end_date, {"page": 1})
        for start, stop in month_windows(START_2020, end_date):
            _insert_chunk(connection, job_id, "npr", "all", start, stop)
        for api in ("news", "major_news"):
            for start, stop in day_windows(START_2024, end_date):
                _insert_chunk(connection, job_id, api, "all", start, stop)
        for asset in ASSETS:
            for start, stop in year_windows(START_2020, end_date):
                _insert_chunk(
                    connection,
                    job_id,
                    "price",
                    asset["id"],
                    start,
                    stop,
                    {"market": asset["market"]},
                )
        connection.execute(
            "UPDATE backfill_jobs SET status='running',updated_at=? WHERE id=? AND status='pending'",
            (core.now(), job_id),
        )
    recover_stale_chunks(store, job_id)
    return job_id


def recover_stale_chunks(store, job_id, stale_seconds=3600):
    cutoff = core.dt(core.now()) - timedelta(seconds=stale_seconds)
    with store.connect() as connection:
        rows = connection.execute(
            "SELECT source,target,start_date,end_date,started_at FROM backfill_chunks WHERE job_id=? AND status='running'",
            (job_id,),
        ).fetchall()
        for row in rows:
            if not row["started_at"] or core.dt(row["started_at"]) < cutoff:
                connection.execute(
                    """UPDATE backfill_chunks SET status='pending',error='recovered_stale_running'
                    WHERE job_id=? AND source=? AND target=? AND start_date=? AND end_date=?""",
                    (job_id, row["source"], row["target"], row["start_date"], row["end_date"]),
                )
    governance.close_stale_runs(store, stale_seconds=stale_seconds)


def _claim_next(store, job_id, source_filter=None):
    with store.connect() as connection:
        query = "SELECT * FROM backfill_chunks WHERE job_id=? AND status IN ('pending','failed')"
        params = [job_id]
        if source_filter:
            query += " AND source IN (" + ",".join("?" for _ in source_filter) + ")"
            params.extend(source_filter)
        query += " AND attempts < 4 ORDER BY CASE source WHEN 'official' THEN 0 WHEN 'pboc' THEN 1 WHEN 'npr' THEN 2 WHEN 'news' THEN 3 WHEN 'major_news' THEN 4 ELSE 5 END,start_date,target LIMIT 1"
        row = connection.execute(query, params).fetchone()
        if not row:
            return None
        key = (job_id, row["source"], row["target"], row["start_date"], row["end_date"])
        connection.execute(
            """UPDATE backfill_chunks SET status='running',attempts=attempts+1,
            started_at=?,completed_at=NULL,error=NULL
            WHERE job_id=? AND source=? AND target=? AND start_date=? AND end_date=?""",
            (core.now(), *key),
        )
        return dict(row)


def _set_capture(capture, source_name):
    sources._CAPTURE.capture = capture
    sources._CAPTURE.source = source_name
    sources._CAPTURE.last_raw_response_id = None


def _clear_capture():
    sources._CAPTURE.capture = None
    sources._CAPTURE.last_raw_response_id = None


def _asset(asset_id):
    return next(asset for asset in ASSETS if asset["id"] == asset_id)


def _run_source(store, chunk):
    source = chunk["source"]
    target = chunk["target"]
    capture = governance.Capture(store)
    source_name = (
        {"fed": "Fed 日历", "nbs": "国家统计局日历", "bea": "BEA 日历"}[target]
        if source == "official"
        else {
            "pboc": "央行公告",
            "npr": "Tushare npr",
            "news": "Tushare news",
            "major_news": "Tushare major_news",
            "price": "行情 " + target,
        }[source]
    )
    _set_capture(capture, source_name)
    try:
        raw_rows = 0
        standard_rows = 0
        distinct_rows = 0
        if source == "official":
            function = {"fed": sources.fed_events, "nbs": sources.nbs_events, "bea": sources.bea_events}[target]
            events = function()
            standard_rows = distinct_rows = len({event["id"] for event in events})
            raw_rows = len(events)
            capture.ingest(events, [], None, [{"name": source_name, "status": "ok", "count": len(events), "detail": "current site response"}])
        elif source == "pboc":
            page_number = int(target)
            entries, total_pages = sources.pboc_page_entries(page_number)
            start = date.fromisoformat(chunk["start_date"])
            end = date.fromisoformat(chunk["end_date"])
            selected = [entry for entry in entries if entry.get("list_date") and start <= date.fromisoformat(entry["list_date"]) < end]
            events = [sources.pboc_detail_event(entry) for entry in selected]
            raw_rows = len(entries)
            standard_rows = distinct_rows = len({event["id"] for event in events})
            capture.ingest(events, [], None, [{"name": source_name, "status": "ok", "count": len(events), "detail": f"page {page_number}/{total_pages}"}])
            oldest = min((entry["list_date"] for entry in entries if entry.get("list_date")), default="9999-12-31")
            if page_number < total_pages and oldest >= chunk["start_date"]:
                with store.connect() as connection:
                    _insert_chunk(connection, chunk["job_id"], "pboc", str(page_number + 1), start, end, {"page": page_number + 1})
        elif source in {"npr", "news", "major_news"}:
            start = datetime.fromisoformat(chunk["start_date"])
            end = datetime.fromisoformat(chunk["end_date"])
            # Provider endpoints are inclusive; subtract one second to keep planned windows disjoint.
            events, stats = sources.corpus_events(source, start, end - timedelta(seconds=1), return_stats=True)
            raw_rows = stats["raw_rows"]
            standard_rows = len(events)
            distinct_rows = len({event["id"] for event in events})
            capture.ingest(events, [], None, [{"name": source_name, "status": "ok", "count": len(events), "detail": "half-open historical window"}])
        elif source == "price":
            start = date.fromisoformat(chunk["start_date"])
            end = date.fromisoformat(chunk["end_date"])
            prices = sources.market_data(_asset(target), start, end - timedelta(days=1))
            raw_rows = len(prices)
            standard_rows = len(prices)
            distinct_rows = len({(row["asset_id"], row["date"], row["source_name"], row["adjustment"]) for row in prices})
            capture.ingest([], prices, None, [{"name": source_name, "status": "ok", "count": len(prices), "detail": prices[0].get("source_name", "") if prices else "empty"}])
        return raw_rows, standard_rows, distinct_rows
    except Exception:
        capture.fail("BackfillChunkError")
        raise
    finally:
        _clear_capture()


def _split_chunk(store, chunk, reason, observed_rows=0):
    if chunk["source"] not in {"npr", "news", "major_news"}:
        return False
    start = datetime.fromisoformat(chunk["start_date"])
    end = datetime.fromisoformat(chunk["end_date"])
    if end - start <= timedelta(minutes=30):
        return False
    midpoint = start + (end - start) / 2
    with store.connect() as connection:
        _insert_chunk(connection, chunk["job_id"], chunk["source"], chunk["target"], start, midpoint, {"split_from": [chunk["start_date"], chunk["end_date"]]})
        _insert_chunk(connection, chunk["job_id"], chunk["source"], chunk["target"], midpoint, end, {"split_from": [chunk["start_date"], chunk["end_date"]]})
        connection.execute(
            """UPDATE backfill_chunks SET status='split',raw_rows=?,standard_rows=0,
            distinct_rows=0,completed_at=?,error=?
            WHERE job_id=? AND source=? AND target=? AND start_date=? AND end_date=?""",
            (observed_rows, core.now(), reason, chunk["job_id"], chunk["source"], chunk["target"], chunk["start_date"], chunk["end_date"]),
        )
    return True


def _split_if_truncated(store, chunk, raw_rows, threshold=None):
    threshold = threshold or {"news": 1500, "npr": 500, "major_news": 400}.get(chunk["source"], 1000)
    if raw_rows < threshold:
        return False
    return _split_chunk(store, chunk, "provider_limit_threshold", raw_rows)


def execute_chunk(store, chunk):
    try:
        raw_rows, standard_rows, distinct_rows = _run_source(store, chunk)
        if _split_if_truncated(store, chunk, raw_rows):
            return "split"
        status = "empty" if raw_rows == 0 else "complete"
        with store.connect() as connection:
            connection.execute(
                """UPDATE backfill_chunks SET status=?,raw_rows=?,standard_rows=?,distinct_rows=?,
                completed_at=?,error=NULL WHERE job_id=? AND source=? AND target=? AND start_date=? AND end_date=?""",
                (status, raw_rows, standard_rows, distinct_rows, core.now(), chunk["job_id"], chunk["source"], chunk["target"], chunk["start_date"], chunk["end_date"]),
            )
        return status
    except Exception as error:
        message = str(error)[:1000]
        if "响应过大" in message and _split_chunk(store, chunk, "response_too_large"):
            return "split"
        with store.connect() as connection:
            connection.execute(
                """UPDATE backfill_chunks SET status='failed',completed_at=?,error=?
                WHERE job_id=? AND source=? AND target=? AND start_date=? AND end_date=?""",
                (core.now(), message, chunk["job_id"], chunk["source"], chunk["target"], chunk["start_date"], chunk["end_date"]),
            )
        if any(marker in message for marker in FATAL_MARKERS) or "限频" in message:
            raise BackfillHalt(message) from error
        return "failed"


def job_summary(store, job_id):
    with store.connect() as connection:
        by_status = {row["status"]: row["count"] for row in connection.execute("SELECT status,count(*) AS count FROM backfill_chunks WHERE job_id=? GROUP BY status", (job_id,))}
        by_source = [dict(row) for row in connection.execute("""SELECT source,count(*) AS chunks,sum(raw_rows) AS raw_rows,sum(standard_rows) AS standard_rows,sum(distinct_rows) AS distinct_rows,sum(status='failed') AS failed_chunks,min(CASE WHEN raw_rows>0 THEN start_date END) AS first_window,max(CASE WHEN raw_rows>0 THEN end_date END) AS last_window FROM backfill_chunks WHERE job_id=? GROUP BY source ORDER BY source""", (job_id,))]
        failures = [dict(row) for row in connection.execute("SELECT source,target,start_date,end_date,attempts,error FROM backfill_chunks WHERE job_id=? AND status='failed' ORDER BY source,start_date LIMIT 50", (job_id,))]
    return {"job_id": job_id, "at": core.now(), "status_counts": by_status, "sources": by_source, "failures": failures}


def finalize_job(store, job_id):
    summary = job_summary(store, job_id)
    pending = sum(summary["status_counts"].get(key, 0) for key in ("pending", "running", "failed"))
    status = "complete" if pending == 0 else "partial"
    with store.connect() as connection:
        connection.execute("UPDATE backfill_jobs SET status=?,updated_at=?,summary=? WHERE id=?", (status, core.now(), json.dumps(summary, ensure_ascii=False), job_id))
    return status, summary


def run_job(store, job_id, max_chunks=None, source_filter=None, delay=0.35, progress=lambda message: None):
    completed = 0
    consecutive_failures = 0
    while max_chunks is None or completed < max_chunks:
        chunk = _claim_next(store, job_id, source_filter)
        if not chunk:
            break
        chunk["job_id"] = job_id
        status = execute_chunk(store, chunk)
        completed += 1
        progress(f"{chunk['source']} {chunk['target']} {chunk['start_date']} -> {status}")
        consecutive_failures = consecutive_failures + 1 if status == "failed" else 0
        if consecutive_failures >= 3:
            raise BackfillHalt("连续 3 个分块失败，已保留进度并停止")
        if delay:
            time.sleep(delay)
    return finalize_job(store, job_id)
