"""Public US releases, statistical observations and company filings."""
import json
import re
import time
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from . import core

FED = "美联储公告"
BLS = "BLS 统计数据"
SEC = "SEC 公司披露"
CHANNELS = (FED, BLS, SEC)
NY = ZoneInfo("America/New_York")


def valid_contact(contact):
    return bool(isinstance(contact, str) and len(contact) <= 254 and
                re.fullmatch(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}", contact))


# Each switch is independent. Existing calendars and H.10 are opt-in as well.
OPTIONS = {
    FED: ("美联储公告", "货币政策、银行监管 · 每 5 分钟"),
    BLS: ("BLS 统计数据", "CPI、非农、失业率 · 美东发布时段加查"),
    SEC: ("SEC 公司披露", "仅查询关注的美股与中概股 · 每 15 分钟"),
    "Fed 日历": ("美联储会议日历", "FOMC 会议 · 每日"),
    "BLS 日历": ("BLS 发布日历", "美国就业与 CPI 日程"),
    "BEA 日历": ("BEA 发布日历", "美国经济分析局日程 · 每日"),
    "H.10 汇率": ("美联储 H.10 汇率", "美元兑在岸人民币 · 延迟日值"),
}
FEEDS = ("https://www.federalreserve.gov/feeds/press_all.xml",
         "https://www.federalreserve.gov/feeds/press_monetary.xml")
FED_LINK = re.compile(r"https://www\.federalreserve\.gov/newsevents/pressreleases/((monetary|bcreg)\d{8}[a-z])\.htm")
BLS_API = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
SERIES = {
    "CUUR0000SA0": ("CPI 同比", "未季调 · 城市消费者综合指数", "%", 12),
    "CES0000000001": ("非农就业月增减", "季调 · 非农就业总人数之差", "千人", 1),
    "LNS14000000": ("失业率", "季调 · 16 岁及以上", "%", 0),
}
TICKERS = "https://www.sec.gov/files/company_tickers.json"
FILINGS = {"10-K": "年度报告", "10-Q": "季度报告", "8-K": "重要事项报告",
           "6-K": "境外发行人报告", "20-F": "境外发行人年度报告或注册文件",
           "40-F": "加拿大发行人年度报告或注册文件"}
SEC_BATCH = 8


def symbols(assets):
    return sorted({a["id"].upper().replace(".", "-") for a in assets
                   if a["market"] == "US" and re.fullmatch(r"[A-Za-z][A-Za-z0-9.\-]{0,14}", a["id"])})


def ready(store, name, at, assets):
    """Provider limits apply to manual updates as well as to foreground checks."""
    from . import sources
    if name == SEC:
        if not symbols(assets) or not valid_contact(sources.secret("SEC_CONTACT")):
            return False
    if name not in CHANNELS:
        return True
    gate = store.get("official_gate:" + name, {})
    if gate.get("until") and at < core.dt(gate["until"]):
        return False
    if name == BLS:
        return sum(core.dt(t) > at - timedelta(days=1) for t in gate.get("attempts", ())) < 24
    return True


def _reserve(store, name, at, denied=False):
    gate = store.get("official_gate:" + name, {})
    if name == BLS and not denied:
        gate["attempts"] = [t for t in gate.get("attempts", ()) if core.dt(t) > at-timedelta(days=1)]
        gate["attempts"].append(at.isoformat())
    delay = timedelta(days=1) if denied else timedelta(seconds={SEC: 60, FED: 30, BLS: 300}[name])
    gate["until"] = (at + delay).isoformat()
    store.put("official_gate:" + name, gate)


def _json(text):
    from .sources import SourceError
    try:
        result = json.loads(text.lstrip("\ufeff"))
    except (TypeError, ValueError):
        raise SourceError("未取得有效 JSON，已保留上次资料") from None
    if not isinstance(result, dict):
        raise SourceError("官方接口的返回结构发生变化")
    return result


def fed_rows(text, at):
    """Use only the release feed's publication time. Ignore arbitrary links and future items."""
    from .sources import SourceError, clean
    if re.search(r"<!DOCTYPE|<!ENTITY", text, re.I):
        raise SourceError("公告源含不支持的 XML 声明")
    try:
        items = ElementTree.fromstring(text.lstrip("\ufeff")).findall("./channel/item")
    except ElementTree.ParseError:
        raise SourceError("美联储订阅源格式变化") from None
    rows = []
    valid = False
    for item in items[:100]:
        url = (item.findtext("link") or "").strip()
        match = FED_LINK.fullmatch(url)
        if not match:
            continue
        title = clean(item.findtext("title"))[:260]
        try:
            moment = parsedate_to_datetime((item.findtext("pubDate") or "").strip())
            if moment.tzinfo is None or moment > at or not title:
                continue
        except (ValueError, TypeError, OverflowError):
            continue
        valid = True
        if moment < at-timedelta(days=90):
            continue
        policy = match[2] == "monetary"
        statement = "issues FOMC statement" in title
        name = ("美联储发布 FOMC 声明" if statement else
                "美联储发布经济预测" if "release economic projections" in title else
                "美联储公布 FOMC 会议纪要" if "Minutes of the Federal Open Market Committee" in title else
                ("美联储货币政策" if policy else "美联储银行监管") + " · " + title)
        summary = clean(item.findtext("description") or "")
        excerpt = title + (("\n" + summary) if summary and summary != title else "")
        rows.append(dict(id="us-fed-" + match[1], title=name, country="US", kind="policy",
                         source_name=FED, source_url=url, quote=excerpt[:10000],
                         date=moment.astimezone(NY).date().isoformat(),
                         released_at=moment.astimezone(core.UTC).isoformat(), precision="minute",
                         fed_statement=statement, fact_status="官方公告索引", known_at=at.isoformat(),
                         factors=["美元利率", "人民币汇率", "风险偏好"] if policy else []))
    if not valid:
        raise SourceError("未解析到可核验的美联储公告及发布时间")
    return rows


def fed_excerpt(text):
    soup = BeautifulSoup(text, "html.parser")
    main = soup.select_one("#article") or soup.select_one("main")
    if not main:
        return ""
    paragraphs = []
    for p in main.select("div.col-sm-8 > p, div.col-md-8 > p"):
        if "releaseTime" in (p.get("class") or []) or p.find_parent(class_="heading"):
            continue
        line = " ".join(p.stripped_strings)
        if line.startswith(("For media inquiries", "For release at", "For immediate release")):
            break
        if line:
            paragraphs.append(line)
    return "\n".join(paragraphs)[:3800]


def fed(store, fetch, at):
    from .sources import SourceError
    rows, errors = {}, []
    for url in FEEDS:
        try:
            for row in fed_rows(fetch(url), at):
                rows[row["id"]] = row
        except SourceError as exc:
            errors.append(str(exc))
            if _denied(exc):
                _reserve(store, FED, at, denied=True)
                break
    if not rows and errors:
        raise SourceError(errors[0])
    ordered = sorted(rows.values(), key=lambda e: e["released_at"], reverse=True)
    # Keep a previously verified excerpt even when the detail page is unavailable.
    # A changed feed entry remains a new version. No arbitrary URL from HTML is followed.
    remaining = 0 if any(_denied(e) for e in errors) else 3
    for e in ordered:
        with store.connect() as db:
            prior = db.execute("SELECT body FROM events WHERE id=? ORDER BY rowid DESC LIMIT 1",
                               (e["id"],)).fetchone()
        old = json.loads(prior[0]) if prior else {}
        e["index_digest"] = core.digest([e["title"], e["quote"], e["released_at"]])
        if old.get("index_digest") == e["index_digest"] and old.get("fact_status") == "官方原文节选":
            e.update(quote=old["quote"], fact_status=old["fact_status"])
        elif remaining and (e["fed_statement"] or core.dt(e["released_at"]) >= at-timedelta(days=7)):
            remaining -= 1
            try:
                excerpt = fed_excerpt(fetch(e["source_url"]))
                if excerpt:
                    e.update(quote=excerpt, fact_status="官方原文节选")
            except SourceError as exc:
                # The feed entry is usable. Do not keep probing a blocked origin.
                if _denied(exc):
                    _reserve(store, FED, at, denied=True)
                    errors.append(str(exc))
                    remaining = 0
    detail = f"货币政策及银行监管 {len(ordered)} 条，含原文节选 {sum(e['fact_status']=='官方原文节选' for e in ordered)} 条"
    if errors:
        detail += "，部分资料未更新 · " + errors[0]
    return ordered, dict(detail=detail, partial=bool(errors))


def month_before(period, months):
    y, m = map(int, period.split("-"))
    y, m = divmod(12*y + m-1-months, 12)
    return f"{y:04d}-{m+1:02d}"


def bls_metrics(text):
    """BLS v1 exposes a reference month, not a release timestamp or a vintage history."""
    from .sources import SourceError
    data = _json(text)
    if data.get("status") != "REQUEST_SUCCEEDED":
        raise SourceError("BLS 请求未成功，请检查免费额度或稍后重试")
    indexed = {s["seriesID"]: s.get("data", []) for s in (data.get("Results") or {}).get("series", [])
               if isinstance(s, dict) and s.get("seriesID") in SERIES}
    metrics = []
    for sid, (name, basis, unit, lag) in SERIES.items():
        rows = {}
        for row in indexed.get(sid, []):
            if not re.fullmatch(r"M(0[1-9]|1[0-2])", str(row.get("period", ""))):
                continue
            if not re.fullmatch(r"\d{4}", str(row.get("year", ""))):
                continue
            period = str(row["year"]) + "-" + row["period"][1:]
            if period in rows:
                raise SourceError("BLS 返回重复月份，暂不计算")
            rows[period] = row
        if not rows:
            continue
        period = max(rows)
        previous = month_before(period, lag)
        try:
            value = Decimal(str(rows[period]["value"]))
            base = Decimal(str(rows[previous]["value"]))
            if not value.is_finite() or not base.is_finite() or not (0 <= value <= 10**9 and 0 <= base <= 10**9):
                continue
            if (lag and (base == 0 or value == 0)) or (not lag and value > 100):
                continue
            if lag == 12:
                change = (value/base-1)*100
                display = f"{change:+.1f}"
            elif lag:
                display = f"{value-base:+f}"
            else:
                display = f"{value:.1f}"
        except (InvalidOperation, KeyError, TypeError, ValueError):
            continue  # A missing month must not silently shift the comparison by a month.
        provisional = any(f.get("code") == "P" for key in {period, previous}
                          for f in rows[key].get("footnotes") or [] if isinstance(f, dict))
        metrics.append(dict(series=sid, name=name, basis=basis, unit=unit, display=display,
                            reference=period, preliminary=provisional, value=str(value),
                            compare_month=previous if lag else None, compare_value=str(base) if lag else None,
                            source_url="https://data.bls.gov/timeseries/" + sid))
    if not metrics:
        raise SourceError("BLS 数据缺少有效统计月份或可比基数")
    return metrics


def bls(fetch):
    metrics = bls_metrics(fetch(BLS_API, {"seriesid": list(SERIES)}))
    return [], dict(metrics=metrics, latest=max(x["reference"] for x in metrics),
                    partial=len(metrics) < len(SERIES),
                    detail=f"已核对 {len(metrics)}/3 项月度指标，按统计期展示")


def sec_index(text):
    from .sources import SourceError
    out = {}
    for value in _json(text).values():
        if not isinstance(value, dict):
            continue
        ticker = str(value.get("ticker", "")).upper().replace(".", "-")
        cik = str(value.get("cik_str", ""))
        if re.fullmatch(r"[A-Z][A-Z0-9\-]{0,14}", ticker) and re.fullmatch(r"\d{1,10}", cik) and int(cik):
            key = cik.zfill(10)
            if ticker in out and out[ticker] != key:
                raise SourceError("SEC 证券代码存在多个 CIK，暂缓匹配")
            out[ticker] = key
    if not out:
        raise SourceError("无法解析 SEC 发行人目录")
    return out


def sec_rows(text, cik, wanted, at):
    """Join parallel arrays by their original index. EDGAR acceptance is not publication."""
    from .sources import SourceError
    data = _json(text)
    tickers = sorted({x.upper().replace(".", "-") for x in data.get("tickers") or [] if isinstance(x, str)})
    if not re.fullmatch(r"\d{10}", cik) or str(data.get("cik", "")).zfill(10) != cik or not wanted.intersection(tickers):
        raise SourceError("SEC 发行人代码与关注证券不一致")
    recent = (data.get("filings") or {}).get("recent") or {}
    fields = ("form", "filingDate", "accessionNumber", "acceptanceDateTime")
    if (not all(isinstance(recent.get(x), list) for x in fields) or
            len({len(recent[x]) for x in fields}) != 1):
        raise SourceError("SEC 申报字段不完整或列长不一致")
    company = str(data.get("name") or cik)[:120]
    rows, seen = [], set()
    rejected = 0
    for i, form in enumerate(recent["form"]):
        if not isinstance(form, str) or form.removesuffix("/A") not in FILINGS:
            continue
        try:
            filed = date.fromisoformat(recent["filingDate"][i])
            if filed < (at-timedelta(days=92)).date():
                continue
            acc = recent["accessionNumber"][i]
            if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", acc):
                raise ValueError
            stamp = core.dt(recent["acceptanceDateTime"][i])
            if stamp > at:
                raise ValueError
            if stamp < at-timedelta(days=90) or acc in seen:
                continue
        except (TypeError, ValueError, AttributeError, OverflowError):
            rejected += 1
            continue
        seen.add(acc)
        name = FILINGS[form.removesuffix("/A")] + ("（修订）" if form.endswith("/A") else "")
        description = f"{company} 向 SEC 提交 {form}，申报日 {filed.isoformat()}，档案编号 {acc}。"
        extra = recent.get("primaryDocDescription")
        if isinstance(extra, list) and len(extra) == len(recent["form"]) and extra[i]:
            description += " 文件说明 " + str(extra[i])[:240] + "。"
        description += " 以下时间为 EDGAR 受理时间，公开分发可能更晚。具体内容见申报原件。"
        url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{acc}-index.htm"
        rows.append(dict(id="us-sec-" + acc, title=f"{company} · {form} {name}", country="US",
                         kind="filing", form=form, issuer_cik=cik, sec_tickers=tickers, factors=[],
                         source_name=SEC, source_url=url, quote=description,
                         known_at=at.isoformat(), date=filed.isoformat(), precision="minute",
                         fact_status="EDGAR 申报索引", accepted_at=stamp.astimezone(core.UTC).isoformat()))
    if rejected and not rows:
        raise SourceError("SEC 申报编号或受理时间无法核验")
    return rows, rejected


def sec(store, fetch, at, tickers):
    from . import sources
    contact = sources.secret("SEC_CONTACT")
    if not valid_contact(contact) or not tickers:
        raise sources.SourceError("请先配置 SEC 联系邮箱并关注美股")
    headers = {"User-Agent": f"MacroLichi/{core.VERSION} {contact}"}
    memo = store.get("sec_index_cache", {})
    if not memo or at - core.dt(memo["at"]) >= timedelta(days=1):
        mapping = sec_index(fetch(TICKERS, headers=headers))
        store.put("sec_index_cache", dict(at=at.isoformat(), mapping=mapping))
    else:
        mapping = memo["mapping"]
    issuers = sorted({mapping[t] for t in tickers if t in mapping})
    missing = [t for t in tickers if t not in mapping]
    if not issuers:
        raise sources.SourceError("SEC 目录未匹配到当前关注的美股")
    offset = store.get("sec_cursor", 0) % len(issuers)
    batch = (issuers[offset:]+issuers[:offset])[:SEC_BATCH]
    rows, errors, invalid = [], [], 0
    completed = 0
    for i, cik in enumerate(batch):
        time.sleep(.3)
        try:
            text = fetch(f"https://data.sec.gov/submissions/CIK{cik}.json", headers=headers)
            records, rejected = sec_rows(text, cik, {t for t in tickers if mapping.get(t)==cik}, at)
            rows.extend(records)
            invalid += rejected
            completed += 1
        except sources.SourceError as exc:
            errors.append(str(exc))
            if _denied(exc):
                _reserve(store, SEC, at, denied=True)
                break
    store.put("sec_cursor", (offset+i+1) % len(issuers))
    if not completed:
        raise sources.SourceError(errors[0])
    detail = f"本轮核对 {completed}/{len(issuers)} 家，近 90 天 {len(rows)} 条申报"
    if missing:
        detail += f"，另有 {len(missing)} 个证券代码未匹配"
    if invalid:
        detail += f"，跳过 {invalid} 条格式异常记录"
    if errors:
        detail += "，部分查询失败 · " + errors[0]
    if len(issuers) > SEC_BATCH:
        detail += "，其余轮查"
    return rows, dict(detail=detail, partial=bool(errors or invalid or missing))


def _denied(error):
    return str(error) in ("HTTP 403", "HTTP 429") or "免费额度" in str(error)


def collect(store, name, instruments):
    """One bounded channel per run. Never capture request headers, credentials or personal data."""
    from . import sources, governance, channels
    at = core.dt(core.now())
    if name not in CHANNELS or not channels.preferences(store)[name] or not ready(store, name, at, instruments):
        raise sources.SourceError("该来源未启用或尚未到下一次检查时间")
    _reserve(store, name, at)
    capture = governance.Capture(store)

    def fetch(url, payload=None, headers=None):
        body = sources.request(url, payload=payload, headers=headers, timeout=9)
        capture.raw(name, url, payload, body)
        return body

    try:
        if name == FED:
            events, meta = fed(store, fetch, at)
        elif name == BLS:
            events, meta = bls(fetch)
        else:
            events, meta = sec(store, fetch, at, symbols(instruments))
        checked = core.now()
        new = []
        with store.connect() as db:
            for event in events:
                event["known_at"] = checked
                event = core.sanitize_event(event)
                if not db.execute("SELECT 1 FROM events WHERE id=? AND version=?",
                                  (event["id"], governance.event_version(event))).fetchone():
                    new.append(event)
        if name != BLS:
            meta["latest"] = max((e.get("released_at") or e["accepted_at"] for e in events), default=None)
        status = dict(name=name, checked_at=checked, status="ok" if events or name == BLS else "empty",
                      count=len(new), rows=len(events) or len(meta.get("metrics", [])), **meta)
        capture.ingest(new, [], None, [status])
        return status
    except Exception as exc:
        if _denied(exc):
            _reserve(store, name, at, denied=True)
        capture.fail(type(exc).__name__)
        raise


def recent(store, assets, cutoff):
    """Local-only, indexed list independent of the recommendation top ten."""
    wanted = set(symbols(assets))
    since = cutoff - timedelta(days=90)
    items = {}
    with store.connect() as db:
        for row in db.execute("""SELECT body FROM events WHERE (id GLOB 'us-fed-*' OR id GLOB 'us-sec-*')
                     AND json_extract(body,'$.date')>=? ORDER BY rowid""",
                              ((since-timedelta(days=2)).date().isoformat(),)):
            e = json.loads(row[0])
            if e.get("imported") or e.get("source_name") not in (FED, SEC) or core.dt(e["known_at"]) > cutoff:
                continue
            if e["source_name"] == SEC and not wanted.intersection(e.get("sec_tickers", ())):
                continue
            stamp = e.get("released_at") or e.get("accepted_at")
            if not stamp or not since <= core.dt(stamp) <= cutoff:
                continue
            items[e["id"]] = {k: e.get(k) for k in ("id", "title", "source_name", "source_url",
                                                       "released_at", "accepted_at", "known_at", "fact_status")}
    return sorted(items.values(), key=lambda e: e["released_at"] or e["accepted_at"], reverse=True)[:80]
