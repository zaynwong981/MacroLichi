import json
import os
import sqlite3
from pathlib import Path
from datetime import timedelta
from .core import UTC, now, digest, dt, price_version


class ClosingConnection(sqlite3.Connection):
    """Preserve SQLite commit/rollback semantics and release handles promptly."""
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


class Store:
    def __init__(self, root, *, read_only=False):
        self.path = Path(root) / "data" / "macro.sqlite3"
        self.read_only = read_only
        if read_only:
            if not self.path.is_file():
                raise FileNotFoundError("尚未建库")
            return
        self.path.parent.mkdir(exist_ok=True, parents=True)
        os.chmod(self.path.parent, 0o700)
        with self.connect() as c:
            c.executescript(
                """
            CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events (id TEXT,version TEXT,recorded_at TEXT,body TEXT NOT NULL,PRIMARY KEY(id,version));
            CREATE INDEX IF NOT EXISTS events_by_day ON events(
                substr(coalesce(json_extract(body,'$.scheduled_at'),json_extract(body,'$.released_at'),
                                json_extract(body,'$.date'),''),1,10),id);
            CREATE INDEX IF NOT EXISTS calendar_only ON events(id)
                WHERE coalesce(json_extract(body,'$.kind'),'') != 'news';
            CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY,created_at TEXT NOT NULL,body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS observation_history (
                kind TEXT NOT NULL, observed_at TEXT NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY(kind, observed_at));
            CREATE TABLE IF NOT EXISTS auto_reports(id TEXT PRIMARY KEY, day TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS auto_report_day ON auto_reports(day);
            CREATE TABLE IF NOT EXISTS watches (id TEXT PRIMARY KEY,updated_at TEXT NOT NULL,body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS prices (asset_id TEXT,date TEXT,version TEXT,body TEXT NOT NULL,PRIMARY KEY(asset_id,date,version));
            """
            )
        os.chmod(self.path, 0o600)
        from .governance import initialize
        initialize(self)
        from .housing import initialize as initialize_housing
        initialize_housing(self)
        from .housing_archive import initialize as initialize_archive
        initialize_archive(self)

    def connect(self):
        # Use the same connection mode as the running app and enforce query-only
        # on this handle. mode=rw also prevents creating a missing file.
        path = self.path.resolve().as_uri()+"?mode=rw" if self.read_only else self.path
        c = sqlite3.connect(path, uri=self.read_only, timeout=15, factory=ClosingConnection)
        if self.read_only:
            c.execute("PRAGMA query_only=ON")
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        return c

    def get(self, key, default=None):
        with self.connect() as c:
            r = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(r["value"]) if r else default

    def put(self, key, value):
        with self.connect() as c:
            c.execute(
                "INSERT OR REPLACE INTO kv VALUES (?,?)",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    def record_observation(self, kind, value, when):
        """Append one observation without rewriting or expiring older high-frequency checks."""
        if kind not in ("source_status", "fx"):
            raise ValueError("未知观测类型")

        def record(at, payload):
            instant = dt(at).astimezone(UTC).isoformat(timespec="microseconds")
            return kind, instant, json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            if not c.execute("SELECT 1 FROM observation_history WHERE kind=? LIMIT 1", (kind,)).fetchone():
                # Keep legacy keys intact. Copy once, when this channel next emits a live observation.
                saved = {k: json.loads(v) for k, v in c.execute(
                    "SELECT key,value FROM kv WHERE key IN (?,?)", (kind, kind+"_history"))}
                legacy = saved.get(kind+"_history", [])
                previous = saved.get(kind)
                if not legacy and previous:
                    at = (max(x["checked_at"] for x in previous) if kind == "source_status"
                          else previous["fetched_at"])
                    legacy = [dict(at=at, value=previous)]
                c.executemany("INSERT OR IGNORE INTO observation_history VALUES(?,?,?)",
                              (record(x["at"], x["value"]) for x in legacy))
            c.execute("INSERT OR REPLACE INTO observation_history VALUES(?,?,?)", record(when, value))
            c.execute("""INSERT OR REPLACE INTO kv(key,value)
                         SELECT kind,body FROM observation_history WHERE kind=?
                         ORDER BY observed_at DESC LIMIT 1""", (kind,))

    def observation_at(self, kind, cutoff, default=None):
        instant = cutoff.astimezone(UTC).isoformat(timespec="microseconds")
        with self.connect() as c:
            row = c.execute("""SELECT body FROM observation_history WHERE kind=? AND observed_at<=?
                               ORDER BY observed_at DESC LIMIT 1""", (kind, instant)).fetchone()
            if row:
                return json.loads(row["body"])
            if c.execute("SELECT 1 FROM observation_history WHERE kind=? LIMIT 1", (kind,)).fetchone():
                return default
        # Before the first live check in an upgraded database, use the original snapshots.
        legacy = self.get(kind+"_history", [])
        if legacy:
            rows = [e for e in legacy if dt(e["at"]) <= cutoff]
            return max(rows, key=lambda e: dt(e["at"]))["value"] if rows else default
        return self.get(kind, default)

    def upsert_events(self, events):
        from .governance import event_version
        with self.connect() as c:
            for e in events:
                # Observation check times do not create fake factual revisions.
                c.execute(
                    "INSERT OR IGNORE INTO events VALUES (?,?,?,?)",
                    (
                        e["id"],
                        event_version(e),
                        now(),
                        json.dumps(e, ensure_ascii=False),
                    ),
                )

    @staticmethod
    def fed_agenda(c, cutoff):
        # A full official annual calendar can replace a tentative date. Preserve
        # the superseded entry in the archive and snapshots saved before the edit.
        run = c.execute("""SELECT i.id FROM ingest_runs i WHERE i.status IN ('complete','partial')
                AND i.ended_at<=? AND EXISTS(SELECT 1 FROM lineage l WHERE l.run_id=i.id
                    AND l.source='Fed 日历' AND l.entity_type='event' AND l.entity_id LIKE 'fed-fomc-%')
                ORDER BY i.ended_at DESC LIMIT 1""", (cutoff.astimezone(UTC).isoformat(),)).fetchone()
        if not run:
            return {}
        years = {}
        for (eid,) in c.execute("""SELECT entity_id FROM lineage WHERE run_id=? AND
                         source='Fed 日历' AND entity_type='event' AND entity_id LIKE 'fed-fomc-%'""", (run[0],)):
            years.setdefault(eid[9:13], set()).add(eid)
        return {year:ids for year,ids in years.items() if len(ids)>=8}

    def events(self, cutoff=None, calendar=False, event_id=None):
        # Retrieve all versions for qualifying IDs, including older revisions.
        where, params = "", ()
        if event_id is not None:
            where, params = "WHERE id=?", (event_id,)
        elif calendar:
            where = "WHERE coalesce(json_extract(body,'$.kind'),'') != 'news'"
        elif cutoff is not None:
            day = "substr(coalesce(json_extract(body,'$.scheduled_at'),json_extract(body,'$.released_at'),json_extract(body,'$.date'),''),1,10)"
            # Extra official repo rows are comparison anchors only. The reader
            # still applies the normal seven-day display window.
            where = f"WHERE id IN (SELECT id FROM events WHERE {day} BETWEEN ? AND ? OR {day}='') OR id BETWEEN ? AND ?"
            params = tuple((cutoff + timedelta(days=n)).date().isoformat() for n in (-9, 9))
            params += tuple("pboc-omo-"+(cutoff + timedelta(days=n)).date().isoformat() for n in (-15, 1))
        with self.connect() as c:
            agenda = self.fed_agenda(c, cutoff) if cutoff else {}
            rows = c.execute("SELECT * FROM events " + where + " ORDER BY recorded_at,rowid", params).fetchall()
        all_ = {}
        for r in rows:
            event = json.loads(r["body"])
            if (agenda and r["id"].startswith("fed-fomc-") and r["id"][9:13] in agenda
                    and r["id"] not in agenda[r["id"][9:13]] and event.get("kind")=="calendar"
                    and event.get("actual") is None):
                continue
            all_.setdefault(r["id"], []).append(
                dict(
                    event,
                    version=r["version"],
                    recorded_at=r["recorded_at"],
                )
            )
        return all_

    def report(self, id=None):
        with self.connect() as c:
            r = (
                c.execute("SELECT body FROM reports WHERE id=?", (id,)).fetchone()
                if id
                else c.execute(
                    "SELECT body FROM reports WHERE id=(SELECT json_extract(value,'$') FROM kv WHERE key='current_report_id')"
                ).fetchone() or c.execute(
                    "SELECT body FROM reports ORDER BY created_at DESC,rowid DESC LIMIT 1"
                ).fetchone()
            )
        return json.loads(r["body"]) if r else None

    def event_count(self):
        with self.connect() as c:
            return c.execute("SELECT count(*) FROM events").fetchone()[0]

    def report_summaries(self):
        # Extract only the small fields used by the history list.
        with self.connect() as c:
            rows = c.execute("""
                SELECT id,created_at,json_extract(body,'$.cutoff') AS cutoff,
                       json_extract(body,'$.mode') AS mode,
                       json_array_length(body,'$.events') AS event_count,
                       json_extract(body,'$.profile.selection_mode') AS selection_mode,
                       (SELECT json_group_array(json_extract(a.value,'$.name'))
                        FROM json_each(reports.body,'$.profile.assets') a) AS asset_names
                FROM reports WHERE id NOT IN (
                  SELECT id FROM auto_reports WHERE rowid NOT IN (SELECT max(rowid) FROM auto_reports GROUP BY day)
                ) ORDER BY created_at DESC,rowid DESC LIMIT 60
            """).fetchall()
        return [dict(r, asset_names=json.loads(r['asset_names'])) for r in rows]

    def reports(self):
        with self.connect() as c:
            rows = c.execute(
                "SELECT body FROM reports ORDER BY created_at DESC LIMIT 60"
            ).fetchall()
        return [json.loads(r["body"]) for r in rows]

    def save_report(self, r, activate=True, automatic=False):
        with self.connect() as c:
            c.execute(
                "INSERT OR IGNORE INTO reports VALUES (?,?,?)",
                (r["id"], r["created_at"], json.dumps(r, ensure_ascii=False)),
            )
            if automatic:
                from .core import CN
                day = dt(r["cutoff"]).astimezone(CN).date().isoformat()
                c.execute("INSERT OR IGNORE INTO auto_reports VALUES (?,?)", (r["id"], day))
            if activate:
                c.execute("INSERT OR REPLACE INTO kv VALUES ('current_report_id',?)", (json.dumps(r['id']),))

    def save_profile_report(self, profile, report=None):
        """Commit the selected portfolio and its report as one local transaction."""
        with self.connect() as c:
            for key in ("profile:" + digest(profile), "profile"):
                c.execute("INSERT OR REPLACE INTO kv VALUES (?,?)",
                          (key, json.dumps(profile, ensure_ascii=False)))
            if report is not None:
                c.execute("INSERT OR IGNORE INTO reports VALUES (?,?,?)",
                          (report["id"], report["created_at"], json.dumps(report, ensure_ascii=False)))
                c.execute("INSERT OR REPLACE INTO kv VALUES ('current_report_id',?)", (json.dumps(report['id']),))

    def watches(self):
        with self.connect() as c:
            rows = c.execute(
                "SELECT body FROM watches ORDER BY updated_at DESC"
            ).fetchall()
        return [json.loads(r["body"]) for r in rows]

    def save_watch(self, w):
        with self.connect() as c:
            c.execute(
                "INSERT OR REPLACE INTO watches VALUES (?,?,?)",
                (w["id"], now(), json.dumps(w, ensure_ascii=False)),
            )

    def save_prices(self, rows):
        with self.connect() as c:
            for p in rows:
                c.execute(
                    "INSERT OR IGNORE INTO prices VALUES (?,?,?,?)",
                    (
                        p["asset_id"],
                        p["date"],
                        price_version(p),
                        json.dumps(p, ensure_ascii=False),
                    ),
                )

    def prices(self, asset, cutoff=None):
        with self.connect() as c:
            rows = c.execute(
                "SELECT body FROM prices WHERE asset_id=? ORDER BY date,rowid", (asset,)
            ).fetchall()
        result = {}
        for r in rows:
            p = json.loads(r["body"])
            if cutoff is None or dt(p["available_at"]) <= cutoff:
                result[p["date"]] = p
        return list(result.values())

    def feedbacks(self):
        with self.connect() as c:
            rows = c.execute(
                "SELECT value FROM kv WHERE key LIKE 'feedback:%' ORDER BY rowid DESC LIMIT 200"
            ).fetchall()
        return [json.loads(r["value"]) for r in rows]
