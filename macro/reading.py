"""Read an as-of view of active sources only. Raw text never travels in list queries."""
import copy
import sqlite3
from datetime import timedelta

from . import broadcast, core, corpus, feed, governance, housing_collect, release_facts, signals

NAMES = {"npr": "国家政策法规库", "major_news": "长篇通讯",
         **{"news-" + k: v + "快讯" for k, v in corpus.FLASH.items()}}
DOCS = {"news": 143, "major_news": 195, "npr": 406}


def inventory(data):
    result = []
    for key in corpus.ACTIVE:
        if not (corpus.location(data, key) / "index.sqlite3").exists():
            continue
        try:
            with corpus.connect(data, key) as c:
                stats = corpus.summary(c)
                result.append(dict(stats, key=key, name=NAMES[key]))
        except sqlite3.DatabaseError:
            result.append(dict(key=key, name=NAMES[key], error="索引暂不可读"))
    try:
        edition = broadcast.inventory(data)
        if edition:
            result.append(edition)
    except (sqlite3.DatabaseError, corpus.ArchiveError):
        result.append(dict(key=broadcast.KEY, name=broadcast.LABEL, error="整理稿暂不可读"))
    return result


def source_link(key, original):
    if original:
        # Only change the protocol for the displayed link. The raw URI stays in the index.
        url = original.replace("http://", "https://", 1)
        if core.url_ok(url):
            return url
    return "https://tushare.pro/document/2?doc_id=" + str(DOCS[corpus.api_for(key)])


def make_event(key, row, factors):
    published = corpus.local(row["published"]).replace(tzinfo=core.CN)
    origin = source_link(key, row["url"])
    policy = key == "npr"
    identifier = row["id"].hex()
    title = core.brief(row["title"], 260)
    direct = origin.startswith("https://tushare.pro/document/")
    event = dict(id="article-" + key + "-" + identifier, version=identifier,
                 title=title, country="US" if "美元利率" in factors else "CN",
                 date=published.date().isoformat(), released_at=published.isoformat(),
                 precision="second", kind="policy" if policy else "news",
                 known_at=row["fetched"], first_observed_at=row["fetched"],
                 source_name=row["publisher"], source_url=origin, quote=row["lead"] or title,
                 fact_status="政策原文转引" if policy else "媒体报道",
                 reference="以原发布材料为准", factors=factors, actual=None, forecast=None,
                 corpus=dict(key=key, id=identifier, page=row["page"], pos=row["pos"],
                             flags=row["flags"].split(",") if row["flags"] else []))
    if direct:
        event["source_note"] = "来源未提供原文链接，链接指向 Tushare 接口说明。"
    return event


def candidates(data, profile, cutoff, stats):
    assets = profile["assets"]
    cash = profile.get("selection_mode") == "cash"
    test = signals.retrieval_filter(assets)
    stats.update(scanned=0, retrieved=0, unavailable=[], latest=None, channels=0)
    for key in corpus.ACTIVE:
        if not (corpus.location(data, key) / "index.sqlite3").exists():
            continue
        since = cutoff - timedelta(days=7 if key == "npr" else 2)
        try:
            with corpus.connect(data, key) as c:
                rows = c.execute("""SELECT a.id,a.title,a.lead,a.publisher,a.published,a.url,a.flags,
                                    a.page,a.pos,p.fetched FROM articles a JOIN pages p ON p.id=a.page
                                    WHERE a.published BETWEEN ? AND ? AND p.fetched <= ?
                                    ORDER BY a.published DESC""",
                                 (corpus.stamp(since), corpus.stamp(cutoff),
                                  cutoff.astimezone(core.UTC).isoformat()))
                for row in rows:
                    stats["scanned"] += 1
                    if not stats["latest"] or row["published"] > stats["latest"]:
                        stats["latest"] = row["published"]
                    title = row["title"]
                    text = title + " " + row["lead"][:90]
                    if signals.NOISE.search(title) or (key != "npr" and signals.currency_lookup(title)):
                        continue
                    # A market recap mentioning a company or economic number in passing
                    # is a much weaker signal than the actual subject of a report.
                    factors = signals.classify(title)
                    if not factors and (key == "npr" or (len(title)<20 and signals.DATA.search(title)
                            and not signals.DIRECT_FACT.search(title) and not signals.PRICE.search(title))):
                        factors = signals.classify(text)
                    if not assets and (signals.SINGLE.search(title) or signals.COMPANY_NEWS.search(title)
                                       or signals.FUND_PRODUCT.search(title)):
                        continue
                    if not factors and (not assets or not test(text)):
                        continue
                    if not assets and not cash and factors == ["风险偏好"] and not (
                            signals.MARKET.search(title) or signals.RISK.search(title)):
                        continue
                    e = make_event(key, row, factors)
                    if cash and not signals.cash_theme(e):
                        continue
                    if assets:
                        e["_matches"] = feed.associations(e, assets)
                        if not e["_matches"]:
                            continue
                    # Only leads are scanned. Fetch compressed bodies for the small set
                    # of shortlisted candidates that cannot be measured from the lead.
                    characters = len(row["lead"])
                    if characters == 180:
                        saved = c.execute("SELECT * FROM articles WHERE id=?", (row["id"],)).fetchone()
                        text = corpus.body_text(c, corpus.location(data, key), key, saved)
                        characters = len(text)
                        e["_facts"] = feed.fact_markers(text)
                    e["corpus"]["characters"] = characters
                    stats["retrieved"] += 1
                    yield e
                stats["channels"] += 1
        except (sqlite3.DatabaseError, corpus.ArchiveError):
            stats["unavailable"].append(NAMES[key])
    if broadcast.path(data).is_file():
        today = cutoff.astimezone(core.CN).date()
        try:
            for e in broadcast.events(data, today-timedelta(days=2), today, cutoff):
                stats["scanned"] += 1
                if not assets and not e["factors"]:
                    continue
                if cash and not signals.cash_theme(e):
                    continue
                if assets and not feed.associations(e, assets):
                    continue
                stats["retrieved"] += 1
                yield e
            stats["channels"] += 1
        except (sqlite3.DatabaseError, corpus.ArchiveError):
            stats["unavailable"].append(broadcast.LABEL)


def ranked(store, profile, cutoff):
    """Rank exactly what a reader could know, without saving a report or calling a model."""
    assets = profile["assets"]
    events = []
    candidate_stats = {}
    groups = store.events(cutoff=cutoff)
    statements = {e["date"] for versions in groups.values() for e in versions
                  if e.get("fed_statement") and core.dt(e["known_at"]) <= cutoff
                  and core.dt(e["released_at"]) <= cutoff}
    rate_changes = governance.repo_changes(groups, cutoff)

    def versions_in_scope():
        for versions in groups.values():
            yield versions, False
        for row in candidates(store.path.parent, profile, cutoff, candidate_stats):
            yield [row], True

    for versions, from_index in versions_in_scope():
        usable = sorted(
            [e for e in versions if core.dt(e["known_at"]) <= cutoff],
            key=lambda e: core.dt(e["known_at"]),
        )
        if not usable:
            continue
        facts = [v for v in usable if v.get("actual") is not None]
        # A later refresh of a schedule must not erase a released value.
        # Archive rows are new objects. Only persisted event versions need a copy.
        e = usable[-1].copy() if from_index else copy.deepcopy((facts or usable)[-1])
        if (e["id"].startswith("fed-fomc-") and e.get("date") in statements
                and e.get("actual") is None):
            continue
        if governance.is_excluded(e):
            continue
        competing = [
            v
            for v in usable
            if v.get("actual") is not None
            and v.get("reference") == e.get("reference")
            and v.get("unit") == e.get("unit")
            and v.get("basis") == e.get("basis")
            and v.get("actual") != e.get("actual")
        ]
        if competing and e.get("actual") is not None:
            if any(
                v["source_url"] != e["source_url"] for v in competing
            ) and not e.get("revision_confirmed"):
                e["status"] = "conflict"
                e["fact_status"] = "来源冲突"
                e["conflicting_sources"] = [
                    {
                        "source_url": v["source_url"],
                        "source_name": v["source_name"],
                        "quote": v["quote"],
                    }
                    for v in competing
                ] + [
                    {
                        "source_url": e["source_url"],
                        "source_name": e["source_name"],
                        "quote": e["quote"],
                    }
                ]
            else:
                e["fact_status"] = "修订"
        if not core.in_window(e, cutoff):
            continue
        if e.get("kind") in ("policy", "news") and e.get("released_at") and core.dt(e["released_at"]) > cutoff:
            continue
        if not from_index:
            if e.get("kind") == "news" and signals.currency_lookup(e["title"]):
                continue
            # Ordinary imports cannot select a local archive file or inject precomputed matches.
            for field in ("corpus", "_matches", "_facts", "repo_changes", "lpr_check"):
                e.pop(field, None)
            if e["id"] in rate_changes:
                e.update(repo_changes=rate_changes[e["id"]], material_change=True)
            e["quote"] = governance.clean_content(e["quote"])
            if e.get("kind") == "news" and e["source_name"].startswith("Tushare"):
                e["factors"] = signals.classify(e["title"] + " " + e["quote"][:90])
        matches = e.pop("_matches") if from_index and "_matches" in e else feed.associations(e, assets)
        if (assets or e.get("sec_tickers")) and not matches:
            continue
        if profile.get("selection_mode") == "cash" and not signals.cash_theme(e):
            continue
        ranking = feed.rank(e, profile, matches, cutoff)
        e.update(score=ranking["total"], ranking=ranking, matches=matches, phase=core.phase(e, cutoff))
        match_ids = {m["id"] for m in matches}
        weights = [a.get("weight") for a in assets if a["id"] in match_ids]
        e["related_weight"] = (sum(weights) if weights and None not in weights
                               and profile.get("weight_scope") != "watchlist" else None)
        e["evidence_strength"] = (
            "不足"
            if not matches or not all(a["confirmed"] for a in matches)
            or e.get("status") == "conflict"
            else "有限"
        )
        e["evidence_reason"] = (
            "资产标签映射与单一来源机制解释；没有验证过的因果模型或预测胜率"
        )
        if e.get("released_at") and core.dt(e["released_at"]) > cutoff:
            e["actual"] = None
        e["surprise"] = core.surprise(e.get("actual"), e.get("forecast"), e)
        e["versions"] = [
            {
                "version": v["version"],
                "known_at": v["known_at"],
                "quote": v["quote"],
                "actual": v.get("actual"),
                "forecast": v.get("forecast"),
                "fact_status": v.get("fact_status"),
                "released_at": v.get("released_at"),
            }
            for v in usable
        ]
        e["market_responses"] = []
        events.append(e)
    days = {e["date"] for e in events if release_facts.lpr(e)}
    unique = feed.shortlist(events, lpr_evidence=housing_collect.lpr_evidence(store, days, cutoff))
    return unique, candidate_stats


def get_article(data, key, identifier, *, original=False):
    if key not in corpus.ACTIVE or not isinstance(identifier, str) or len(identifier) != 40:
        raise ValueError("未知语料")
    with corpus.connect(data, key) as c:
        row = c.execute("""SELECT a.*,p.fetched,p.sha256,p.cleaner FROM articles a
                           JOIN pages p ON p.id=a.page WHERE a.id=?""", (bytes.fromhex(identifier),)).fetchone()
        if not row:
            raise ValueError("语料不存在")
        if original:
            source, _ = corpus.source_item(c, corpus.location(data, key), key, row)
            field = "content_html" if key == "npr" else "content"
            return row, str(source.get(field) or "")
        return row, corpus.body_text(c, corpus.location(data, key), key, row)


def expand(data, e):
    info = e["corpus"]
    row, body = get_article(data, info["key"], info["id"])
    e["quote"] = body[:12000] or e["title"]
    info["sha256"] = row["sha256"]
    info["truncated"] = len(body) > len(e["quote"])
    e["versions"][0]["quote"] = e["quote"]
    return e


def browse(data, key, day, query="", page=1):
    """Single-day indexed search so the browser never scans or receives the whole archive."""
    from datetime import date
    if key == broadcast.KEY and broadcast.path(data).is_file():
        return broadcast.browse(data, day, query, page)
    if key not in corpus.ACTIVE or not 1 <= page <= 100000 or len(query) > 120:
        raise ValueError("语料查询参数无效")
    start = date.fromisoformat(day)
    end = start + timedelta(days=1)
    args = [start.isoformat(), end.isoformat()]
    condition = " WHERE published >= ? AND published < ?"
    if query:
        condition += " AND (instr(lower(title), lower(?)) OR instr(lower(lead), lower(?)))"
        args.extend([query, query])
    with corpus.connect(data, key) as c:
        c.execute("BEGIN")
        total = c.execute("SELECT count(*) FROM articles" + condition, args).fetchone()[0]
        lo, hi = map(corpus.local, (start.isoformat(), end.isoformat()))
        gaps = list(corpus.missing(c, lo, hi))
        checked = "unseen" if not total and gaps == [(lo, hi)] else "partial" if gaps else "checked"
        # Only state a cutoff when the entire prefix of this day was covered.
        through = corpus.stamp(gaps[0][0]) if len(gaps) == 1 and lo < gaps[0][0] and gaps[0][1] == hi else None
        empty = None
        if not total:
            before = c.execute("SELECT max(published) FROM articles WHERE published<?", (args[0],)).fetchone()[0]
            after = c.execute("SELECT min(published) FROM articles WHERE published>=?", (args[1],)).fetchone()[0]
            empty = dict(coverage=checked, previous=before and before[:10], following=after and after[:10])
        pages = max(1, (total+24)//25)
        page = min(page, pages)
        rows = c.execute("""SELECT lower(hex(id)) AS id,published,publisher,title,flags
                            FROM articles""" + condition + " ORDER BY published DESC,id LIMIT 25 OFFSET ?",
                         [*args, (page-1)*25]).fetchall()
    return dict(rows=[dict(r) for r in rows], page=page, pages=pages, total=total, key=key, day=day,
                coverage=checked, through=through, empty=empty)


def detail(data, key, identifier, *, original=False):
    if key == broadcast.KEY and not original and broadcast.path(data).is_file():
        return broadcast.detail(data, identifier)
    row, text = get_article(data, key, identifier, original=original)
    if original:
        # Manual local comparison only. Never return the API envelope or neighbouring rows.
        return dict(source_text=text[:60000], truncated=len(text)>60000, digest=row["sha256"], position=row["pos"])
    return dict(title=row["title"], published=row["published"], publisher=row["publisher"],
                known_at=row["fetched"], content=text[:60000], truncated=len(text)>60000,
                url=source_link(key, row["url"]), cleaner=row["cleaner"], digest=row["sha256"],
                flags=row["flags"].split(",") if row["flags"] else [], position=row["pos"])
