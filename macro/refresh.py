"""Slot-based checks while the workspace is in use. No scheduler or model access."""
import concurrent.futures
import os
import sqlite3
import threading
import time
from datetime import timedelta

from . import broadcast, channels, core, corpus, governance, housing_collect, official, sources

CALENDARS = ("Fed 日历", "国家统计局日历", "BEA 日历", "BLS 日历", channels.NYFED)
HOUSING = channels.HOUSE
INFORMATION = channels.ARCHIVES


def floor_slot(at, times):
    day = at.replace(hour=0, minute=0, second=0, microsecond=0)
    return max(t for minutes in times for t in
               (day+timedelta(minutes=minutes), day+timedelta(minutes=minutes, days=-1)) if t <= at)


def schedule(at, assets):
    """Beijing time checks lag scheduled release slots to allow for publication delay."""
    at = at.astimezone(core.CN)
    result = {name: floor_slot(at, [425]) for name in CALENDARS}
    result["央行公告"] = floor_slot(at, [565, 610, 1000])
    result["H.10 汇率"] = floor_slot(at, [385])
    result[official.FED] = at.replace(minute=at.minute//5*5, second=0, microsecond=0)
    # US releases move by one hour in Beijing when daylight saving changes.
    result[official.BLS] = floor_slot(at.astimezone(official.NY),
        [6*60, 8*60+32, 8*60+47, 9*60+15, 10*60+5, 12*60, 16*60, 20*60]).astimezone(core.CN)
    result[official.SEC] = at.replace(minute=at.minute//15*15, second=0, microsecond=0)
    result[HOUSING] = floor_slot(at, [605] if 9 <= at.day <= 23 else [1070])
    for name, kind in channels.DOCS.items():
        result[name] = floor_slot(at, [550,610] if kind == "lpr" and 19 <= at.day <= 24 else [1070])
    result[broadcast.CHANNEL] = floor_slot(at, [425, 1355])
    for name, key in INFORMATION.items():
        if key == "npr":
            times = [485, 535, 955]
        elif key == "major_news":
            # The provider documents both a two-hour cadence and a 22:30 batch.
            times = [60*i+55 for i in range(0, 24, 2)] + [22*60+35]
        else:
            # In live checks the same flash channel changed at both the hour and
            # the half-hour. Allow five minutes for the provider's rolling batch.
            times = range(5, 24*60, 30)
        result[name] = floor_slot(at, times)
    for asset in assets:
        result["行情 " + asset["id"]] = floor_slot(at, {"US": [365], "A": [940, 1080], "HK": [995, 1100]}[asset["market"]])
    return result


def due(store, assets, at, force=False):
    if store.get("demo_mode") or os.environ.get("MACROLICHI_OFFLINE_DEMO") == "1":
        return []
    history = {s["name"]: s for s in store.get("source_status", [])}
    has_tushare = bool(sources.secret("TUSHARE_TOKEN"))
    enabled = channels.available(store, has_tushare)
    prices = {"行情 " + a["id"] for a in assets if channels.price_allowed(a, enabled)}
    planned = []
    for name, when in schedule(at, assets).items():
        if name not in enabled and name not in prices:
            continue
        if name == channels.NYFED and "BLS 日历" in enabled:
            continue  # Opted-in fallback, queried only when primary fails.
        if name in official.CHANNELS and not official.ready(store, name, at, assets):
            continue
        old = history.get(name, {})
        checked = core.dt(old["checked_at"]) if old.get("checked_at") else None
        # Failed checks never advance the successful cursor. Retry transient
        # failures after 20 min, but don't repeatedly probe denied endpoints.
        if force or checked is None or (name == official.SEC and
                old.get("scope") != core.digest(official.symbols(assets))):
            planned.append(name)
        elif old["status"] == "error":
            denied = any(word in old.get("detail", "") for word in ("权限", "403", "额度", "拒绝访问", "未配置"))
            if at-checked >= (timedelta(days=1) if denied else timedelta(minutes=20)):
                planned.append(name)
        elif old.get("pending_close") and checked < floor_slot(at.astimezone(core.CN), [750, 1080]):
            planned.append(name)
        elif (core.dt(old["slot"]) if old.get("slot") else checked) < when:
            planned.append(name)
    return planned


def unchanged(previous, current, results):
    """An empty flash poll must not replace a paid interpretation with a rule-only copy."""
    if not previous or not results or "历史" in previous["mode"]:
        return False
    if any((row["name"] not in INFORMATION and row["name"] not in official.CHANNELS and row["name"] != broadcast.CHANNEL)
           or row["status"] not in {"ok", "empty"}
           or row["count"] or row.get("backfilled") or row.get("pending_intervals")
           or row.get("backfill_warning") for row in results):
        return False
    refreshed = {r["name"] for r in results}
    if any(row.get("name") in refreshed and (row.get("status") == "error"
           or row.get("pending_intervals") or row.get("backfill_warning"))
           for row in previous.get("sources", [])):
        return False

    def visible(report):
        # Publication time and ranking can change even without inserts in this process
        # (another local import, a newly elapsed deadline or an earlier story aging out).
        reading_info = report.get("reading", {})
        fields = ("id", "version", "status", "phase", "matches", "market_responses",
                  "conflicting_sources", "also_reported_by", "lpr_check")
        return (corpus.local(report["cutoff"]).date(), report.get("profile_version"), report.get("rule_version"),
                reading_info.get("latest"), reading_info.get("unavailable"), report.get("watches"),
                [([event.get(field) for field in fields], event.get("ranking", {}).get("path"))
                 for event in report["events"]])

    return visible(previous) == visible(current)


def combine(previous, statuses, names):
    """Retain unaffected feeds on a partial run, including the last good observation."""
    saved = {s["name"]: s for s in previous if s["name"] in names}
    for item in statuses:
        old = saved.get(item["name"], {})
        last_ok = old.get("last_success_at") or (old.get("checked_at") if old.get("status") == "ok" else None)
        if item["status"] == "ok":
            last_ok = item["checked_at"]
        item["last_success_at"] = last_ok
        if not item.get("latest"):
            item["latest"] = old.get("latest")
        if item["name"] == official.BLS:
            # Keep the actual last successful read, including per-series gaps.
            current = {r["series"]: dict(r, observed_at=item["checked_at"]) for r in item.get("metrics", [])}
            for r in old.get("metrics", []):
                newer = current.get(r["series"])
                if not newer or newer["reference"] < r["reference"]:
                    current[r["series"]] = dict(r, retained=True)
                    item["partial"] = True
            item["metrics"] = [current[sid] for sid in official.SERIES if sid in current]
            item["latest"] = max((r["reference"] for r in item["metrics"]), default=None)
        saved[item["name"]] = item
    return [saved[k] for k in names if k in saved]


def is_busy(exc):
    """Recognize only SQLite BUSY/LOCKED, including extended codes such as BUSY_SNAPSHOT."""
    code = getattr(exc, "sqlite_errorcode", None)
    if code is not None:
        return (code & 0xff) in (5, 6)
    # Python < 3.11 has no sqlite_errorcode attribute.
    return str(exc).split(":", 1)[0].lower() in {
        "database is locked", "database is busy", "database table is locked", "database schema is locked"
    }


def update_channel(data, key, until, pace):
    """Pull the newest slice first. Spend at most two extra pages on older gaps.

    A window skipped while the app was closed must not disappear behind the
    newest watermark. Missing windows are recomputed from saved page receipts.
    """
    with corpus.connect(data, key, write=True) as c:
        directory = corpus.location(data, key)
        old = corpus.summary(c)
        latest_end = corpus.local(old["through"]) if old["through"] else None
        lookback = timedelta(days=7 if key == "npr" else 2)
        overlap = timedelta(days=2) if key == "npr" else timedelta(hours=3 if key == "major_news" else 2)
        since = max(until-lookback, min(latest_end or until-lookback, until)-overlap)
        delta = corpus.pull(c, directory, key, since, until, pace, force=True,
                            max_pages=8, attempts=2, timeout=12)
        first = corpus.local(old["earliest_window"]) if old["earliest_window"] else until
        start = max(corpus.research_start(until), min(until-lookback, first))
        # A new channel only needs the initial reading window. Subsequent calls
        # fill historical holes as well, without blocking live news for hours.
        catchup, warning = 0, None

        def remember_page(stats):
            nonlocal catchup
            catchup = stats["articles"]

        try:
            corpus.pull(c, directory, key, start, until, pace, progress=remember_page,
                        max_pages=2, attempts=1, timeout=10, reconcile_from=until-lookback, resume_at=until)
        except corpus.ArchiveError as exc:
            warning = str(exc)
        except sqlite3.OperationalError as exc:
            # save_page commits each receipt separately. A concurrent writer
            # during optional catch-up cannot invalidate the committed feed.
            if not is_busy(exc):
                raise
            warning = "索引正在写入，下次检查时继续补查"
        gaps = corpus.collection_windows(c, key, start, until, until)
        info = corpus.summary(c)
        detail = f"返回 {delta['raw_rows']} 行，新增 {delta['articles']} 条，隔离 {delta['rejected']} 行"
        if catchup:
            detail += f"，另补录 {catchup} 条"
        if gaps:
            detail += f"，仍有 {len(gaps)} 个时段待补查"
        if warning:
            detail += "，回补暂停：" + warning
        return dict(status="ok" if delta["raw_rows"] else "empty", count=delta["articles"],
                    rows=delta["raw_rows"], latest=info["latest"], since=corpus.stamp(since),
                    until=corpus.stamp(until), checked_at=core.now(), backfilled=catchup,
                    pending_intervals=len(gaps), backfill_warning=warning, detail=detail)


def update_broadcast(data, until, pace):
    """Load the latest editions first. Keep a late or empty issue out of completed days."""
    key = corpus.BROADCAST
    midnight = until.replace(hour=0, minute=0, second=0, microsecond=0)
    directory = corpus.location(data, key)
    warning = None
    with corpus.connect(data, key, write=True) as c:
        # Confirm yesterday even after a provisional read. A missing issue tonight
        # must not prevent yesterday's successful receipt from becoming readable.
        checked = corpus.pull(c, directory, key, midnight-corpus.DAY, midnight, pace,
                              force=True, max_pages=1, attempts=2, timeout=12)
        try:
            if until >= midnight + timedelta(hours=22, minutes=35):
                tonight = corpus.pull(c, directory, key, midnight, midnight+corpus.DAY, pace,
                                      force=True, max_pages=1, attempts=2, timeout=12, provisional=True)
                checked["raw_rows"] += tonight["raw_rows"]
            older = corpus.pull(c, directory, key, midnight-7*corpus.DAY, midnight-corpus.DAY,
                                pace, max_pages=2, attempts=1, timeout=10)
            checked["raw_rows"] += older["raw_rows"]
        except corpus.ArchiveError as exc:
            warning = str(exc)
        gaps = list(corpus.missing(c, midnight-7*corpus.DAY, midnight))
    result = broadcast.build(data)
    info = broadcast.inventory(data)
    detail = f"新增 {result['added']} 条整理稿，略过 {result['skipped']} 条空白或过短内容"
    if gaps:
        detail += f"，近七天仍有 {len(gaps)} 个时段待补查"
    if warning:
        detail += "，部分未更新 · " + warning
    return dict(status="ok" if checked["raw_rows"] else "empty", count=result["added"],
                rows=checked["raw_rows"], latest=info["latest"], checked_at=core.now(),
                partial=bool(warning or gaps), pending_intervals=len(gaps),
                backfill_warning=warning, detail=detail)


def collect(store, assets, names, progress=lambda msg: None):
    """Share one in-flight check, with independent results and bounded incremental overlap."""
    collected = []
    data = store.path.parent
    started = core.dt(core.now())
    until = corpus.local(started)
    slots = schedule(started, assets)
    enabled = channels.available(store, bool(sources.secret("TUSHARE_TOKEN")))
    prices = {"行情 " + a["id"] for a in assets if channels.price_allowed(a, enabled)}
    names = [n for n in names if n in prices or n in enabled]
    public_names = (set(names) - set(INFORMATION) - {HOUSING, broadcast.CHANNEL}
                    - set(official.CHANNELS) - set(channels.DOCS))
    instruments = [{k:a[k] for k in ("id","market","currency")} for a in assets]
    next_allowed = [0.]
    pause = threading.Lock()

    def pace():
        with pause:
            delay = next_allowed[0] - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            next_allowed[0] = time.monotonic() + .6

    def public():
        # Never pass portfolio values to any external endpoint.
        capture = governance.Capture(store)
        try:
            with store.connect() as c:
                starts = {row[0]: (corpus.local(row[1])-timedelta(days=5)).date().isoformat()
                          for row in c.execute("SELECT asset_id,max(date) FROM prices GROUP BY asset_id")}
                prior = c.execute("SELECT max(event_date) FROM event_records WHERE source_name='中国人民银行'").fetchone()[0]
            events, prices, fx, statuses = sources.collect(instruments, progress, capture=capture,
                include_corpus=False, names=public_names, price_starts=starts, pboc_since=prior,
                enabled=enabled)
            capture.ingest(events, prices, fx, statuses)
            return statuses, fx
        except Exception as exc:
            capture.fail(type(exc).__name__)
            return [failure(name, exc) for name in public_names], None

    def real_estate():
        # First-time historical rebuilding belongs to the dedicated housing command.
        result = housing_collect.collect(store, progress, discover_pages=1, latest_only=True)
        errors = len(result["errors"])
        return dict(status="error" if errors else "ok", count=len(result["accepted"]),
                    latest=max(result["accepted"], default=None), checked_at=core.now(),
                    detail=f"检查公报，{errors} 项未更新，缺 {len(result['missing'])} 个月")

    def housing_document(kind):
        result = housing_collect.collect_documents(store, {kind})
        errors = result["errors"]
        return dict(status="error" if errors else "ok", count=result["documents_accepted"],
                    checked_at=core.now(), detail=errors[0]["error"] if errors else "已核对官方文件")

    def failure(name, exc):
        detail = str(exc) if isinstance(exc, (corpus.ArchiveError, sources.SourceError)) else (
            "语料索引暂不可读" if isinstance(exc, sqlite3.DatabaseError) else "采集未完成，保留上次数据")
        return dict(name=name, status="error", count=0, detail=detail, checked_at=core.now())

    fx = None
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        tasks = {}
        if public_names:
            tasks[pool.submit(public)] = None
        for name in official.CHANNELS:
            if name in names:
                tasks[pool.submit(official.collect, store, name, instruments if name == official.SEC else [])] = name
        if HOUSING in names:
            tasks[pool.submit(real_estate)] = HOUSING
        for name in names:
            if name in channels.DOCS:
                tasks[pool.submit(housing_document, channels.DOCS[name])] = name
            elif name == broadcast.CHANNEL:
                tasks[pool.submit(update_broadcast, data, until, pace)] = name
            elif name in INFORMATION:
                tasks[pool.submit(update_channel, data, INFORMATION[name], until, pace)] = name
        for task in concurrent.futures.as_completed(tasks):
            name = tasks[task]
            if name is None:
                statuses, fx = task.result()
                collected.extend(statuses)
            else:
                try:
                    collected.append(dict(task.result(), name=name))
                except Exception as exc:
                    collected.append(failure(name, exc))
                progress("已检查 " + name)
    for item in collected:
        item["slot"] = slots[item["name"]].isoformat()
        if item["name"] == official.SEC:
            item["scope"] = core.digest(official.symbols(assets))
    return combine(store.get("source_status", []), collected, slots), fx, collected
