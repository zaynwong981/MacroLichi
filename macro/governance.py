"""Versioned, deterministic data governance. Raw evidence is never rewritten."""
import gzip
import hashlib
import html
import json
import re
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import urlparse
from bs4 import BeautifulSoup
from . import core

CLEANER_VERSION = "2026-09-17.3"
EXCLUDED_SOURCE = "cctv_news"


def clean_content(value):
    text = str(value or "")
    for _ in range(2):
        decoded = html.unescape(text)
        if decoded == text:
            break
        text = decoded
    soup = BeautifulSoup(text, "html.parser")
    for node in soup.select("script,style,noscript,nav,footer,header,form,iframe,svg"):
        node.decompose()
    # Prefer an explicit article body; preserve tables, figures' text and units.
    body = soup.select_one("article, .TRS_Editor, #zoom, .article-content") or soup
    for node in body.find_all(["br"]):
        node.replace_with("\n")
    for node in body.find_all(["p", "div", "tr", "li", "h1", "h2", "h3"]):
        node.append("\n")
    for node in body.find_all(["td", "th"]):
        node.append(" ")
    lines = [re.sub(r"\s+", " ", line).strip() for line in body.get_text().splitlines()]
    boilerplate = re.compile(r"^(打印|关闭窗口|返回顶部|分享到[：:]?|字号[：:]?[大小中 ]*|责任编辑[：:].*|网站地图|联系我们|版权所有.*)$")
    cleaned = "\n".join(x for x in lines if x and not boilerplate.fullmatch(x))
    # Older adapters flattened page footers into one line. Use explicit site
    # utility markers only; never split on generic financial terms.
    cleaned = re.split(r"打印本页|关闭窗口|网站主办单位[：:]|网站标识码[：:]|京ICP备\d", cleaned, maxsplit=1)[0]
    return cleaned.replace("\ufeff", "").strip()


# Only explicit reverse-repo table layouts. The tender and fixed-rate series
# have different meanings. Never compute a change across the two methods.
REPO_TABLE = re.compile(
    r"(?:隔夜)?逆回购操作情况\s+期限\s+"
    r"(?:(操作利率)\s+投标量\s+中标量|(?:操作量|中标量)\s+(中标利率|操作利率))"
    r"((?:\s+(?:隔夜|\d{1,3}天)\s+(?:[\d,.]+亿元\s+)?\d{1,2}(?:\.\d{1,4})?\s*[%％](?:\s+[\d,.]+亿元){0,2})+)")
REPO_ROW = re.compile(
    r"(隔夜|\d{1,3}天)\s+(?:[\d,.]+亿元\s+)?(\d{1,2}(?:\.\d{1,4})?)\s*[%％]")


def repo_rates(text):
    rates = {}
    for table in REPO_TABLE.finditer(text):
        basis = table[1] or table[2]
        for term, rate in REPO_ROW.findall(table[3]):
            if (term, basis) in rates and rates[term,basis] != rate:
                return {}  # Ambiguous within this release.
            rates[term,basis] = rate
    return rates


def repo_changes(groups, cutoff):
    """Derive from official, comparable rows visible at the cutoff, with links to both dates."""
    latest = []
    for identifier, versions in groups.items():
        if not identifier.startswith("pboc-omo-"):
            continue
        candidates = [e for e in versions if core.dt(e["known_at"]) <= cutoff and
                      (not e.get("released_at") or core.dt(e["released_at"]) <= cutoff)]
        if not candidates:
            continue
        event = max(candidates, key=lambda e:core.dt(e["known_at"]))
        if (event.get("source_name") != "中国人民银行" or event.get("imported") or
                urlparse(event["source_url"]).hostname != "www.pbc.gov.cn" or
                event.get("status") == "conflict" or not event.get("date") or
                identifier != "pboc-omo-"+event["date"]):
            continue
        latest.append(event)
    prior, changes = {}, {}
    for e in sorted(latest,key=lambda x:x["date"]):
        day = date.fromisoformat(e["date"])
        if day > cutoff.astimezone(core.CN).date():
            continue
        for key, rate in repo_rates(e["quote"]).items():
            previous = prior.get(key)
            prior[key] = (rate,day,e["source_url"])
            if previous is None or not timedelta(0) < day-previous[1] <= timedelta(days=7):
                continue
            bp = (Decimal(rate)-Decimal(previous[0]))*100
            if bp:
                changes.setdefault(e["id"],[]).append(dict(term=key[0], basis=key[1], rate=rate,
                    prior_rate=previous[0], prior_date=previous[1].isoformat(), prior_url=previous[2], bp=float(bp)))
    return changes


def calendar_summary(e):
    """Extract an evidence sentence, not an invented causal interpretation."""
    title = clean_content(e.get("title", ""))
    if e.get("corpus"):
        return core.brief(title, 38)
    if e.get("kind") == "calendar":
        for word, label in [("FOMC", "美联储议息会议"), ("CPI", "CPI / PPI 发布" if "PPI" in title else "CPI 发布"), ("采购经理", "PMI 发布"), ("国民经济", "国民经济数据发布"), ("Employment", "美国非农就业发布"), ("Consumer Price", "美国 CPI 发布")]:
            if word.lower() in title.lower():
                return label
        return title[:36]
    text = clean_content(e.get("quote", ""))
    if e.get("id", "").startswith("pboc-omo-"):
        if e.get("repo_changes"):
            return "，".join(f"{x['term']}逆回购{x['basis']} {x['prior_rate']}% → {x['rate']}%"
                            for x in e["repo_changes"])
        if "7天期逆回购操作量为零" in text:
            short = "7天逆回购操作量为零"
        else:
            amount = re.search(r"开展了([\d,]+)亿元(\d+)天期逆回购", text)
            short = f"{amount[2]}天逆回购 {amount[1]}亿元" if amount else "央行公开市场操作公告"
        overnight = re.search(r"开展了([\d,]+)亿元隔夜逆回购", text)
        if overnight and short == "央行公开市场操作公告":
            short = f"隔夜逆回购 {overnight[1]}亿元"
        elif overnight:
            short += f"；隔夜 {overnight[1]}亿元"
        rates = repo_rates(text)
        if len(rates) == 1:
            (term, basis), value = next(iter(rates.items()))
            label = basis if short.startswith(term) else term+basis
            short += f" · {label} {value}%"
        return short
    sentences = re.split(r"[。！？\n]", text)
    candidates = [s.strip() for s in sentences if re.search(r"央行|逆回购|MLF|LPR|美联储|CPI|PCE|非农|降准|汇率|货币政策", s, re.I)]
    chosen = next((s for s in candidates if 6 <= len(s) <= 70), candidates[0] if candidates else title)
    chosen = re.sub(r"^(财联社|新华社).*?(日电|电)[，：: ]*", "", chosen)
    chosen = re.sub(r"^\s*(?:[①②③④⑤⑥⑦⑧⑨⑩]|\d{1,2}、|\d{1,2}\.(?!\d))\s*", "", chosen)
    chosen = re.sub(r"^\d{4}年\d{1,2}月\d{1,2}日", "", chosen)
    chosen = chosen.removeprefix("今日")
    return chosen[:35] + ("…" if len(chosen) > 35 else "")


def is_excluded(e):
    name = str(e.get("source_name", "")).strip().lower()
    return (EXCLUDED_SOURCE in name or str(e.get("id", "")).lower().startswith(EXCLUDED_SOURCE + "-")
            or name in {"新闻联播", "新闻联播文字稿", "央视新闻联播", "央视新闻联播文字稿"}
            or isinstance(e.get("corpus"), dict) and e["corpus"].get("key") == EXCLUDED_SOURCE)


def display_event(e):
    result = dict(e)
    result["quote_clean"] = (e.get("quote", "") if e.get("corpus") or e.get("broadcast")
                             else clean_content(e.get("quote", "")))
    result["source_is_documentation"] = e.get("source_url", "").startswith("https://tushare.pro/document/")
    result["display_phase"] = {"news": "资讯已发布", "policy": "公告已发布"}[e["kind"]] if e.get("kind") in ("news", "policy") and e.get("phase") == "已公布" else e.get("phase", "")
    result["calendar_summary"] = calendar_summary(e)
    result["cleaner_version"] = CLEANER_VERSION
    result["display_excluded"] = is_excluded(e)
    return result


def initialize(store):
    with store.connect() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS ingest_runs(id TEXT PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT, status TEXT NOT NULL, summary TEXT, heartbeat_at TEXT);
        CREATE TABLE IF NOT EXISTS raw_objects(sha256 TEXT PRIMARY KEY, raw_bytes INTEGER NOT NULL, gzip_body BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS raw_responses(id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES ingest_runs(id), source TEXT NOT NULL, fetched_at TEXT NOT NULL, url TEXT NOT NULL, request_meta TEXT NOT NULL, sha256 TEXT NOT NULL REFERENCES raw_objects(sha256));
        CREATE INDEX IF NOT EXISTS raw_by_run ON raw_responses(run_id,source);
        CREATE TABLE IF NOT EXISTS event_records(event_id TEXT NOT NULL, event_version TEXT NOT NULL, cleaner_version TEXT NOT NULL, country TEXT NOT NULL, kind TEXT, event_date TEXT, known_at TEXT NOT NULL, source_name TEXT NOT NULL, source_url TEXT NOT NULL, title TEXT NOT NULL, quote_clean TEXT NOT NULL, calendar_summary TEXT NOT NULL, quality_status TEXT NOT NULL, flags TEXT NOT NULL, PRIMARY KEY(event_id,event_version,cleaner_version));
        CREATE INDEX IF NOT EXISTS event_record_date ON event_records(event_date,country,kind);
        CREATE INDEX IF NOT EXISTS event_record_known ON event_records(known_at);
        CREATE TABLE IF NOT EXISTS lineage(run_id TEXT NOT NULL REFERENCES ingest_runs(id), source TEXT NOT NULL, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, entity_version TEXT NOT NULL, PRIMARY KEY(run_id,source,entity_type,entity_id,entity_version));
        CREATE TABLE IF NOT EXISTS quality_issues(id INTEGER PRIMARY KEY, run_id TEXT REFERENCES ingest_runs(id), entity_type TEXT NOT NULL, entity_id TEXT, rule TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS fx_observations(pair TEXT NOT NULL, date TEXT NOT NULL, value REAL NOT NULL CHECK(value>0), available_at TEXT NOT NULL, source_url TEXT NOT NULL, version TEXT NOT NULL, PRIMARY KEY(pair,date,version));
        CREATE TABLE IF NOT EXISTS raw_rows(response_id TEXT NOT NULL REFERENCES raw_responses(id), source TEXT NOT NULL, row_key TEXT NOT NULL, row_hash TEXT NOT NULL, position INTEGER NOT NULL, entity_type TEXT, entity_id TEXT, PRIMARY KEY(response_id,position));
        CREATE INDEX IF NOT EXISTS raw_row_entity ON raw_rows(entity_type,entity_id);
        CREATE TABLE IF NOT EXISTS backfill_jobs(id TEXT PRIMARY KEY, scope_code TEXT NOT NULL, scope_json TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, summary TEXT);
        CREATE TABLE IF NOT EXISTS backfill_chunks(job_id TEXT NOT NULL REFERENCES backfill_jobs(id), source TEXT NOT NULL, target TEXT NOT NULL, start_date TEXT NOT NULL, end_date TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, raw_rows INTEGER NOT NULL DEFAULT 0, standard_rows INTEGER NOT NULL DEFAULT 0, distinct_rows INTEGER NOT NULL DEFAULT 0, started_at TEXT, completed_at TEXT, error TEXT, request_meta TEXT NOT NULL, PRIMARY KEY(job_id,source,target,start_date,end_date));
        CREATE INDEX IF NOT EXISTS backfill_chunk_status ON backfill_chunks(job_id,status,source);
        DROP VIEW IF EXISTS price_facts;
        CREATE VIEW price_facts AS
        SELECT p.asset_id,p.date,p.version,json_extract(p.body,'$.close') AS close,
               json_extract(p.body,'$.currency') AS currency,
               json_extract(p.body,'$.adjustment') AS adjustment,
               json_extract(p.body,'$.available_at') AS available_at,
               json_extract(p.body,'$.source_name') AS source_name
        FROM prices p
        WHERE p.rowid=(
          SELECT max(p2.rowid) FROM prices p2
          WHERE p2.asset_id=p.asset_id AND p2.date=p.date
            AND coalesce(json_extract(p2.body,'$.source_name'),'')=coalesce(json_extract(p.body,'$.source_name'),'')
            AND json_extract(p2.body,'$.adjustment')=json_extract(p.body,'$.adjustment')
        );
        ''')
        columns = {row["name"] for row in c.execute("PRAGMA table_info(ingest_runs)")}
        if "heartbeat_at" not in columns:
            c.execute("ALTER TABLE ingest_runs ADD COLUMN heartbeat_at TEXT")
        c.execute(
            "UPDATE ingest_runs SET heartbeat_at=coalesce(ended_at,started_at) WHERE heartbeat_at IS NULL"
        )
        c.execute("INSERT OR IGNORE INTO schema_migrations VALUES (1,?)", (core.now(),))
        c.execute("INSERT OR IGNORE INTO schema_migrations VALUES (2,?)", (core.now(),))
        c.execute("INSERT OR IGNORE INTO schema_migrations VALUES (3,?)", (core.now(),))


def source_key(name):
    return {"Federal Reserve":"Fed 日历", "国家统计局":"国家统计局日历", "中国人民银行":"央行公告", "BEA":"BEA 日历", "BLS":"BLS 日历", "纽约联储经济日历":"BLS 日历"}.get(name, name.replace("Tushare · ", "Tushare "))


def event_version(e):
    return core.digest({k:v for k,v in e.items() if k not in ["known_at", "fetched_at", "version", "recorded_at", "first_observed_at"]})


def normalize_events(store, events, run_id=None):
    accepted = []
    with store.connect() as c:
        for original in events:
            try:
                e = core.sanitize_event(original)
                if is_excluded(e):
                    continue
                if e.get("start_date"):
                    from datetime import datetime
                    datetime.strptime(e["start_date"], "%Y-%m-%d")
                    if e.get("date") and e["start_date"] > e["date"]:
                        raise ValueError("会期起止日期倒置")
                d = display_event(e)
                if not d["quote_clean"]:
                    raise ValueError("清洗后正文为空")
                flags = []
                if "tushare.pro/document" in e["source_url"]:
                    flags.append("missing_original_url")
                if len(e["quote"]) >= 12000:
                    flags.append("excerpt_truncated")
                captured = None if run_id else c.execute("SELECT min(i.started_at) FROM lineage l JOIN ingest_runs i ON i.id=l.run_id WHERE l.entity_type='event' AND l.entity_id=? AND l.entity_version=?", (e["id"], event_version(e))).fetchone()[0]
                if not run_id and (not captured or core.dt(captured) > core.dt(e["known_at"])):
                    flags.append("legacy_excerpt_only")
                c.execute("INSERT OR IGNORE INTO event_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    e["id"], event_version(e), CLEANER_VERSION, e["country"], e.get("kind"), e.get("date"), e["known_at"], e["source_name"], e["source_url"], e["title"], d["quote_clean"], d["calendar_summary"], "warning" if flags else "valid", json.dumps(flags)))
                if run_id:
                    c.execute("INSERT OR IGNORE INTO lineage VALUES (?,?,?,?,?)", (run_id, source_key(e["source_name"]), "event", e["id"], event_version(e)))
                accepted.append(e)
            except (ValueError, TypeError, KeyError) as error:
                c.execute("INSERT INTO quality_issues(run_id,entity_type,entity_id,rule,detail,created_at) VALUES (?,?,?,?,?,?)", (run_id, "event", str(original.get("id", "")), "event_validation", str(error), core.now()))
    return accepted


class Capture:
    def __init__(self, store):
        self.store = store
        self.id = uuid.uuid4().hex
        self._last_heartbeat = time.monotonic()
        at = core.now()
        with store.connect() as c:
            c.execute(
                """INSERT INTO ingest_runs
                (id,started_at,ended_at,status,summary,heartbeat_at)
                VALUES (?,?,NULL,'running',NULL,?)""",
                (self.id, at, at),
            )

    def heartbeat(self, force=False):
        current = time.monotonic()
        if not force and current - self._last_heartbeat < 30:
            return
        with self.store.connect() as c:
            c.execute(
                "UPDATE ingest_runs SET heartbeat_at=? WHERE id=? AND status='running'",
                (core.now(), self.id),
            )
        self._last_heartbeat = current

    def raw(self, source, url, payload, body):
        # Deliberately whitelist only public query parameters. No headers or tokens.
        meta = {k: payload[k] for k in ["api_name", "params", "fields", "seriesid"] if payload and k in payload}
        raw = body.encode("utf-8")
        sha = hashlib.sha256(raw).hexdigest()
        response_id = uuid.uuid4().hex
        at = core.now()
        with self.store.connect() as c:
            c.execute("INSERT OR IGNORE INTO raw_objects VALUES (?,?,?)", (sha, len(raw), gzip.compress(raw, mtime=0)))
            c.execute("INSERT INTO raw_responses VALUES (?,?,?,?,?,?,?)", (response_id, self.id, source, at, url, json.dumps(meta, ensure_ascii=False), sha))
            c.execute(
                "UPDATE ingest_runs SET heartbeat_at=? WHERE id=? AND status='running'",
                (at, self.id),
            )
        self._last_heartbeat = time.monotonic()
        return response_id

    def row(self, response_id, source, row_key, row_hash, entity_type, entity_id, position):
        with self.store.connect() as c:
            c.execute(
                """INSERT INTO raw_rows VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(response_id,position) DO UPDATE SET
                  row_key=excluded.row_key,row_hash=excluded.row_hash,
                  entity_type=excluded.entity_type,
                  entity_id=coalesce(excluded.entity_id,raw_rows.entity_id)""",
                (response_id, source, row_key, row_hash, position, entity_type, entity_id),
            )
        self.heartbeat()

    def issue(self, entity_type, entity_id, rule, detail):
        with self.store.connect() as c:
            c.execute("INSERT INTO quality_issues(run_id,entity_type,entity_id,rule,detail,created_at) VALUES (?,?,?,?,?,?)", (self.id,entity_type,entity_id,rule,detail,core.now()))
        self.heartbeat()

    def ingest(self, events, prices, fx, statuses):
        self.heartbeat(force=True)
        accepted = normalize_events(self.store, events, self.id)
        self.store.upsert_events(accepted)
        valid_prices = []
        for row in prices:
            try:
                valid_prices.append(core.validate_price(row))
            except (ValueError, TypeError, KeyError) as error:
                self.issue("price", row.get("asset_id"), "price_validation", str(error))
        self.store.save_prices(valid_prices)
        with self.store.connect() as c:
            for row in valid_prices:
                c.execute("INSERT OR IGNORE INTO lineage VALUES (?,?,?,?,?)", (self.id,"行情 " + row["asset_id"],"price",row["asset_id"]+":"+row["date"],core.price_version(row)))
            if fx:
                for row in fx.pop("observations", fx["series"]):
                    try:
                        from datetime import datetime
                        datetime.strptime(row["date"], "%Y-%m-%d")
                        if core.finite(row["value"]) <= 0:
                            raise ValueError("汇率必须为正数")
                        version = core.digest({"pair":fx["pair"], **row, "source_url":fx["source_url"]})
                        c.execute("INSERT OR IGNORE INTO fx_observations VALUES (?,?,?,?,?,?)", (fx["pair"],row["date"],row["value"],fx["fetched_at"],fx["source_url"],version))
                        c.execute("INSERT OR IGNORE INTO lineage VALUES (?,?,?,?,?)", (self.id,"H.10 汇率","fx",fx["pair"]+":"+row["date"],version))
                    except (ValueError,TypeError,KeyError) as error:
                        c.execute("INSERT INTO quality_issues(run_id,entity_type,entity_id,rule,detail,created_at) VALUES (?,?,?,?,?,?)", (self.id,"fx",row.get("date"),"fx_validation",str(error),core.now()))
        for status in statuses:
            if status["status"] == "error":
                self.issue("source",status["name"],"source_failure",status["detail"])
        summary = {"events_received":len(events),"events_accepted":len(accepted),"prices_accepted":len(valid_prices),"sources":statuses}
        with self.store.connect() as c:
            issues = c.execute("SELECT count(*) FROM quality_issues WHERE run_id=?",(self.id,)).fetchone()[0]
            summary["quality_issues"] = issues
            at = core.now()
            c.execute("UPDATE ingest_runs SET ended_at=?,status=?,summary=?,heartbeat_at=? WHERE id=?", (at,"partial" if issues else "complete",json.dumps(summary,ensure_ascii=False),at,self.id))
        return summary

    def fail(self, error_type):
        with self.store.connect() as c:
            at = core.now()
            c.execute("UPDATE ingest_runs SET ended_at=?,status='failed',summary=?,heartbeat_at=? WHERE id=? AND status='running'", (at,json.dumps({"error_type":error_type}),at,self.id))


def close_stale_runs(store, stale_seconds=3600, at=None):
    """Close abandoned running rows using their last persisted heartbeat."""
    closed_at = at or core.now()
    cutoff = core.dt(closed_at) - timedelta(seconds=stale_seconds)
    with store.connect() as c:
        rows = c.execute(
            "SELECT id,started_at,heartbeat_at FROM ingest_runs WHERE status='running'"
        ).fetchall()
        stale = [
            row
            for row in rows
            if core.dt(row["heartbeat_at"] or row["started_at"]) < cutoff
        ]
        for row in stale:
            summary = {
                "error_type": "StaleIngestRun",
                "reason": "heartbeat_timeout",
                "last_heartbeat_at": row["heartbeat_at"] or row["started_at"],
                "closed_at": closed_at,
                "timeout_seconds": stale_seconds,
            }
            c.execute(
                """UPDATE ingest_runs
                SET ended_at=?,status='abandoned',summary=?,heartbeat_at=?
                WHERE id=? AND status='running'""",
                (closed_at, json.dumps(summary, ensure_ascii=False), closed_at, row["id"]),
            )
    return len(stale)


def profile(store):
    with store.connect() as c:
        tables = ["events", "event_records", "prices", "fx_observations", "reports", "ingest_runs", "raw_responses", "raw_objects", "raw_rows", "quality_issues", "backfill_jobs", "backfill_chunks"]
        result = {"at":core.now(),"counts":{t:c.execute("SELECT count(*) FROM "+t).fetchone()[0] for t in tables},"sqlite_bytes":store.path.stat().st_size}
        result["raw_sizes"] = dict(c.execute("SELECT coalesce(sum(raw_bytes),0) AS decoded_bytes,coalesce(sum(length(gzip_body)),0) AS gzip_bytes FROM raw_objects").fetchone())
        result["event_quality"] = [dict(r) for r in c.execute("SELECT quality_status,count(*) AS count FROM event_records GROUP BY quality_status")]
        result["fx_range"] = dict(c.execute("SELECT min(date) AS first,max(date) AS last,count(*) AS count FROM fx_observations").fetchone())
        result["integrity"] = c.execute("PRAGMA integrity_check").fetchone()[0]
        result["foreign_key_issues"] = len(c.execute("PRAGMA foreign_key_check").fetchall())
        result["last_run"] = dict(c.execute("SELECT id,started_at,ended_at,status,summary FROM ingest_runs ORDER BY started_at DESC LIMIT 1").fetchone() or {})
        if result["last_run"]:
            result["last_run"]["summary"] = json.loads(result["last_run"]["summary"] or "{}")
    return result
