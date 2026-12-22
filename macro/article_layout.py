"""Recover evidence structure on demand. No network fetches, HTML or inferred cell values."""
from datetime import date
import gzip
import hashlib
import html
import io
import re
import sqlite3
from urllib.parse import urlsplit
import zlib

from bs4 import BeautifulSoup

from . import core, corpus, governance, housing, reading

MAX_BYTES = 2 * 1024 * 1024
MAX_TEXT = 60000
MAX_TABLES = 8
MAX_ROWS = 160
MAX_COLS = 24
MAX_CELLS = 1800
UNITS = r"亿元|万元|元|万户|万套|万台|万人|万件|万吨|万股|个基点|个百分点|基点|美元|亿股|亿美元|点|套|人|件|台|%|％"
NUMBER = re.compile(r"([+−-]?(?:\d{1,12}|\d{1,3}(?:,\d{3}){1,3})(?:\.\d{1,8})?)\s*(" + UNITS + r")?")
PERIOD = re.compile(r"(\d{4})(?:(?:年|[-/])(\d{1,2})(?:(?:月|[-/])(\d{1,2})日?|月)?|年)?")
REPO_HEADER = re.compile(r"(?m)(?:^[ \t]*|(?<=逆回购操作情况)\s+)期限\s+"
                         r"(操作\s*利率\s+投标量\s+中标量|投标量\s+中标量|(?:中标量|操作量)\s+(?:中标利率|操作利率))\s+")
AMOUNT = r"(?:\d{1,10}|\d{1,3}(?:,\d{3}){1,3})(?:\.\d{1,4})?\s*亿元"
RATE = r"\d{1,2}(?:\.\s*\d{1,4})?\s*[%％]"
TERM = r"(?:隔夜|[1-9]\d{0,2}\s*天)"
SHAPES = {
    ("操作利率", "投标量", "中标量"): (TERM, RATE, AMOUNT, AMOUNT),
    ("投标量", "中标量"): (TERM, AMOUNT, AMOUNT),
    ("中标量", "中标利率"): (TERM, AMOUNT, RATE),
    ("操作量", "中标利率"): (TERM, AMOUNT, RATE),
    ("中标量", "操作利率"): (TERM, AMOUNT, RATE),
    ("操作量", "操作利率"): (TERM, AMOUNT, RATE),
}
FAILURES = (OSError, ValueError, TypeError, KeyError, IndexError, EOFError, OverflowError,
            RecursionError, zlib.error, sqlite3.DatabaseError, corpus.ArchiveError)


def _text(value):
    return dict(kind="text", text=value.strip())


def _series(rows):
    """Draw only one numeric series with a stated unit and uniform, ordered observations."""
    if not 4 <= len(rows) <= 49 or any(len(row) != 2 for row in rows):
        return None
    if any(c.get("rowspan") or c.get("colspan") for row in rows for c in row):
        return None
    x, y = [c["text"] for c in rows[0]]
    if not re.fullmatch(r"日期|时间|时期|月份|年月|年份|统计期|年度|月度|交易日", x):
        return None
    unit = re.search(r"[(（](" + UNITS + r")[)）]$", y)
    header_unit = unit[1] if unit else None
    periods, indices, points, units = set(), [], [], set()
    for label, value in rows[1:]:
        t, n = PERIOD.fullmatch(label["text"]), NUMBER.fullmatch(value["text"])
        if not t or not n or not (n[2] or header_unit):
            return None
        try:
            year, month, day = (int(g) if g else None for g in t.groups())
            d = date(year, month if month is not None else 1, day if day is not None else 1)
        except ValueError:
            return None
        periods.add((month is not None, day is not None))
        indices.append(d.toordinal() if day else year * 12 + month if month else year)
        units.add((n[2] or header_unit).replace("％", "%"))
        points.append(dict(label=label["text"], value=float(n[1].replace(",", "").replace("−", "-")),
                           display=value["text"] + ("" if n[2] else header_unit)))
    steps = {b-a for a, b in zip(indices, indices[1:])}
    if (len(periods) != 1 or len(units) != 1 or (header_unit and header_unit.replace("％", "%") not in units)
            or len(steps) != 1 or 0 in steps):
        return None
    if indices[0] > indices[-1]:
        points.reverse()
    return dict(name=y, unit=units.pop(), points=points)


def _table(rows, caption="", headings=1):
    item = dict(kind="table", rows=rows, caption=caption, headings=headings)
    plot = _series(rows) if headings == 1 else None
    if plot:
        item["chart"] = plot
    return item


def _simple(rows, caption=""):
    return _table([[dict(text=c) for c in row] for row in rows], caption)


def _source_table(table):
    """Verify rectangular coverage including explicit row and column spans."""
    if table.find("table"):
        return None
    trs = table.find_all("tr")
    if not 2 <= len(trs) <= MAX_ROWS:
        return None
    taken, result, headings = set(), [], 0
    for i, tr in enumerate(trs):
        cells = tr.find_all(["td", "th"], recursive=False)
        if not cells:
            return None
        if headings == i and (tr.parent.name == "thead" or all(c.name == "th" for c in cells)):
            headings += 1
        j, line = 0, []
        for cell in cells:
            while (i, j) in taken:
                j += 1
            try:
                height, width = int(cell.get("rowspan", 1)), int(cell.get("colspan", 1))
            except (TypeError, ValueError):
                return None
            if height < 1 or width < 1 or i + height > len(trs) or j + width > MAX_COLS:
                return None
            slots = {(y, x) for x in range(j, j+width) for y in range(i, i+height)}
            if taken & slots or len(taken) + len(slots) > MAX_CELLS:
                return None
            taken.update(slots)
            text = governance.clean_content(str(cell))
            if len(text) > 2000:
                return None
            field = dict(text=text)
            if height > 1:
                field["rowspan"] = height
            if width > 1:
                field["colspan"] = width
            if cell.name == "th":
                field["header"] = True
            line.append(field)
            j += width
        result.append(line)
    cols = max(x for _, x in taken) + 1
    if cols < 2 or len(taken) != cols * len(trs):
        return None
    caption = table.find("caption")
    # Common government templates style the first row as headers using td.
    if not headings and all(c["text"] and not NUMBER.fullmatch(c["text"]) for c in result[0]):
        headings = max(c.get("rowspan", 1) for c in result[0])
    return _table(result, caption.get_text(strip=True) if caption else "", min(headings, len(trs)-1))


def _html_parts(raw):
    raw = html.unescape(html.unescape(raw))
    if not re.search(r"<(?:table|img)\b", raw, re.I):
        return [], 0
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup.select("script,style,noscript,nav,footer,header,form,iframe,svg,template,object"):
        tag.decompose()
    body = soup.select_one("article, .TRS_Editor, #zoom, .article-content") or soup
    images = len(body.find_all("img"))
    tables = body.find_all("table")
    if not tables or len(tables) > MAX_TABLES:
        return [], images
    # Split with a private marker absent from this input, so arbitrary text
    # cannot choose or duplicate an extracted table.
    marker = "\ue000MLTABLE\ue001"
    if marker in body.get_text():
        return [], images
    blocks = []
    for table in tables:
        item = _source_table(table)
        if not item:
            return [], images
        blocks.append(item)
        table.replace_with("\n" + marker + "\n")
    sections = governance.clean_content(str(body)).split(marker)
    if len(sections) != len(blocks)+1:
        return [], images
    parts = []
    for i, text in enumerate(sections):
        if text.strip():
            parts.append(_text(text))
        if i < len(blocks):
            parts.append(blocks[i])
    return parts, images


def _repo_parts(text):
    """Exact terms, columns and units only. Never fill a missing tender or amount."""
    parts, cursor = [], 0
    for header in REPO_HEADER.finditer(text):
        fields = re.sub(r"操作\s+利率", "操作利率", header[1]).split()
        names = ["期限"] + fields
        pattern = re.compile(r"\s+".join("(" + value + ")" for value in SHAPES[tuple(fields)]) + r"(?=\s|$)")
        rows, stop = [names], header.end()
        while len(rows) < MAX_ROWS:
            row = pattern.match(text, stop)
            if not row:
                break
            rows.append([re.sub(r"\s+", "", cell) for cell in row.groups()])
            stop = re.compile(r"\s*").match(text, row.end()).end()
        if len(rows) < 2 or re.match(r"(?:隔夜|[+\-−\d,.%％]|亿元)", text[stop:]):
            return []
        if text[cursor:header.start()].strip():
            parts.append(_text(text[cursor:header.start()]))
        parts.append(_simple(rows))
        cursor = stop
    if not parts or len(parts) > MAX_TABLES*2:
        return []
    if text[cursor:].strip():
        parts.append(_text(text[cursor:]))
    return parts


def _delimited(text):
    """Plain paragraphs and whitespace do not establish column boundaries."""
    parts, pending, count = [], [], 0
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        sep = "\t" if "\t" in line else "|" if line.strip().startswith("|") and line.strip().endswith("|") else ""
        if not sep:
            pending.append(line)
            i += 1
            continue
        rows = []
        while i < len(lines) and sep in lines[i]:
            line = lines[i]
            if sep == "|" and not (line.strip().startswith("|") and line.strip().endswith("|")):
                return []
            raw = line.strip()[1:-1] if sep == "|" else line
            rows.append([v.strip() for v in raw.split(sep)])
            i += 1
        if (not 2 <= len(rows[0]) <= MAX_COLS or not 2 <= len(rows) <= MAX_ROWS or
                any(len(row) != len(rows[0]) for row in rows) or not all(rows[0]) or
                any(len(value) > 2000 for row in rows for value in row)):
            return []
        if sep == "|":
            if len(rows) < 3 or not all(re.fullmatch(r":?-{3,}:?", v) for v in rows[1]):
                return []
            del rows[1]
        if pending:
            parts.append(_text("\n".join(pending)))
            pending = []
        parts.append(_simple(rows))
        count += 1
        if count > MAX_TABLES:
            return []
    if count and pending:
        parts.append(_text("\n".join(pending)))
    return parts


def format_evidence(text, raw="", origin="本机原文", *, verified=False):
    """Emit only inert strings, bounded spans and numeric coordinates."""
    if len(text) > MAX_TEXT:
        return {}
    parts, images = [], 0
    if raw and len(raw) <= MAX_BYTES:
        parts, images = _html_parts(raw)
    if not parts:
        parts = _repo_parts(text)
        if not parts:
            source = raw if raw and len(raw) <= MAX_TEXT and not re.search(r"</?[A-Za-z]", raw) else text
            parts = _delimited(source)
        if parts:
            origin, verified = "依据原文字段重排", False
    if not (parts or images):
        return {}
    result = dict(parts=parts, origin=origin, verified=verified)
    if images:
        result["notice"] = "原文含图片，仅还原可核对的文字和表格。图片内容请在发布页查看。"
    return result


def _pboc_document(store, event, text, cutoff):
    """Only the specific captured response known at that time can confirm a source table."""
    url = event["source_url"]
    if (not event["id"].startswith("pboc-omo-") or event.get("imported") or
            event.get("source_name") != "中国人民银行" or urlsplit(url).hostname != "www.pbc.gov.cn"):
        return ""
    signature = core.digest(dict(url=url, quote=text))
    with store.connect() as db:
        rows = db.execute("""SELECT r.fetched_at, o.raw_bytes, o.gzip_body, o.sha256
                FROM raw_rows t JOIN raw_responses r ON r.id=t.response_id
                JOIN raw_objects o ON o.sha256=r.sha256
                WHERE t.entity_type='event' AND t.entity_id=? AND t.row_hash=? AND r.url=?
                  AND t.source='央行公告' AND r.source='央行公告' AND t.position=0
                  AND o.raw_bytes BETWEEN 1 AND ? AND length(o.gzip_body)<=?
                  AND julianday(r.fetched_at)<=julianday(?)
                ORDER BY julianday(r.fetched_at) DESC LIMIT 3""",
                (event["id"], signature, url, MAX_BYTES, MAX_BYTES, event["known_at"]))
        for row in rows:
            if core.dt(row["fetched_at"]) > min(cutoff, core.dt(event["known_at"])):
                continue
            with gzip.GzipFile(fileobj=io.BytesIO(row["gzip_body"])) as compressed:
                raw = compressed.read(MAX_BYTES+1)
            if len(raw) != row["raw_bytes"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
                continue
            soup = BeautifulSoup(raw.decode("utf-8"), "html.parser")
            body = soup.select_one("#zoom, .TRS_Editor, article, .article-content")
            if body and governance.clean_content(str(body)) == text:
                return str(body)
    return ""


def _home(event):
    def percent(v):
        return housing.change_text(v) if v is not None else "缺值"

    parts = []
    if event.get("housing_rows"):
        rows = [["城市", "类别", "环比", "同比"]]
        rows.extend([f["city"], housing.TYPES[f["market"]], percent(f["mom"]), percent(f["yoy"])]
                    for f in event["housing_rows"])
        parts.append(_simple(rows, "关注城市 · 价格变动"))
    if event.get("housing_counts"):
        rows = [["类别", "上涨", "持平", "下降", "缺值"]]
        rows.extend([r["name"]] + [str(r[v]) for v in ("up", "flat", "down", "missing")]
                    for r in event["housing_counts"])
        parts.append(_simple(rows, "70 城环比变化 · 城市数"))
    return dict(parts=parts, origin="合成住宅样例" if event.get("example") else "按本机公报数据整理",
                verified=False) if parts else {}


def _article(data, info, text, cutoff, known_at):
    key = info.get("key")
    if key not in corpus.ACTIVE or not info.get("sha256"):
        return {}
    row, raw = reading.get_article(data, key, info["id"], original=True)
    if (row["sha256"] != info["sha256"] or row["pos"] != info["pos"]
            or row["page"] != info.get("page", row["page"]) or core.dt(row["fetched"]) > cutoff
            or core.dt(row["fetched"]) != core.dt(known_at) or len(raw) > MAX_BYTES
            or governance.is_excluded(dict(source_name=row["publisher"]))
            or not text or corpus.plain(raw)[:len(text)] != text):
        return {}
    return format_evidence(text, raw, "本机源表", verified=True)


def catalog_article(store, key, identifier, detail):
    try:
        info = dict(key=key, id=identifier, sha256=detail["digest"], pos=detail["position"])
        return _article(store.path.parent, info, detail["content"], core.dt(detail["known_at"]), detail["known_at"])
    except FAILURES:
        return {}


def layout(store, event, cutoff):
    if (governance.is_excluded(event) or event.get("status") == "conflict" or event.get("conflicting_sources")
            or not event.get("known_at") or core.dt(event["known_at"]) > cutoff):
        return {}
    if event.get("kind") == "housing":
        return _home(event)
    raw = event.get("quote", "")
    text = raw if event.get("corpus") else governance.clean_content(raw)
    try:
        if event.get("corpus"):
            return _article(store.path.parent, event["corpus"], text, cutoff, event["known_at"])
        body = _pboc_document(store, event, text, cutoff)
        if body:
            return format_evidence(text, body, "本机源表", verified=True)
        # Reports store cleaned paragraphs. Look up the exact same saved version
        # to recover imported markup, never substitute a newer document by title.
        if raw == text and event.get("id") and not event["id"].startswith("pboc-omo-"):
            versions = store.events(event_id=event["id"]).get(event["id"], ())
            for old in versions:
                if (old.get("version") == event.get("version") and old["known_at"] == event["known_at"]
                        and old["source_url"] == event["source_url"] and not governance.is_excluded(old)
                        and governance.clean_content(old["quote"]) == text):
                    raw = old["quote"]
                    break
        if event.get("id","").startswith("pboc-omo-") and "网站地图" in text and "高级搜索" in text:
            return {"notice":"此版本只有网站导航与发布时间，缺少公告正文。请核对发布页或其他存档版本。"}
        return format_evidence(text, raw, "合成样例原表" if event.get("example") else "本机保存的原文表格")
    except FAILURES:
        # A stale/corrupt receipt must never break the detail reader or imply verification.
        return format_evidence(text)


def for_report(service, query):
    if not set(query) <= {"report_id", "event_id", "day", "version"}:
        raise ValueError("仅可读取已保存的事件")
    args = {k: query.get(k, [""])[0] for k in ("report_id", "event_id", "day", "version")}
    if not args["report_id"] or any(len(v) > 150 for v in args.values()):
        raise ValueError("报告参数无效")
    report = service.store.report(args["report_id"])
    if not report:
        raise ValueError("报告不存在")
    event = service.read_event(report, args["event_id"], args["day"])
    if not event:
        raise ValueError("本期未找到事件")
    if args["version"] and args["version"] != event.get("version"):
        if event.get("status") == "conflict" or event.get("conflicting_sources") or governance.is_excluded(event):
            return {}
        allowed = next((v for v in event.get("versions", []) if v["version"] == args["version"]), None)
        if not allowed or event.get("corpus") or event.get("kind") == "housing":
            return {}
        versions = service.store.events(event_id=event["id"]).get(event["id"], ())
        event = next((v for v in versions if all(v.get(k) == allowed.get(k)
                      for k in ("version", "known_at", "quote"))), None)
        if not event:
            return {}
    return layout(service.store, event, core.dt(report["cutoff"]))


def catalog_event(store, record):
    event = dict(record, source_name=record["source"], quote=record["quote_clean"])
    return layout(store, event, core.dt(record["known_at"]))
