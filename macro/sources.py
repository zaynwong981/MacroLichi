"""Bounded public-source adapters and HTTPS provider clients."""

import concurrent.futures
import gzip
import json
import os
import re
import time
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
from .core import CN, dt, now, digest, sanitize_event, validate_price
from .governance import clean_content
_CAPTURE = threading.local()

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = {
    "www.sz.gov.cn",
    "www.federalreserve.gov",
    "www.stats.gov.cn",
    "api.so-gov.cn",  # Public search API linked by the NBS website.
    "www.bea.gov",
    "www.bls.gov",
    "www.pbc.gov.cn",
    "www.chinamoney.com.cn",
    "api.tushare.pro",
    "api.deepseek.com",
    # v0.3.2：火山方舟 Agent Plan 订阅端点（llm.py 只允许 /api/plan/ 路径）。
    "ark.cn-beijing.volces.com",
    "query1.finance.yahoo.com",
}
FED = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
NBS = "https://www.stats.gov.cn/sj/fbrc/bnxxfb/"
BEA = "https://www.bea.gov/news/schedule"
BLS = "https://www.bls.gov/schedule/news_release/bls.ics"
PBOC = "https://www.pbc.gov.cn/zhengcehuobisi/125207/125213/125431/125475/index.html"
H10 = "https://www.federalreserve.gov/releases/h10/hist/dat00_ch.htm"
MONTHS = {
    name: i
    for i, name in enumerate(
        [
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        ],
        1,
    )
}
_HK_LOCK = threading.Lock()
_HK_RETRY_AFTER = 0


class SourceError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def secret(name):
    if os.environ.get("MACROLICHI_OFFLINE_DEMO") == "1":
        return ""
    if os.environ.get(name):
        return os.environ[name]
    p = ROOT / ".env.local"
    if p.is_symlink():
        raise SourceError("密钥配置不能为符号链接")
    if p.exists():
        for line in p.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                if k.strip() == name:
                    return v.strip().strip("\"'")
    return ""


def request(url, payload=None, headers=None, timeout=18, form=False):
    if os.environ.get("MACROLICHI_OFFLINE_DEMO") == "1":
        raise SourceError("离线合成体验模式不连接数据源或模型服务")
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in ALLOWED
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
    ):
        raise SourceError("来源地址不在允许列表")
    h = {
        "User-Agent": "Mozilla/5.0 MacroLichi/0.1",
        "Accept-Encoding": "gzip",
    }
    h.update(headers or {})
    if payload is not None:
        h["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    if form:
        from urllib.parse import urlencode
        body = urlencode(payload).encode()
    else:
        body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url,
        data=body,
        headers=h,
    )
    try:
        max_bytes = 32_000_000 if parsed.hostname == "api.tushare.pro" else 8_000_000
        handlers = [NoRedirect]
        if os.environ.get("MACROLICHI_NO_SYSTEM_PROXY") == "1":
            handlers.append(urllib.request.ProxyHandler({}))
        with urllib.request.build_opener(*handlers).open(
            req, timeout=timeout
        ) as response:
            raw = response.read(max_bytes + 1)
            encoding = response.headers.get("Content-Encoding", "").lower()
        if encoding == "gzip":
            try:
                raw = gzip.decompress(raw)
            except (OSError, EOFError):
                raise SourceError("压缩响应解码失败") from None
        if len(raw) > max_bytes:
            raise SourceError("响应过大")
        body = raw.decode("utf-8", errors="replace")
        capture = getattr(_CAPTURE, "capture", None)
        if capture:
            _CAPTURE.last_raw_response_id = capture.raw(
                _CAPTURE.source, url, payload, body
            )
        return body
    except urllib.error.HTTPError as e:
        raise SourceError("HTTP " + str(e.code)) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise SourceError("网络超时或连接失败") from None


def soup(url):
    return BeautifulSoup(request(url), "html.parser")


def clean(text):
    return clean_content(text)


def tus(api, params, fields):
    token = secret("TUSHARE_TOKEN")
    if not token:
        raise SourceError("未配置 Tushare Token")
    x = json.loads(
        request(
            "https://api.tushare.pro",
            {"api_name": api, "params": params, "fields": fields, "token": token},
        )
    )
    if x.get("code") != 0:
        msg = str(x.get("msg", ""))
        if "频率" in msg or "频次" in msg:
            raise SourceError(
                "Tushare " + api + " 限频（港股接口当前每小时一次）"
                if api == "hk_daily"
                else "Tushare " + api + " 限频"
            )
        raise SourceError(
            "Tushare 权限或请求额度不足（40203）"
            if x.get("code") == 40203
            else (
                "Tushare 权限不足"
                if "权限" in msg
                else "Tushare 接口错误 " + str(x.get("code"))
            )
        )
    d = x.get("data") or {}
    names, items = d.get("fields", []), d.get("items", [])
    required = {"npr": {"pubtime", "title", "content_html"}, "news": {"datetime", "content"}, "major_news": {"pub_time", "title", "content"}}
    if items and (not required.get(api, set()).issubset(names) or any(len(r) != len(names) for r in items)):
        raise SourceError("Tushare " + api + " 字段结构变化")
    if len(items) >= 1000 and getattr(_CAPTURE, "capture", None):
        _CAPTURE.capture.issue("source", api, "possible_truncation", "单次返回至少 1000 行，需缩小窗口核验；不声明全量")
    response_id = getattr(_CAPTURE, "last_raw_response_id", None)
    rows = [
        {
            **dict(zip(names, row)),
            "_raw_response_id": response_id,
            "_raw_position": position,
        }
        for position, row in enumerate(items)
    ]
    capture = getattr(_CAPTURE, "capture", None)
    if capture and response_id:
        for row in rows:
            material = {k: v for k, v in row.items() if not k.startswith("_")}
            row_hash = digest(material)
            capture.row(
                response_id,
                getattr(_CAPTURE, "source", "Tushare " + api),
                api + ":" + row_hash,
                row_hash,
                "corpus_row" if api in {"npr", "news", "major_news"} else "market_row",
                None,
                row["_raw_position"],
            )
    return rows


def base(id, title, country, url, source, quote, factors, **kw):
    return sanitize_event(
        dict(
            id=id,
            title=title,
            country=country,
            source_url=url,
            source_name=source,
            quote=quote[:12000],
            factors=factors,
            known_at=now(),
            fact_status="单一来源",
            **kw,
        )
    )


def fed_events():
    s = soup(FED)
    out = []
    for panel in s.select(".panel"):
        head = panel.select_one(".panel-heading")
        year = re.search(
            r"(20\d{2}) FOMC Meetings", head.get_text(" ", strip=True) if head else ""
        )
        if not year:
            continue
        for row in panel.select(".fomc-meeting"):
            m = row.select_one(".fomc-meeting__month")
            d = row.select_one(".fomc-meeting__date")
            if not m or not d:
                continue
            month = MONTHS.get(m.get_text(strip=True))
            nums = re.findall(r"\d+", d.get_text())
            if not month or not nums:
                continue
            date = f"{int(year[1]):04}-{month:02}-{int(nums[-1]):02}"
            out.append(
                base(
                    "fed-fomc-" + date,
                    "美联储 FOMC 会议",
                    "US",
                    FED,
                    "Federal Reserve",
                    row.get_text(" ", strip=True),
                    ["美元利率", "人民币汇率", "风险偏好"],
                    date=date,
                    start_date=f"{int(year[1]):04}-{month:02}-{int(nums[0]):02}",
                    kind="calendar",
                    precision="date",
                    reference=date[:7],
                    timing_status="官方暂定；声明/发布会时刻另行确认",
                )
            )
    if not out:
        raise SourceError("日历结构变化，未解析到会期")
    return out


def table_grid(table):
    grid = []
    pending = {}
    for ri, tr in enumerate(table.find_all("tr")):
        cells = {k: v[0] for k, v in pending.items()}
        pending = {k: (v[0], v[1] - 1) for k, v in pending.items() if v[1] > 1}
        col = 0
        for td in tr.find_all(["td", "th"], recursive=False):
            while col in cells:
                col += 1
            value = td.get_text(" ", strip=True)
            width = int(td.get("colspan", 1))
            height = int(td.get("rowspan", 1))
            for offset in range(width):
                cells[col + offset] = value
                if height > 1:
                    pending[col + offset] = (value, height - 1)
            col += width
        grid.append([cells.get(i, "") for i in range(max(cells, default=-1) + 1)])
    return grid


def nbs_events():
    s = soup(NBS)
    out = []
    year = re.search(r"(20\d{2})年国家统计局主要统计信息发布日程", s.get_text())
    if not year:
        raise SourceError("无法确认统计局日历年份")
    titles = {
        "国民经济运行情况": "activity",
        "采购经理指数月度报告": "pmi",
        "居民消费价格指数月度报告": "cpi",
        "工业生产者价格指数月度报告": "ppi",
    }
    for table in s.find_all("table"):
        grid = table_grid(table)
        for i, row in enumerate(grid):
            if len(row) < 14 or row[1] not in titles:
                continue
            title = row[1]
            for month in range(1, 13):
                text = row[month + 1]
                days = re.findall(r"(\d{1,2})/[一二三四五六日天]", text)
                # Footnote-dependent multi-date cells remain explicitly unresolved.
                if len(days) != 1 or "注" in text:
                    continue
                date = f"{int(year[1]):04}-{month:02}-{int(days[0]):02}"
                nextcell = (
                    grid[i + 1][month + 1]
                    if i + 1 < len(grid) and len(grid[i + 1]) >= 14
                    else ""
                )
                timing = re.fullmatch(r"(\d{1,2}:\d{2})", nextcell)
                kwargs = {
                    "date": date,
                    "kind": "calendar",
                    "reference": "统计期以当期公告为准",
                    "precision": "minute" if timing else "date",
                }
                if timing:
                    kwargs["scheduled_at"] = (
                        date + "T" + timing[1].zfill(5) + ":00+08:00"
                    )
                out.append(
                    base(
                        f"nbs-{titles[title]}-{date}",
                        title,
                        "CN",
                        NBS,
                        "国家统计局",
                        f'{year[1]}年发布日程：{title}，{month}月{text}，{nextcell if timing else "具体时刻待确认"}',
                        ["中国需求", "中国利率"],
                        **kwargs,
                    )
                )
    if not out:
        raise SourceError("统计局日程结构变化")
    grouped = {}
    rest = []
    for e in out:
        if e["id"].startswith(("nbs-cpi-", "nbs-ppi-")):
            grouped.setdefault(e["date"], []).append(e)
        else:
            rest.append(e)
    for date, items in grouped.items():
        parent = next(
            (e for e in items if e["id"].startswith("nbs-cpi-")), items[0]
        ).copy()
        if len(items) > 1:
            parent["title"] = "中国 CPI / PPI 发布"
            parent["components"] = [
                {"id": e["id"], "title": e["title"], "quote": e["quote"]} for e in items
            ]
            parent["quote"] = "；".join(e["quote"] for e in items)
        rest.append(parent)
    return rest


def bea_events():
    s = soup(BEA)
    out = []
    year = dt(now()).astimezone(CN).year
    for tr in s.select("table tr"):
        text = tr.get_text(" ", strip=True)
        if not re.search(r"GDP|Personal Income and Outlays", text):
            continue
        m = re.search(
            r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d+)\s+(\d+:\d+)\s+(AM|PM)",
            text,
        )
        if not m:
            continue
        when = datetime.strptime(
            f"{year} {m[1]} {m[2]} {m[3]} {m[4]}", "%Y %B %d %I:%M %p"
        ).replace(tzinfo=ZoneInfo("America/New_York"))
        title = (
            "美国个人收入与支出（含 PCE）"
            if "Personal Income" in text
            else "美国 GDP 发布"
        )
        out.append(
            base(
                "bea-" + digest(title + when.isoformat()),
                title,
                "US",
                BEA,
                "BEA",
                text,
                ["美元利率", "风险偏好"],
                date=when.date().isoformat(),
                scheduled_at=when.isoformat(),
                kind="calendar",
                reference=text,
            )
        )
    if not out:
        raise SourceError("未解析到 BEA 日程")
    # The BEA table repeats some releases in more than one table section.
    # The intended grain is one indicator and scheduled timestamp.
    return list({(e["title"], e["scheduled_at"]): e for e in out}.values())


def bls_events():
    text = request(BLS)
    out = []
    for block in text.split("BEGIN:VEVENT")[1:]:
        title = re.search(r"SUMMARY:(.+)", block)
        start = re.search(r"DTSTART(?:;TZID=([^:\r\n]+))?:(\d{8}T\d{6}Z?)", block)
        if (
            not title
            or not start
            or not re.search("Consumer Price|Employment Situation", title[1], re.I)
        ):
            continue
        value = start[2]
        t = datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S").replace(
            tzinfo=ZoneInfo(
                "UTC" if value.endswith("Z") else (start[1] or "America/New_York")
            )
        )
        out.append(
            base(
                "bls-" + digest(title[1] + value),
                title[1].strip(),
                "US",
                BLS,
                "BLS",
                title[1].strip() + " " + value,
                ["美元利率", "人民币汇率"],
                date=t.date().isoformat(),
                scheduled_at=t.isoformat(),
                kind="calendar",
                reference="以发布稿统计期为准",
            )
        )
    if not out:
        raise SourceError("未解析到 BLS CPI/就业日程")
    return out


def pboc_page_url(page=1):
    return PBOC if page == 1 else urljoin(PBOC, f"17081-{page}.html")


def pboc_page_entries(page=1):
    url = pboc_page_url(page)
    s = soup(url)
    text = s.get_text(" ", strip=True)
    total_match = re.search(r"当前页:\s*\d+\s*/\s*(\d+)", text)
    total_pages = int(total_match[1]) if total_match else page
    entries = []
    seen = set()
    for a in s.select("a[href]"):
        title = a.get_text(" ", strip=True)
        if "公开市场业务交易公告" not in title or not re.search(r"第\d+号", title):
            continue
        detail_url = urljoin(PBOC, a["href"])
        if detail_url in seen:
            continue
        seen.add(detail_url)
        container_text = a.parent.parent.get_text(" ", strip=True) if a.parent else title
        date_match = re.search(r"20\d{2}-\d{2}-\d{2}", container_text)
        entries.append(
            {
                "title": title,
                "url": detail_url,
                "list_date": date_match[0] if date_match else None,
            }
        )
    if not entries:
        raise SourceError("央行公告列表结构变化")
    return entries, total_pages


def pboc_detail_event(entry):
    page = soup(entry["url"])
    text = page.get_text(" ", strip=True)
    m = re.search(r"(20\d{2}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})", text)
    if not m and entry.get("list_date"):
        m = re.match(r"(20\d{2}-\d{2}-\d{2})", entry["list_date"])
        published_time = "00:00:00"
    else:
        published_time = m[2] if m else None
    if not m or not published_time:
        raise SourceError("央行公告发布时间结构变化")
    content_node = page.select_one("#zoom, .TRS_Editor, article, .article-content")
    if not content_node:
        raise SourceError("央行正文容器变化，暂停自动抽取")
    quote = clean_content(str(content_node))
    event = base(
        "pboc-omo-" + m[1],
        "央行公开市场操作",
        "CN",
        entry["url"],
        "中国人民银行",
        quote,
        ["中国利率"],
        date=m[1],
        released_at=m[1] + "T" + published_time + "+08:00",
        kind="policy",
        rate=None,
        maturity=None,
        amount=0 if "操作量为零" in quote else None,
        reference=m[1],
    )
    event["first_observed_at"] = event["known_at"]
    capture = getattr(_CAPTURE, "capture", None)
    response_id = getattr(_CAPTURE, "last_raw_response_id", None)
    if capture and response_id:
        capture.row(
            response_id,
            "央行公告",
            event["id"],
            digest({"url": entry["url"], "quote": quote}),
            "event",
            event["id"],
            0,
        )
    return event


def pboc_events():
    entries, _ = pboc_page_entries(1)
    out = [pboc_detail_event(entry) for entry in entries[:2]]
    if not out:
        raise SourceError("未读取到当期央行公告")
    return out


KEYWORDS = re.compile(
    r"央行|逆回购|MLF|LPR|美联储|CPI|PCE|非农|降准|人民币.*汇率|货币政策", re.I
)


def _window_datetime(value, default):
    if value is None:
        return default
    if isinstance(value, datetime):
        return value.astimezone(CN) if value.tzinfo else value.replace(tzinfo=CN)
    parsed = datetime.fromisoformat(str(value))
    return parsed.astimezone(CN) if parsed.tzinfo else parsed.replace(tzinfo=CN)


def corpus_events(api, start=None, end=None, return_stats=False):
    if api == "cctv_news":
        return []
    end = _window_datetime(end, dt(now()).astimezone(CN) if end is None else None)
    default_delta = timedelta(days=7) if api == "npr" else timedelta(hours=6)
    start = _window_datetime(start, end - default_delta)
    if start >= end:
        raise ValueError("语料窗口起点必须早于终点")
    yesterday = (end - timedelta(days=1)).date().strftime("%Y%m%d")
    if api == "npr":
        params = {
            "start_date": start.strftime("%Y-%m-%d %H:%M:%S"),
            "end_date": end.strftime("%Y-%m-%d %H:%M:%S"),
        }
        fields = "pubtime,title,url,content_html,pcode,puborg,ptype"
        doc = "406"
    elif api == "news":
        params = {
            "src": "cls",
            "start_date": start.strftime("%Y-%m-%d %H:%M:%S"),
            "end_date": end.strftime("%Y-%m-%d %H:%M:%S"),
        }
        fields = "datetime,title,content"
        doc = "143"
    elif api == "major_news":
        params = {
            "src": "新浪财经",
            "start_date": start.strftime("%Y-%m-%d %H:%M:%S"),
            "end_date": end.strftime("%Y-%m-%d %H:%M:%S"),
        }
        fields = "title,content,pub_time,src"
        doc = "195"
    else:
        params = {"date": yesterday}
        fields = "date,title,content"
        doc = "154"
    rows = tus(api, params, fields)
    out = []
    for r in rows:
        title = str(r.get("title") or "无标题")
        body = clean(r.get("content_html") or r.get("content"))
        combined = title + " " + body
        if not KEYWORDS.search(combined):
            continue
        published = str(
            r.get("pubtime") or r.get("datetime") or r.get("pub_time") or ""
        )
        kwargs = {"kind": "news", "reference": "以原发布材料为准"}
        if published:
            try:
                t = datetime.fromisoformat(published)
                t = t.astimezone(CN) if t.tzinfo else t.replace(tzinfo=CN)
                kwargs.update(date=t.date().isoformat(), released_at=t.isoformat())
            except ValueError:
                if getattr(_CAPTURE, "capture", None):
                    _CAPTURE.capture.issue("corpus", title[:100], "invalid_published_time", "发布时间解析失败，原始行保留在响应中")
                continue
        else:
            try:
                kwargs.update(
                    date=datetime.strptime(str(r["date"]), "%Y%m%d").date().isoformat(),
                    precision="date",
                )
            except (KeyError, ValueError):
                continue
        original = r.get("url")
        source_url = (
            original.replace("http://", "https://", 1)
            if isinstance(original, str)
            and original.startswith(("http://", "https://"))
            else "https://tushare.pro/document/2?doc_id=" + doc
        )
        if not original:
            kwargs["source_note"] = (
                "供应商未返回原文链接；链接为接口说明，引用来自本地保存的 API 摘录"
            )
        factors = (
            ["美元利率", "人民币汇率"]
            if re.search("美联储|非农|PCE", combined, re.I)
            else ["中国利率", "中国需求"]
        )
        identity = {
            "api": api,
            "published_at": kwargs.get("released_at") or kwargs.get("date"),
            "source": r.get("src") or "",
            "url": original or "",
            "title": title,
            "content_hash": digest(body),
        }
        event_id = api + "-" + digest(identity)
        event = base(
                event_id,
                title,
                "US" if "美联储" in combined else "CN",
                source_url,
                "Tushare · " + api,
                body[:12000] or title,
                factors,
                **kwargs,
            )
        event["first_observed_at"] = event["known_at"]
        out.append(event)
        capture = getattr(_CAPTURE, "capture", None)
        response_id = r.get("_raw_response_id")
        if capture and response_id:
            capture.row(
                response_id=response_id,
                source="Tushare " + api,
                row_key=event_id,
                row_hash=digest({k: v for k, v in r.items() if not k.startswith("_")}),
                entity_type="event",
                entity_id=event_id,
                position=int(r.get("_raw_position", 0)),
            )
    stats = {"raw_rows": len(rows), "standard_rows": len(out)}
    return (out, stats) if return_stats else out


def fx_data():
    s = soup(H10)
    rows = []
    for tr in s.select("tr"):
        values = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
        if len(values) < 2:
            continue
        date = None
        for fmt in ["%d-%b-%y", "%Y-%m-%d", "%d-%b-%Y"]:
            try:
                date = datetime.strptime(values[0], fmt).date().isoformat()
                break
            except ValueError:
                pass
        if date:
            try:
                value = float(values[1])
            except ValueError:
                continue
            if value > 0:
                rows.append({"date": date, "value": value})
    if not rows:
        raise SourceError("H.10 历史表结构待适配")
    rows = sorted({r["date"]: r for r in rows}.values(), key=lambda r: r["date"])
    return {
        "pair": "USD/CNY",
        "source_url": H10,
        "source_name": "Federal Reserve H.10",
        "quote_type": "H.10 日观测 / 延迟发布",
        "fetched_at": now(),
        "series": rows[-61:],
        "observations": rows,
        "note": "不是 CNH，也不是人民币中间价；今日读取不代表今日报价。",
    }


def yahoo_prices(asset, start=None, end=None):
    from urllib.parse import quote

    end = _window_datetime(end, dt(now()).astimezone(CN) if end is None else None)
    start = _window_datetime(start, end - timedelta(days=183))
    out = []
    symbol = (
        (str(int(asset["id"].split(".")[0])).zfill(4) + ".HK")
        if asset["market"] == "HK"
        else asset["id"]
    )
    # Public supplementary source, explicitly identified; never claim Tushare authorization.
    period1 = int(start.astimezone(timezone.utc).timestamp())
    period2 = int((end + timedelta(days=1)).astimezone(timezone.utc).timestamp())
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        + quote(symbol, safe="")
        + f"?period1={period1}&period2={period2}&interval=1d&events=div%2Csplits"
    )
    x = json.loads(request(url))["chart"]["result"][0]
    adjusted = (x["indicators"].get("adjclose") or [{}])[0].get("adjclose", [])
    tz = ZoneInfo(x["meta"].get("exchangeTimezoneName", "America/New_York"))
    for i, ts in enumerate(x.get("timestamp", [])):
        date = datetime.fromtimestamp(ts, tz).date()
        close_at = datetime.combine(date, datetime.min.time(), tz).replace(hour=16)
        if date < start.date() or date > end.date():
            continue
        value = adjusted[i] if i < len(adjusted) else None
        if value is None:
            continue
        out.append(
            {
                "asset_id": asset["id"],
                "date": date.isoformat(),
                "close": float(value),
                "close_at": close_at.isoformat(),
                "available_at": now(),
                "currency": asset["currency"],
                "adjustment": "adjusted",
                "source_url": "https://finance.yahoo.com/quote/"
                + quote(symbol, safe="")
                + "/history/",
                "source_name": "Yahoo Finance · 公开补充（复权日线）",
            }
        )
    if not out:
        raise SourceError("公开补充未返回有效行情")
    capture = getattr(_CAPTURE, "capture", None)
    response_id = getattr(_CAPTURE, "last_raw_response_id", None)
    if capture and response_id:
        for position, row in enumerate(out):
            capture.row(
                response_id,
                getattr(_CAPTURE, "source", "行情 " + asset["id"]),
                asset["id"] + ":" + row["date"],
                digest({k: v for k, v in row.items() if k != "available_at"}),
                "price",
                asset["id"] + ":" + row["date"],
                position,
            )
    return [validate_price(r) for r in out]


def market_data(asset, start=None, end=None):
    end = _window_datetime(end, dt(now()).astimezone(CN) if end is None else None)
    start = _window_datetime(start, end - timedelta(days=120))
    out = []
    if asset["market"] == "US":
        return yahoo_prices(asset, start, end)
    else:
        api = "daily" if asset["market"] == "A" else "hk_daily"
        args = {
            "ts_code": asset["id"],
            "start_date": start.strftime("%Y%m%d"),
            "end_date": end.strftime("%Y%m%d"),
        }
        if asset["market"] == "HK":
            global _HK_RETRY_AFTER
            try:
                with _HK_LOCK:
                    if time.monotonic() < _HK_RETRY_AFTER:
                        raise SourceError("Tushare 港股限频窗口内，暂缓重试")
                    _HK_RETRY_AFTER = time.monotonic() + 3600
                    rows = tus(api, args, "ts_code,trade_date,close")
            except SourceError as error:
                fallback = yahoo_prices(asset, start, end)
                for p in fallback:
                    p["fallback_note"] = str(error)
                return fallback
        else:
            rows = tus(api, args, "ts_code,trade_date,close")
        factor = {}
        if asset["market"] == "A":
            try:
                factor = {
                    r["trade_date"]: r["adj_factor"]
                    for r in tus("adj_factor", args, "trade_date,adj_factor")
                }
            except SourceError:
                pass
        last_factor = factor[max(factor)] if factor else None
        for r in rows:
            date = datetime.strptime(r["trade_date"], "%Y%m%d").date()
            t = datetime.combine(date, datetime.min.time(), CN).replace(
                hour=15 if asset["market"] == "A" else 16
            )
            if t > end:
                continue
            f = factor.get(r["trade_date"])
            value = float(r["close"]) * (f / last_factor if f and last_factor else 1)
            price = {
                    "asset_id": asset["id"],
                    "date": date.isoformat(),
                    "close": value,
                    "close_at": t.isoformat(),
                    "available_at": now(),
                    "currency": asset["currency"],
                    "adjustment": "adjusted" if f else "raw",
                    "source_url": "https://tushare.pro/document/2?doc_id="
                    + ("27" if api == "daily" else "192"),
                    "source_name": "Tushare " + api,
                }
            out.append(price)
            capture = getattr(_CAPTURE, "capture", None)
            response_id = r.get("_raw_response_id")
            if capture and response_id:
                capture.row(
                    response_id,
                    getattr(_CAPTURE, "source", "行情 " + asset["id"]),
                    asset["id"] + ":" + price["date"],
                    digest({k: v for k, v in r.items() if not k.startswith("_")}),
                    "price",
                    asset["id"] + ":" + price["date"],
                    int(r.get("_raw_position", 0)),
                )
    if not out:
        raise SourceError("未取得有效收盘行情")
    return [validate_price(r) for r in out]


def corpus_range(api, start, end):
    """Refresh a bounded gap in six-hour windows; split potential truncated responses."""
    start, end = _window_datetime(start, None), _window_datetime(end, None)
    if not timedelta(0) < end-start <= timedelta(days=31):
        raise ValueError('增量语料窗口需为 0–31 天')
    def window(a,b):
        rows, stats = corpus_events(api,a,b,return_stats=True)
        # Conservative provider row limit; never silently admit a possibly truncated batch.
        if stats['raw_rows'] >= 1000:
            if b-a <= timedelta(minutes=5):
                raise SourceError('语料返回达到窗口上限，请缩小范围核验')
            mid=a+(b-a)/2
            return window(a,mid)+window(mid,b)
        return rows
    result=[]
    while start < end:
        stop=min(start+timedelta(hours=6),end)
        result.extend(window(start,stop))
        start=stop
        time.sleep(0.35)
    return result


def collect(assets, progress=lambda x: None, capture=None, since=None):
    tasks = {
        "Fed 日历": fed_events,
        "国家统计局日历": nbs_events,
        "BEA 日历": bea_events,
        "BLS 日历": bls_events,
        "央行公告": pboc_events,
        "H.10 汇率": fx_data,
    }
    for api in ["npr", "news", "major_news"]:
        tasks["Tushare " + api] = lambda a=api: corpus_range(a, since, now()) if since else corpus_events(a)
    for a in assets:
        tasks["行情 " + a["id"]] = lambda asset=a: market_data(asset)
    events = []
    prices = []
    fx = None
    statuses = []
    def run_task(name, function):
        _CAPTURE.capture, _CAPTURE.source = capture, name
        try:
            return function()
        finally:
            _CAPTURE.capture = None
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(run_task, name, f): name for name, f in tasks.items()}
        for future in concurrent.futures.as_completed(futures):
            name = futures[future]
            try:
                result = future.result()
                if name == "H.10 汇率":
                    fx = result
                    count = len(result["series"])
                elif name.startswith("行情 "):
                    prices.extend(result)
                    count = len(result)
                else:
                    events.extend(result)
                    count = len(result)
                statuses.append(
                    {
                        "name": name,
                        "status": "ok" if count else "empty",
                        "count": count,
                        "checked_at": now(),
                        "detail": (
                            (
                                "使用 "
                                + result[0].get("source_name", "行情")
                                + "；"
                                + result[0].get("fallback_note", "")
                            )
                            if name.startswith("行情 ") and result
                            else "读取成功；未代表完整性或语义核验"
                        ),
                    }
                )
            except Exception as e:
                statuses.append(
                    {
                        "name": name,
                        "status": "error",
                        "count": 0,
                        "checked_at": now(),
                        "detail": (
                            str(e)
                            if isinstance(e, SourceError)
                            else "解析失败：" + type(e).__name__
                        ),
                    }
                )
            progress("已检查 " + name)
    return events, prices, fx, statuses
