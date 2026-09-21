"""Explicit data-boundary cleanup rules for local governed storage."""

import json


REMOVED_SOURCE = "cctv_news"
PRICE_START = "2020-01-01"
BOUNDARY_ASSETS = ("BABA", "PDD")
_DROP = object()


def _table_exists(connection, table):
    return bool(
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
    )


def _columns(connection, table):
    return {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}


def _removed_record(value):
    if not isinstance(value, dict):
        return False
    return any(
        REMOVED_SOURCE in str(value.get(key, "")).lower()
        for key in ("id", "event_id", "source", "source_name", "name", "api")
    )


def purge_removed_source_json(value):
    """Remove source-owned JSON nodes without deleting unrelated article text."""
    if isinstance(value, dict):
        if _removed_record(value):
            return _DROP
        cleaned = {}
        for key, child in value.items():
            if REMOVED_SOURCE in str(key).lower():
                continue
            result = purge_removed_source_json(child)
            if result is not _DROP:
                cleaned[key] = result
        return cleaned
    if isinstance(value, list):
        cleaned = []
        for child in value:
            result = purge_removed_source_json(child)
            if result is not _DROP:
                cleaned.append(result)
        return cleaned
    if isinstance(value, str) and REMOVED_SOURCE in value.lower():
        return _DROP
    return value


def _clean_json_column(connection, table, column):
    if not _table_exists(connection, table) or column not in _columns(connection, table):
        return 0
    changed = 0
    for row in connection.execute(
        f"SELECT rowid AS _rowid,{column} AS _value FROM {table} "
        f"WHERE lower(coalesce({column},'')) LIKE ?",
        (f"%{REMOVED_SOURCE}%",),
    ).fetchall():
        try:
            value = json.loads(row["_value"])
        except (TypeError, json.JSONDecodeError):
            continue
        cleaned = purge_removed_source_json(value)
        if cleaned is _DROP:
            connection.execute(f"DELETE FROM {table} WHERE rowid=?", (row["_rowid"],))
        else:
            connection.execute(
                f"UPDATE {table} SET {column}=? WHERE rowid=?",
                (json.dumps(cleaned, ensure_ascii=False), row["_rowid"]),
            )
        changed += 1
    return changed


def cleanup_connection(connection):
    """Purge out-of-bound facts and all persisted nodes owned by the removed source."""
    connection.row_factory = __import__("sqlite3").Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA secure_delete=ON")
    result = {
        "boundary_prices": 0,
        "boundary_price_lineage": 0,
        "boundary_price_raw_rows": 0,
        "source_events": 0,
        "source_event_records": 0,
        "source_lineage": 0,
        "source_raw_rows": 0,
        "source_raw_responses": 0,
        "source_quality_issues": 0,
        "json_rows_cleaned": 0,
        "orphan_raw_objects": 0,
    }

    price_rows = []
    if _table_exists(connection, "prices"):
        price_rows = connection.execute(
            """SELECT asset_id,date,version FROM prices
            WHERE asset_id IN ('BABA','PDD') AND date < ?""",
            (PRICE_START,),
        ).fetchall()
        result["boundary_prices"] = len(price_rows)
        entities = [(f"{row['asset_id']}:{row['date']}", row["version"]) for row in price_rows]
        if _table_exists(connection, "lineage"):
            for entity_id, version in entities:
                before = connection.total_changes
                connection.execute(
                    "DELETE FROM lineage WHERE entity_type='price' AND entity_id=? AND entity_version=?",
                    (entity_id, version),
                )
                result["boundary_price_lineage"] += connection.total_changes - before
        if _table_exists(connection, "raw_rows"):
            for entity_id, _ in entities:
                before = connection.total_changes
                connection.execute(
                    "DELETE FROM raw_rows WHERE entity_type='price' AND entity_id=?",
                    (entity_id,),
                )
                result["boundary_price_raw_rows"] += connection.total_changes - before
        connection.execute(
            "DELETE FROM prices WHERE asset_id IN ('BABA','PDD') AND date < ?",
            (PRICE_START,),
        )

    event_ids = set()
    if _table_exists(connection, "events"):
        event_ids.update(
            row[0]
            for row in connection.execute(
                """SELECT DISTINCT id FROM events
                WHERE lower(id) LIKE ?
                   OR lower(coalesce(json_extract(body,'$.source_name'),'')) LIKE ?""",
                (f"{REMOVED_SOURCE}-%", f"%{REMOVED_SOURCE}%"),
            )
        )
    if _table_exists(connection, "event_records"):
        event_ids.update(
            row[0]
            for row in connection.execute(
                """SELECT DISTINCT event_id FROM event_records
                WHERE lower(event_id) LIKE ? OR lower(source_name) LIKE ?""",
                (f"{REMOVED_SOURCE}-%", f"%{REMOVED_SOURCE}%"),
            )
        )

    if _table_exists(connection, "raw_responses"):
        response_rows = connection.execute(
            """SELECT id,sha256 FROM raw_responses
            WHERE lower(source) LIKE ? OR lower(url) LIKE ? OR lower(request_meta) LIKE ?""",
            tuple([f"%{REMOVED_SOURCE}%"] * 3),
        ).fetchall()
        response_ids = [row["id"] for row in response_rows]
        if response_ids and _table_exists(connection, "raw_rows"):
            placeholders = ",".join("?" for _ in response_ids)
            before = connection.total_changes
            connection.execute(
                f"DELETE FROM raw_rows WHERE response_id IN ({placeholders})", response_ids
            )
            result["source_raw_rows"] += connection.total_changes - before
        for response_id in response_ids:
            connection.execute("DELETE FROM raw_responses WHERE id=?", (response_id,))
        result["source_raw_responses"] = len(response_ids)

    if _table_exists(connection, "raw_rows"):
        before = connection.total_changes
        if event_ids:
            placeholders = ",".join("?" for _ in event_ids)
            connection.execute(
                f"""DELETE FROM raw_rows
                WHERE lower(source) LIKE ? OR lower(row_key) LIKE ?
                   OR entity_id IN ({placeholders})""",
                (f"%{REMOVED_SOURCE}%", f"%{REMOVED_SOURCE}%", *sorted(event_ids)),
            )
        else:
            connection.execute(
                "DELETE FROM raw_rows WHERE lower(source) LIKE ? OR lower(row_key) LIKE ?",
                (f"%{REMOVED_SOURCE}%", f"%{REMOVED_SOURCE}%"),
            )
        result["source_raw_rows"] += connection.total_changes - before

    if _table_exists(connection, "lineage"):
        before = connection.total_changes
        if event_ids:
            placeholders = ",".join("?" for _ in event_ids)
            connection.execute(
                f"""DELETE FROM lineage
                WHERE lower(source) LIKE ? OR entity_id IN ({placeholders})""",
                (f"%{REMOVED_SOURCE}%", *sorted(event_ids)),
            )
        else:
            connection.execute(
                "DELETE FROM lineage WHERE lower(source) LIKE ?",
                (f"%{REMOVED_SOURCE}%",),
            )
        result["source_lineage"] = connection.total_changes - before

    if _table_exists(connection, "event_records"):
        before = connection.total_changes
        if event_ids:
            placeholders = ",".join("?" for _ in event_ids)
            connection.execute(
                f"""DELETE FROM event_records
                WHERE event_id IN ({placeholders}) OR lower(source_name) LIKE ?""",
                (*sorted(event_ids), f"%{REMOVED_SOURCE}%"),
            )
        else:
            connection.execute(
                "DELETE FROM event_records WHERE lower(source_name) LIKE ?",
                (f"%{REMOVED_SOURCE}%",),
            )
        result["source_event_records"] = connection.total_changes - before

    if _table_exists(connection, "events"):
        before = connection.total_changes
        if event_ids:
            placeholders = ",".join("?" for _ in event_ids)
            connection.execute(
                f"DELETE FROM events WHERE id IN ({placeholders})", sorted(event_ids)
            )
        result["source_events"] = connection.total_changes - before

    if _table_exists(connection, "quality_issues"):
        before = connection.total_changes
        params = [f"%{REMOVED_SOURCE}%", f"%{REMOVED_SOURCE}%"]
        query = """DELETE FROM quality_issues
            WHERE lower(coalesce(entity_id,'')) LIKE ? OR lower(detail) LIKE ?"""
        if event_ids:
            placeholders = ",".join("?" for _ in event_ids)
            query += f" OR entity_id IN ({placeholders})"
            params.extend(sorted(event_ids))
        connection.execute(query, params)
        result["source_quality_issues"] = connection.total_changes - before

    for table, column in (
        ("reports", "body"),
        ("watches", "body"),
        ("kv", "value"),
        ("ingest_runs", "summary"),
        ("backfill_jobs", "scope_json"),
        ("backfill_jobs", "summary"),
        ("backfill_chunks", "request_meta"),
    ):
        result["json_rows_cleaned"] += _clean_json_column(connection, table, column)

    if _table_exists(connection, "raw_objects") and _table_exists(connection, "raw_responses"):
        before = connection.total_changes
        connection.execute(
            "DELETE FROM raw_objects WHERE NOT EXISTS "
            "(SELECT 1 FROM raw_responses WHERE raw_responses.sha256=raw_objects.sha256)"
        )
        result["orphan_raw_objects"] = connection.total_changes - before
    return result


def boundary_audit(connection):
    result = {}
    result["boundary_prices"] = (
        connection.execute(
            "SELECT count(*) FROM prices WHERE asset_id IN ('BABA','PDD') AND date < ?",
            (PRICE_START,),
        ).fetchone()[0]
        if _table_exists(connection, "prices")
        else 0
    )
    result["source_events"] = (
        connection.execute(
            """SELECT count(*) FROM events
            WHERE lower(id) LIKE ?
               OR lower(coalesce(json_extract(body,'$.source_name'),'')) LIKE ?""",
            (f"{REMOVED_SOURCE}-%", f"%{REMOVED_SOURCE}%"),
        ).fetchone()[0]
        if _table_exists(connection, "events")
        else 0
    )
    result["source_event_records"] = (
        connection.execute(
            """SELECT count(*) FROM event_records
            WHERE lower(event_id) LIKE ? OR lower(source_name) LIKE ?""",
            (f"{REMOVED_SOURCE}-%", f"%{REMOVED_SOURCE}%"),
        ).fetchone()[0]
        if _table_exists(connection, "event_records")
        else 0
    )
    result["source_raw_responses"] = (
        connection.execute(
            """SELECT count(*) FROM raw_responses
            WHERE lower(source) LIKE ? OR lower(url) LIKE ? OR lower(request_meta) LIKE ?""",
            tuple([f"%{REMOVED_SOURCE}%"] * 3),
        ).fetchone()[0]
        if _table_exists(connection, "raw_responses")
        else 0
    )
    result["source_json_refs"] = 0
    for table, column in (
        ("reports", "body"),
        ("watches", "body"),
        ("kv", "value"),
        ("ingest_runs", "summary"),
        ("backfill_jobs", "scope_json"),
        ("backfill_jobs", "summary"),
        ("backfill_chunks", "request_meta"),
    ):
        if _table_exists(connection, table) and column in _columns(connection, table):
            result["source_json_refs"] += connection.execute(
                f"SELECT count(*) FROM {table} WHERE lower(coalesce({column},'')) LIKE ?",
                (f"%{REMOVED_SOURCE}%",),
            ).fetchone()[0]
    result["integrity"] = connection.execute("PRAGMA integrity_check").fetchone()[0]
    result["foreign_key_issues"] = len(
        connection.execute("PRAGMA foreign_key_check").fetchall()
    )
    return result
