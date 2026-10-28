import json
import os
import sqlite3
from pathlib import Path
from .core import now, digest, dt, price_version


class ClosingConnection(sqlite3.Connection):
    """Preserve SQLite commit/rollback semantics and release handles promptly."""
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


class Store:
    def __init__(self, root):
        self.path = Path(root) / "data" / "macro.sqlite3"
        self.path.parent.mkdir(exist_ok=True, parents=True)
        os.chmod(self.path.parent, 0o700)
        with self.connect() as c:
            c.executescript(
                """
            CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events (id TEXT,version TEXT,recorded_at TEXT,body TEXT NOT NULL,PRIMARY KEY(id,version));
            CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY,created_at TEXT NOT NULL,body TEXT NOT NULL);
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
        c = sqlite3.connect(self.path, timeout=15, factory=ClosingConnection)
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

    def upsert_events(self, events):
        with self.connect() as c:
            for e in events:
                # Observation check times do not create fake factual revisions.
                material = {
                    k: v for k, v in e.items() if k not in ["known_at", "fetched_at"]
                }
                c.execute(
                    "INSERT OR IGNORE INTO events VALUES (?,?,?,?)",
                    (
                        e["id"],
                        digest(material),
                        now(),
                        json.dumps(e, ensure_ascii=False),
                    ),
                )

    def events(self):
        with self.connect() as c:
            rows = c.execute(
                "SELECT * FROM events ORDER BY recorded_at,rowid"
            ).fetchall()
        all_ = {}
        for r in rows:
            all_.setdefault(r["id"], []).append(
                dict(
                    json.loads(r["body"]),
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
                FROM reports ORDER BY created_at DESC,rowid DESC LIMIT 60
            """).fetchall()
        return [dict(r, asset_names=json.loads(r['asset_names'])) for r in rows]

    def reports(self):
        with self.connect() as c:
            rows = c.execute(
                "SELECT body FROM reports ORDER BY created_at DESC LIMIT 60"
            ).fetchall()
        return [json.loads(r["body"]) for r in rows]

    def save_report(self, r):
        with self.connect() as c:
            c.execute(
                "INSERT OR IGNORE INTO reports VALUES (?,?,?)",
                (r["id"], r["created_at"], json.dumps(r, ensure_ascii=False)),
            )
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
