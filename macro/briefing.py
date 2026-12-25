"""Cross-event research from bounded, local, time-stamped evidence.

Market news is independent of the watchlist. Month/year views re-apply today's
saved watchlist to the period, never infer historical holdings or portfolio P/L.
"""
from collections import Counter
from datetime import date, datetime, timedelta
import calendar
import json
import re
import sqlite3

from . import article_layout, core, corpus, feed, governance, housing, investor_selection as selection
from . import broadcast, portfolio, reading, signals

PERIODS = {"day": "当日市场", "month": "月度组合", "year": "年度组合"}
LIMITS = {"day": 400, "month": 120, "year": 48}
MAX_ITEMS = {"day": 6, "month": 8, "year": 12}
MARKET = re.compile("银行间|国债|股指|沪指|沪深|上证|深证|创业板指|两市|三大指数|恒生|离岸人民币|汇率|"
                    "标普500|纳指|道指|美债|美元指数|黄金|原油|利率|流动性|就业数据|PMI|CPI|PCE|GDP", re.I)


def bounds(period, anchor, cutoff):
    today = cutoff.astimezone(core.CN).date()
    if (not isinstance(period, str) or period not in PERIODS or not isinstance(anchor, str)
            or (anchor and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", anchor))):
        raise ValueError("请选择日期、月份或年度")
    try:
        day = date.fromisoformat(anchor) if anchor else today
    except ValueError:
        raise ValueError("请选择有效日期") from None
    start = day if period == "day" else day.replace(day=1, month=1 if period == "year" else day.month)
    if start.year < 2006 or start > today:
        raise ValueError("选择范围应在 2006 年至本期截止日之间")
    end = (day if period == "day" else date(day.year, 12, 31) if period == "year"
           else day.replace(day=calendar.monthrange(day.year, day.month)[1]))
    return start, min(today, end)


def slices(start, end, period):
    """One day, seven-day intervals or calendar months. No unbounded archive scans."""
    while start <= end:
        last = (end if period == "day" else start + timedelta(days=6) if period == "month"
                else start.replace(day=calendar.monthrange(start.year, start.month)[1]))
        yield start, min(last, end)
        start = last + timedelta(days=1)


def _bulletins(store, start, end, cutoff, preview):
    # Match the expression in events_by_day for a bounded SQLite range lookup.
    expr = "substr(coalesce(json_extract(body,'$.scheduled_at'),json_extract(body,'$.released_at'),json_extract(body,'$.date'),''),1,10)"
    saved, conflicts = {}, set()
    with store.connect() as db:
        data = db.execute("SELECT body FROM events WHERE " + expr + " BETWEEN ? AND ? ORDER BY rowid",
                          ((start - timedelta(days=1)).isoformat(), (end + timedelta(days=1)).isoformat()))
        for row in data:
            e = json.loads(row["body"])
            if (bool(e.get("example")) != preview or governance.is_excluded(e) or
                    e.get("kind") == "housing" or e.get("imported") or e.get("corpus") or
                    not (e.get("released_at") or e.get("accepted_at")) or core.dt(e["known_at"]) > cutoff):
                continue
            published = core.dt(e.get("released_at") or e["accepted_at"])
            if not start <= published.astimezone(core.CN).date() <= end or published > cutoff:
                continue
            old = saved.get(e["id"])
            if (old and old.get("actual") is not None and e.get("actual") is not None
                    and old.get("actual") != e["actual"] and old["source_url"] != e["source_url"]
                    and not e.get("revision_confirmed")):
                conflicts.add(e["id"])
            if old is None or core.dt(old["known_at"]) <= core.dt(e["known_at"]):
                saved[e["id"]] = e
    for e in saved.values():
        if e["id"] not in conflicts and e.get("status") != "conflict" and not e.get("conflicting_sources"):
            yield e
    releases = [r for r in housing.release_rows(store, cutoff.isoformat())
                if start.isoformat() <= r["published_at"][:10] <= end.isoformat()]
    for e in housing.calendar_events(store, cutoff.isoformat(), [], releases=releases):
        if bool(e.get("example")) != preview or not (preview or e["housing_official"]):
            continue
        info = e["housing_counts"]
        if not info:
            continue
        e["quote"] = "。".join(f"{r['name']}环比上涨{r['up']}城、持平{r['flat']}城、下降{r['down']}城、缺值{r['missing']}城" for r in info)
        e["factors"] = ["中国需求"]
        yield e


def _strata(windows, period, cutoff):
    """Cover the beginning and middle too, even on a very active newswire."""
    for first, last in windows:
        start = datetime.combine(first, datetime.min.time(), core.CN)
        stop = min(datetime.combine(last + timedelta(days=1), datetime.min.time(), core.CN),
                   cutoff.astimezone(core.CN).replace(microsecond=0) + timedelta(seconds=1))
        for i in range(4):
            a, b = (start + (stop-start)*n/4 for n in (i, i+1))
            if a.replace(microsecond=0) < b.replace(microsecond=0):
                yield a.strftime("%Y-%m-%d %H:%M:%S"), b.strftime("%Y-%m-%d %H:%M:%S"), LIMITS[period]//4


def _headlines(store, windows, period, cutoff, stats):
    data = store.path.parent
    intervals = list(_strata(windows, period, cutoff))
    for key in corpus.ACTIVE:
        if not (corpus.location(data, key) / "index.sqlite3").is_file():
            continue
        try:
            with corpus.connect(data, key) as db:
                db.execute("PRAGMA busy_timeout=350")
                for first, stop, limit in intervals:
                    rows = db.execute("""SELECT a.id, a.title, a.published, a.publisher, a.url, a.flags,
                                      a.page, a.pos, p.fetched FROM articles a JOIN pages p ON p.id=a.page
                                      WHERE a.published>=? AND a.published<? ORDER BY a.published DESC LIMIT ?""",
                                      (first, stop, limit))
                    for row in rows:
                        if (core.dt(row["fetched"]) > cutoff or corpus.local(row["published"]).replace(tzinfo=core.CN) > cutoff
                                or "新闻联播" in row["publisher"]):
                            continue
                        item = dict(row, lead="")
                        yield reading.make_event(key, item, signals.classify(row["title"]))
                stats["channels"] += 1
        except (ValueError, sqlite3.DatabaseError, corpus.ArchiveError, OSError):
            stats["partial"].append(reading.NAMES[key])


def _prices(store, assets, start, end, cutoff, preview):
    result = []
    for asset in assets:
        code = asset["id"]
        with store.connect() as db:
            rows = db.execute("SELECT body FROM prices WHERE asset_id=? AND date BETWEEN ? AND ? ORDER BY date,rowid",
                              (code, start.isoformat(), end.isoformat()))
            observed = {}
            for row in rows:
                p = json.loads(row["body"])
                if (bool(p.get("example")) == preview and core.dt(p["available_at"]) <= cutoff
                        and core.dt(p["close_at"]) <= cutoff and p["currency"] == asset["currency"]):
                    observed[p["date"]] = p
        item = dict(id=code, name=asset["name"], days=len(observed), currency=asset["currency"])
        if observed:
            series = list(observed.values())
            a, b = series[0], series[-1]
            item.update(first=a["date"], last=b["date"], start=a["close"], end=b["close"],
                        adjustment=b["adjustment"], url=b["source_url"])
            if len(series) > 1 and all(p["source_url"] == b["source_url"] and p.get("source_name") == b.get("source_name")
                                       and p["adjustment"] == "adjusted"
                                       and not p.get("corporate_action") for p in series):
                item["change"] = f'{b["close"]/a["close"]-1:+.2%}'
        result.append(item)
    return result


def _collect(store, report, period, windows, cutoff, preview):
    profile = report["profile"]
    assets = profile["assets"]
    cash = period != "day" and profile.get("selection_mode") == "cash"
    candidates, days = [], set()
    stats = dict(channels=0, partial=[], scanned=0, limit=LIMITS[period])
    prefilter = signals.retrieval_filter(assets)
    start, end = windows[0][0], windows[-1][1]

    def available():
        yield from _bulletins(store, start, end, cutoff, preview)
        if not preview:
            yield from _headlines(store, windows, period, cutoff, stats)
            if broadcast.path(store.path.parent).is_file():
                try:
                    for story in broadcast.events(store.path.parent, start, end, cutoff):
                        if story["factors"] or (assets and prefilter(story["title"])):
                            yield story
                    stats["broadcast"] = True
                except (corpus.ArchiveError, sqlite3.DatabaseError):
                    stats["partial"].append(broadcast.LABEL)

    for e in available():
        stats["scanned"] += 1
        title = e["title"]
        if (signals.NOISE.search(title) or signals.EDITORIAL.search(title) or signals.currency_lookup(title)
                or governance.is_excluded(e) or not title.strip()):
            continue
        subject = feed.normalized_title(title)
        if e.get("sec_tickers") and not assets:
            continue
        stamp = e.get("released_at") or e.get("accepted_at")
        at = core.dt(stamp).astimezone(core.CN) if stamp else None
        day = at.date() if at else date.fromisoformat(e["date"])
        slot = next((i for i, (a, b) in enumerate(windows) if a <= day <= b), None)
        if slot is None or not subject:
            continue
        if cash and not signals.cash_theme(e):
            continue
        if assets and not e.get("sec_tickers") and not e["factors"] and not prefilter(title):
            continue
        matches = feed.associations(e, assets) if assets else []
        if assets and not matches:
            continue
        if not assets and e.get("corpus") and not e["factors"] and not MARKET.search(title):
            continue
        if not assets and (signals.SINGLE.search(title) or signals.COMPANY_NEWS.search(title)
                           or signals.FUND_PRODUCT.search(title)):
            continue
        days.add(day)
        topic = selection.topic(e)
        region = selection.subject(e)[0]
        named = [m["name"] for m in matches if m.get("basis") == "企业点名"]
        story = signals.kind_of_story(title, "", e["factors"])
        quality = feed.source_type(e)[1] + (25 if named else 0) + (5 if signals.NUMBER.search(title) else 0)
        if story in ("预期或观点", "例行操作"):
            quality -= 8
        public = governance.clean_content(e["quote"])[:120] if not (e.get("corpus") or e.get("broadcast")) else ""
        # Never transfer a full news story, personal fields or links as model context.
        item = dict(title=title[:160], segment=windows[slot][0].isoformat(), published=(at or day).isoformat(), publisher=e["source_name"][:80],
                    kind=story, topic=topic, region=region, names=named[:4],
                    factors=e["factors"], excerpt=public, url=e["source_url"])
        if e.get("corpus"):
            item.update(source=e["corpus"]["key"], article=e["corpus"]["id"])
        elif e.get("broadcast"):
            item.update(source=broadcast.KEY, article=e["broadcast"])
        else:
            item["_event"] = e
        if e.get("accepted_at"):
            item["publisher"] += " · EDGAR 受理时间"
        # Link prices to the selected evidence, without guessing that a price move
        # was caused by an article or treating a factor as a direct company mention.
        if matches:
            item["links"] = {m["id"]: m.get("basis") or "、".join(m["factors"]) or "主题关联"
                             for m in matches}
        candidates.append((quality, item["published"], slot, subject, item))

    # Each part of the interval gets a turn. Penalise duplicate topics/sources within a pass.
    candidates.sort(key=lambda t: (t[0], t[1], t[3]), reverse=True)
    selected, topics, sources, slots, taken = [], Counter(), Counter(), Counter(), set()
    for _ in range(MAX_ITEMS[period]):
        eligible = (row for row in candidates if row[3] not in taken)
        best = max(eligible, default=None, key=lambda row: (
            -slots[row[2]], row[0]-topics[row[4]["topic"]]*6-sources[row[4]["publisher"]]*3, row[1]))
        if not best:
            break
        score, _, slot, title, item = best
        taken.add(title)
        slots[slot] += 1
        topics[item["topic"]] += 1
        sources[item["publisher"]] += 1
        row = dict(item, id="L" + str(len(selected)+1))
        event = row.pop("_event", None)
        if event and event.get("kind") != "housing":
            # Reconstruct tables only for this small, selected sample. Raw HTML
            # stays local and is never sent to a model or mounted in the page.
            layout = article_layout.layout(store, event, cutoff)
            if layout.get("parts") and len(json.dumps(layout, ensure_ascii=False)) <= 24000:
                row["layout"] = layout
        selected.append(row)
    stats.update(days=len(days), slots=len(slots), windows=len(windows), candidates=len(candidates))
    return selected, stats


def _methods(rows, profile, period):
    assets = profile["assets"]
    markets = {a["market"] for a in assets}
    topics = Counter(r["topic"] for r in rows)
    key = topics.most_common(1)[0][0] if topics else "cycle"
    if period != "day" and profile.get("selection_mode") == "cash":
        key = "cash"
    if assets and len(assets) == 1 and key == "business":
        industry = (assets[0].get("industry") or "") + assets[0]["name"]
        key = next((k for k, pattern in selection.INDUSTRY if re.search(pattern, industry)), key)
    regions = Counter(r["region"] for r in rows)
    lead = "US" if regions["US"] > regions["CN"] else "CN"
    if any(portfolio.china_listing(a) for a in assets):
        market, label = "both", "含美股中概股"
    elif markets == {"A"}:
        market, label = "CN", "A 股组合"
    elif markets == {"US"}:
        market, label = "US", "美股组合"
    elif markets:
        market, label = "both", "港股或跨市场组合"
    else:
        market = next(iter(regions)) if len(regions) == 1 else "both"
        label = {"CN": "中国市场", "US": "海外市场", "both": "跨市场"}[market]
    return dict(id="", market=market, reason=label, theme=selection.ORDERS[key][0],
                styles=selection.order(key, market, lead))


def build(store, report, period, anchor="", *, preview=False):
    cutoff = core.dt(report["cutoff"])
    start, end = bounds(period, anchor, cutoff)
    windows = list(slices(start, end, period))
    # Resolve the scope once for retrieval, prices, the roster and model materials.
    assets = [] if period == "day" else portfolio.selected(report["profile"])
    report = dict(report, profile=dict(report["profile"], assets=assets))
    rows, stats = _collect(store, report, period, windows, cutoff, preview)
    prices = _prices(store, assets, start, end, cutoff, preview)
    for p in prices:
        p["links"] = [dict(id=r["id"], basis=r["links"][p["id"]]) for r in rows
                      if p["id"] in r.get("links", {})]
    route = _methods(rows, report["profile"], period)
    groups = Counter(f for r in rows for f in r["factors"])
    topics = [selection.ORDERS[k][0] for k, _ in Counter(r["topic"] for r in rows).most_common(3)]
    focus = [k for k, _ in groups.most_common(3)]
    if not rows:
        lead = "这个时段未找到可核对的相关消息。试试上一期，或检查本机数据覆盖。"
    elif len(rows) == 1:
        lead = "目前只有一条相关材料，暂不生成跨事件判断。"
    else:
        lead = "本期材料涉及" + "、".join(topics[:2]) + "。"
        if assets:
            lead += f"关注的 {len(assets)} 只证券中，{sum(bool(p['links']) for p in prices)} 只匹配到材料，"
            lead += f"{sum('change' in p for p in prices)} 只可比较复权收盘价。"
    if period == "day":
        name = "当日市场"
    elif assets:
        name = PERIODS[period]
    else:
        name = "现金安排" if report["profile"].get("selection_mode") == "cash" else "市场概览"
    title = { "day": start.isoformat(), "month": start.strftime("%Y-%m"), "year": str(start.year)}[period] + " · " + name
    period_data = dict(period=period, start=start.isoformat(), end=end.isoformat(), rows=rows,
                       prices=prices, stats=stats, topics=topics, lead=lead, title=title, name=name,
                       factors=focus)
    period_data["ready"] = len(rows) >= 2 and (len(windows) == 1 or stats["slots"] >= 2)
    if len(rows) >= 2 and not period_data["ready"]:
        period_data["lead"] = "相关材料集中在同一个时段，暂不据此判断整段变化。"
    period_data["event_id"] = "brief-" + core.digest([report["id"], period_data, route])
    return period_data, route


def target(data):
    return dict(id="", name=data["name"], role="", basis="跨事件研究", factors=data["factors"],
                confirmed=False, note=data["lead"], horizon="")


def materials(data):
    """Allowlist only the visible news sample and comparable prices, without profile metadata."""
    summary = dict(title=data["title"], start=data["start"], end=data["end"],
                   scope="本机新闻与公告抽样，可能缺失时段，不代表完整市场",
                   coverage={k:data["stats"][k] for k in ("days","slots","windows")})
    if data["period"] != "day":
        summary["watchlist"] = [p["name"][:80] for p in data["prices"]]
        summary["comparisons"] = [
            {k:p[k] for k in ("name","first","last","change","currency")}
            for p in data["prices"] if "change" in p]
    result = {"E": summary}
    for row in data["rows"]:
        item = {k:row[k] for k in ("title","published","publisher","kind","excerpt","names","factors","segment")}
        if row.get("links"):
            item["connections"] = [dict(name=p["name"][:80], reason=row["links"][p["id"]])
                                   for p in data["prices"] if p["id"] in row["links"]][:8]
        result[row["id"]] = item
    return result
