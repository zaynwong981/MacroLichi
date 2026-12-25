"""Personal, local Tushare archive. A published time is never an observation time.

One append-only receipt per successful provider page, plus a replaceable, versioned
clean index. All query windows are half open in Asia/Shanghai, at whole seconds.
The broadcast archive has a separate root. Only cleaned, indexed stories are published.
"""
import gzip
import hashlib
import html
import json
import os
import re
import shutil
import tempfile
import time
import zlib
from collections import Counter, deque
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from . import database, core, governance, sources

FLASH = {
    "sina": "新浪财经", "wallstreetcn": "华尔街见闻", "10jqka": "同花顺",
    "eastmoney": "东方财富", "yuncaijing": "云财经", "fenghuang": "凤凰新闻",
    "jinrongjie": "金融界", "cls": "财联社", "yicai": "第一财经",
}
ACTIVE = tuple("news-" + src for src in FLASH) + ("major_news", "npr")
BROADCAST = "cctv_news"
FIELDS = {
    "news": "datetime,title,content,channels",
    "major_news": "title,content,pub_time,src,url",
    "npr": "pubtime,title,url,content_html,pcode,puborg,ptype",
    BROADCAST: "date,title,content",
}
STAMP = {"news": "datetime", "major_news": "pub_time", "npr": "pubtime", BROADCAST: "date"}
# major_news actually returns up to 800 on some plans. Be conservative even when
# has_more is false. Overlap the boundary second, never drop simultaneous rows.
CAP = {"news": 1500, "major_news": 400, "npr": 500}
SECOND = timedelta(seconds=1)
DAY = timedelta(days=1)
FORMAT = "%Y-%m-%d %H:%M:%S"
CLEANER = "corpus-1"
DISK_RESERVE = 15 * 1024**3
BODY_CACHE_DAYS = 30
# A versioned, valid zlib stream also gives already-running pre-upgrade
# readers a useful message instead of a decoding error. It is never article text.
RAW_BODY = zlib.compress("历史正文保存在本机源本中，请在最新版工作台打开。".encode(), 0) + b"ML.RAW.1"


class ArchiveError(Exception):
    """Safe to display. Never contains a response body or a credential."""


class Throttled(ArchiveError):
    pass


class Unavailable(ArchiveError):
    pass


def api_for(key):
    if key not in (*ACTIVE, BROADCAST):
        raise ValueError("未知语料来源")
    return key.split("-")[0]


def local(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo:
        value = value.astimezone(core.CN).replace(tzinfo=None)
    return value.replace(microsecond=0)


def stamp(value):
    # ISO avoids per-record locale conversion during multi-million-row audits.
    return local(value).isoformat(sep=" ", timespec="seconds")


def research_start(until):
    """Ten calendar years, from local midnight. Clamp a leap day to February 28."""
    end = local(until)
    try:
        return datetime(end.year-10, end.month, end.day)
    except ValueError:
        return datetime(end.year-10, end.month, 28)


def location(data, key):
    api_for(key)
    return Path(data) / ("isolated" if key == BROADCAST else "corpus") / key


@contextmanager
def connect(data, key, write=False):
    directory = location(data, key)
    db = directory / "index.sqlite3"
    if write:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.is_symlink() or directory.parent.is_symlink() or db.is_symlink():
            raise ArchiveError("归档路径不能是符号链接")
        os.chmod(directory, 0o700)
    with database.connection(db, mode="rwc" if write else "ro", timeout=20) as c:
        if write:
            os.chmod(db, 0o600)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA foreign_keys=ON")
            c.executescript("""
                CREATE TABLE IF NOT EXISTS pages(
                    id INTEGER PRIMARY KEY, fetched TEXT NOT NULL, params TEXT NOT NULL,
                    sha256 TEXT NOT NULL, raw_bytes INTEGER NOT NULL, raw_count INTEGER NOT NULL,
                    added INTEGER NOT NULL, flagged INTEGER NOT NULL, invalid INTEGER NOT NULL,
                    first TEXT, last TEXT, covered_from TEXT, covered_until TEXT, cleaner TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS coverage ON pages(covered_until,covered_from);
                CREATE TABLE IF NOT EXISTS articles(
                    id BLOB PRIMARY KEY, published TEXT NOT NULL, publisher TEXT NOT NULL,
                    title TEXT NOT NULL, lead TEXT NOT NULL, body BLOB NOT NULL, url TEXT NOT NULL,
                    flags TEXT NOT NULL, page INTEGER NOT NULL REFERENCES pages(id), pos INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS publication ON articles(published);
                CREATE TABLE IF NOT EXISTS rejected(
                    page INTEGER NOT NULL REFERENCES pages(id), pos INTEGER NOT NULL,
                    reason TEXT NOT NULL, PRIMARY KEY(page,pos));
                CREATE TABLE IF NOT EXISTS failures(
                    id INTEGER PRIMARY KEY, checked TEXT NOT NULL, since TEXT, until TEXT, reason TEXT);
            """)
        yield c


def request_page(key, since, until, offset=0, limit=None, *, timeout=32, publisher=None):
    api = api_for(key)
    if publisher is not None and (api != "major_news" or not isinstance(publisher, str)
                                  or not publisher.strip() or not SECOND <= until-since <= 28*DAY
                                  or (offset and until != since+SECOND)):
        raise ValueError("请按最长 28 天的窗口复核长篇通讯出版方，仅同秒窗口可偏移")
    token = sources.secret("TUSHARE_TOKEN")
    if not token:
        raise Unavailable("未配置 Tushare")
    if api == BROADCAST:
        params = {"date": since.strftime("%Y%m%d")}
    else:
        params = {"start_date": stamp(since), "end_date": stamp(until - SECOND)}
        if api == "news":
            params["src"] = key.split("-")[1]
        if publisher is not None:
            params["src"] = publisher
        if offset:
            params["offset"] = offset
        if limit:
            params["limit"] = limit
    payload = {"api_name": api, "params": params, "fields": FIELDS[api]}
    try:
        body = sources.request("https://api.tushare.pro", dict(payload, token=token), timeout=timeout, raw_bytes=True)
    except sources.SourceError as exc:
        if "429" in str(exc):
            raise Throttled("接口限频") from None
        if str(exc) in ("HTTP 401", "HTTP 403"):
            raise Unavailable("接口拒绝访问") from None
        raise ArchiveError(str(exc)) from None
    if token.encode() in body:
        raise ArchiveError("响应完整性校验失败")
    try:
        result = json.loads(body.decode("utf-8"))
    except ValueError:
        raise ArchiveError("响应不是有效 JSON") from None
    if not isinstance(result, dict):
        raise ArchiveError("接口响应结构变化")
    if result.get("code") != 0:
        message = str(result.get("msg", ""))
        if any(s in message for s in ("每天", "每日", "每小时", "每周", "每月")):
            raise Unavailable("接口长周期额度已用完")
        if "频" in message or "每分钟" in message:
            raise Throttled("接口限频")
        if "权限" in message or "token" in message.lower() or result.get("code") == 40203:
            raise Unavailable("语料权限或额度不足")
        raise ArchiveError("语料接口异常，未写入检查点")
    return payload, body, result.get("data")


def raw_file(directory, sha):
    if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha):
        raise ArchiveError("源本校验码格式错误")
    return Path(directory) / "raw" / sha[:2] / (sha + ".json.gz")


def preserve(directory, raw):
    sha = hashlib.sha256(raw).hexdigest()
    path = raw_file(directory, sha)
    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise ArchiveError("归档路径不能是符号链接")
    if path.exists():
        if hashlib.sha256(gzip.decompress(path.read_bytes())).hexdigest() != sha:
            raise ArchiveError("源本已损坏，请先核验归档")
        return sha
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with handle:
            handle.write(gzip.compress(raw, compresslevel=3, mtime=0))
            handle.flush()
            os.fsync(handle.fileno())
        # On Windows, close the handle before rename and keep the file removable.
        if os.name != "nt":
            os.chmod(handle.name, 0o400)
        os.replace(handle.name, path)
    finally:
        if os.path.exists(handle.name):
            os.unlink(handle.name)
    return sha


GARBAGE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufeff\u200b]")
TAG = re.compile(r"</?[a-zA-Z][^>]*>")
SPACE = re.compile(r"[ \t\u3000\xa0]+")
BREAK = re.compile(r" *[\r\n]+ *")
TITLE = re.compile(r"【([^】\n]{4,120})】")


def plain(value):
    text = str(value or "")
    if "&" in text:
        text = html.unescape(html.unescape(text))
    if "<" in text and TAG.search(text):
        text = governance.clean_content(text)
    text = GARBAGE.sub("", text)
    return BREAK.sub("\n", SPACE.sub(" ", text)).strip()


def normalize(key, row):
    api = api_for(key)
    published = str(row.get(STAMP[api]) or "")
    if api == BROADCAST:
        published = stamp(datetime.strptime(published, "%Y%m%d"))
    else:
        published = stamp(published)
    title = plain(row.get("title")).replace("\n", " ")
    body = plain(row.get("content_html") or row.get("content"))
    if not body and not title:
        raise ValueError("empty")
    flags = []
    if not title:
        match = TITLE.search(body[:140])
        title = match[1] if match else core.brief(re.sub(r"^.{0,16}月\d+日电[，, ]*", "", body), 72)
        title = title or core.brief(body, 72)
        flags.append("derived_title")
    if not body:
        flags.append("no_body")
    url = str(row.get("url") or "").strip()
    if url and not core.url_ok(url.replace("http://", "https://", 1)):
        url = ""
        flags.append("invalid_url")
    publisher = str(row.get("src") or row.get("puborg") or FLASH.get(key[5:]) or
                    ("新闻联播" if api == BROADCAST else "来源未标注"))
    # Preserve updates to the same title, date, publisher and article.
    ident = hashlib.sha256("\0".join((api, publisher, published, title, body, url,
                                     str(row.get("pcode") or ""))).encode()).digest()[:20]
    return (ident, published, publisher, title, body[:180], zlib.compress(body.encode(), 2),
            url, ",".join(flags))


def parse_page(key, data):
    api = api_for(key)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ArchiveError("返回缺少数据数组")
    fields, rows = data.get("fields"), data["items"]
    required = {STAMP[api], "title", "content_html" if api == "npr" else "content"}
    if rows and (not isinstance(fields, list) or not all(isinstance(f,str) for f in fields)
                 or len(set(fields)) != len(fields) or not required.issubset(fields)
                 or any(not isinstance(r, list) or len(r) != len(fields) for r in rows)):
        raise ArchiveError("语料字段结构变化")
    if "has_more" in data and not isinstance(data["has_more"], bool):
        raise ArchiveError("分页标志无效")
    if not rows and data.get("has_more"):
        raise ArchiveError("来源空页仍声明有下一页")
    times, articles, rejected = [], [], []
    for i, values in enumerate(rows):
        row = dict(zip(fields, values))
        try:
            article = normalize(key, row)
        except (TypeError, ValueError, OverflowError):
            rejected.append((i, "bad_time_or_empty"))
            continue
        times.append(article[1])
        articles.append((*article, i))
    return times, articles, rejected


def validate_publisher(params, data, start, end):
    src = params["src"]
    left, right = params["start_date"], params["end_date"]
    span = local(right)-local(left)+SECOND
    if (start or end or not isinstance(src, str) or not src.strip() or not SECOND <= span <= 28*DAY
            or (params.get("offset") and span != SECOND)):
        raise ArchiveError("出版方复核页不能代表全渠道覆盖")
    for values in data["items"]:
        item = dict(zip(data["fields"], values))
        if item.get("src") != src or not left <= stamp(item["pub_time"]) <= right:
            raise ArchiveError("出版方复核返回其他来源或时间")


def save_page(c, directory, key, payload, raw, data, observed, covered_from, covered_until,
              parsed=None, *, existing=False):
    if key == "major_news" and "src" in payload["params"]:
        validate_publisher(payload["params"], data, covered_from, covered_until)
    times, articles, rejected = parsed if parsed is not None else parse_page(key, data)
    sha = hashlib.sha256(raw).hexdigest() if existing else preserve(directory, raw)
    # Only store the whitelisted public request shape.
    params = {k: v for k, v in payload["params"].items()
              if k in ("src", "date", "start_date", "end_date", "offset", "limit")}
    query = dict(api_name=api_for(key), params=params, fields=FIELDS[api_for(key)])
    with c:
        cur = c.execute("""INSERT INTO pages(fetched,params,sha256,raw_bytes,raw_count,added,flagged,
                         invalid,first,last,covered_from,covered_until,cleaner)
                         VALUES(?,?,?,?,?,0,?,?,?,?,?,?,?)""",
                        (observed, json.dumps(query, ensure_ascii=False), sha, len(raw), len(data["items"]),
                         sum(bool(a[7]) for a in articles), len(rejected), min(times, default=None),
                         max(times, default=None), stamp(covered_from) if covered_from else None,
                         stamp(covered_until) if covered_until else None, CLEANER))
        page = cur.lastrowid
        before = c.total_changes
        # A backfilled long article is already in the immutable, checksummed
        # response. Its lead is indexed. Store just the reference for its body.
        # An independent offline rebuild can still produce a full-text index.
        cold_before = stamp(local(observed)-BODY_CACHE_DAYS*DAY) if key == "major_news" and not existing else ""
        def records():
            for a in articles:
                if a[1] < cold_before and len(a[5]) > len(RAW_BODY):
                    yield (*a[:5], RAW_BODY, *a[6:8], page, a[-1])
                else:
                    yield (*a[:-1], page, a[-1])
        c.executemany("INSERT OR IGNORE INTO articles VALUES(?,?,?,?,?,?,?,?,?,?)", records())
        added = c.total_changes - before
        c.execute("UPDATE pages SET added=? WHERE id=?", (added, page))
        c.executemany("INSERT INTO rejected VALUES(?,?,?)", ((page, *r) for r in rejected))
    return added


def missing(c, since, until, *, delay=None):
    """Uncovered intervals. With delay, only count time checked after a settling period."""
    cursor = since
    fields = "covered_from,covered_until,fetched" if delay else "covered_from,covered_until"
    for row in c.execute(f"""SELECT {fields} FROM pages
                             WHERE covered_from < ? AND covered_until > ? ORDER BY covered_from""",
                         (stamp(until), stamp(since))):
        start, end = local(row[0]), local(row[1])
        if delay:
            end = min(end, local(row[2])-delay)
            if end <= start:
                continue
        if cursor < start:
            yield cursor, start
        cursor = max(cursor, end)
    if cursor < until:
        yield cursor, until


# A successful real-time request may precede a delayed release. Only revisit
# the parts of completed days not already checked later, even across restarts.
RECHECK_DELAY = {"news": timedelta(hours=2), "major_news": DAY, "npr": 2*DAY}


def collection_windows(c, key, since, until, as_of):
    """Combine ordinary gaps with delayed arrivals, without crossing requested bounds."""
    delay = RECHECK_DELAY.get(api_for(key))
    if not delay or not as_of:
        return list(missing(c, since, until))
    mature = (local(as_of) - delay).replace(hour=0, minute=0, second=0)
    cut = min(until, max(since, mature))
    older = list(missing(c, since, cut, delay=delay)) if since < cut else []
    recent = list(missing(c, cut, until)) if cut < until else []
    if older and recent and older[-1][1] == recent[0][0]:
        recent[0] = (older.pop()[0], recent[0][1])
    return older + recent


def quiet_periods(c, days=30):
    """Long stretches without publication *between* two articles, independent of coverage.

    Seek to each next available day with the publication index. This avoids
    grouping or copying millions of bodies during the offline audit.
    """
    if days < 1:
        raise ValueError("最短空档应为正天数")
    day = c.execute("SELECT min(published) FROM articles").fetchone()[0]
    while day:
        start = local(day[:10]) + DAY
        day = c.execute("SELECT min(published) FROM articles WHERE published>=?", (stamp(start),)).fetchone()[0]
        if day:
            end = local(day[:10])
            if end-start >= days*DAY:
                yield start, end


def summary(c):
    return dict(c.execute("""SELECT count(*) pages,coalesce(sum(raw_count),0) raw_rows,
        coalesce(sum(added),0) articles,coalesce(sum(invalid),0) rejected,
        coalesce(sum(raw_count-added-invalid),0) duplicates,coalesce(sum(flagged),0) flagged_rows,
        min(first) first,max(last) latest,max(fetched) checked_at,min(covered_from) earliest_window,
        max(covered_until) through,coalesce(sum(raw_bytes),0) raw_bytes FROM pages""").fetchone())


class PublisherCursor:
    """One publisher at one second. Only a contiguous ordinary page advances the cursor."""

    def __init__(self):
        self._steps = {}
        self._totals = set()
        self._probes = set()
        self._next = 0

    @property
    def next_offset(self):
        return self._next

    @property
    def boundaries(self):
        return tuple(self._steps.items())

    @property
    def total(self):
        return next(iter(self._totals)) if len(self._totals) == 1 else None

    def contradictory(self, observed):
        # A publisher tail is a cross-check only. It cannot supply missing rows.
        return bool(self._totals and self._totals != {observed})

    def probed(self, offset, width):
        return (offset, width) in self._probes

    def observe(self, params, count, more):
        offset, width = params.get("offset", 0), params.get("limit")
        full = more or count >= (width or CAP["major_news"])
        if params["start_date"] != params["end_date"]:
            # A short batch can finish an unopened second, but cannot truncate
            # an existing chain or prove a publisher total for any one second.
            if not full and self._next == 0:
                self._next = None
            return
        if width or (offset != self._next and offset not in self._steps):
            self._probes.add((offset, width))
            return
        if offset in self._steps:
            # Replaying an ordinary page cannot overwrite the first checkpoint.
            if self._steps[offset] is None and not full:
                self._totals.add(offset + count)
            return
        if full and not count:
            raise ArchiveError("出版方分页无进展")
        self._steps[offset] = count if full else None
        self._next = offset + count if full else None
        if not full:
            self._totals.add(offset + count)


class SecondProof:
    """Evidence for one crowded second. Overlapping receipts are not disjoint pages."""

    def __init__(self, ts):
        self.ts = ts
        self.counts = Counter()
        self.matched_ids = set()
        self.publishers = Counter()
        self.publisher_rows = Counter()
        self._publishers = {}
        self.overlaps = set()
        self.batches = set()

    @property
    def covered(self):
        return sum(self.counts.values())

    def merge(self, key, params, data, index=None):
        field = STAMP[api_for(key)]
        current = Counter()
        for values in data["items"]:
            row = dict(zip(data["fields"], values))
            if stamp(row[field]) != self.ts:
                continue
            # Use every original field, including those not retained in the clean index.
            record = json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            digest = hashlib.sha256(record.encode()).digest()
            current[digest] += 1
            if key == "major_news" and row.get("src") and current[digest] > self.counts[digest]:
                self.publisher_rows[row["src"]] += 1
            if digest in self.counts or current[digest] != 1:
                continue
            if key == "major_news" and row.get("src"):
                self.publishers[row["src"]] += 1
            if index is not None:
                item = normalize(key, row)
                if not matches_article(index.get(item[0]), item, key):
                    raise ArchiveError("同秒记录与清洗索引不符")
                self.matched_ids.add(item[0])
        # The same row twice *within* a page proves multiplicity. Seeing it in
        # two overlapping pages does not. Never sum offsets or publisher probes.
        self.counts |= current
        if key == "major_news" and params.get("src"):
            src = params["src"]
            if params["start_date"] != params["end_date"]:
                self.batches.add((src, params["start_date"], params["end_date"]))
            self.cursor(src).observe(params, len(data["items"]), data.get("has_more"))
        elif params.get("start_date") == params.get("end_date") and params.get("limit"):
            self.overlaps.add((params.get("offset", 0), params["limit"]))

    def cursor(self, src):
        if src not in self._publishers:
            self._publishers[src] = PublisherCursor()
        return self._publishers[src]

    def next_offset(self, publisher):
        cursor = self._publishers.get(publisher)
        return cursor.next_offset if cursor else 0

    def publisher_conflict(self):
        return any(cursor.contradictory(self.publisher_rows[src])
                   for src, cursor in self._publishers.items())


def second_proof(c, directory, key, ts, *, check_index=False):
    proof = SecondProof(ts)
    index = None
    if check_index:
        index = {r["id"]: r for r in c.execute("SELECT * FROM articles WHERE published=?", (ts,))}
    # A filtered terminal page can have no rows at this particular second.
    rows = c.execute("""SELECT * FROM pages WHERE (first<=? AND last>=?) OR
        (covered_from IS NULL AND json_extract(params,'$.params.src') IS NOT NULL
            AND json_extract(params,'$.params.start_date')<=?
            AND json_extract(params,'$.params.end_date')>=?) ORDER BY id""", (ts, ts, ts, ts))
    for row in rows:
        check_request(row, key)
        _, data = read_receipt(directory, row)
        proof.merge(key, json.loads(row["params"])["params"], data, index)
    if index is not None and proof.matched_ids != index.keys():
        raise ArchiveError("清洗索引中存在未能回溯至同秒源本的记录")
    return proof


def tied_seconds(c, directory=None, key=None, *, since=None, until=None, index_verified=False):
    """A short final page gives an apparent count, including true duplicates.

    The hot path only counts the requested seconds. Offline checks also verify
    each full-field fingerprint and its multiplicity against checksummed pages.
    """
    query = """SELECT covered_from AS ts,
               max(json_extract(params,'$.params.offset')+raw_count) AS expected,
               min(json_extract(params,'$.params.offset')+raw_count) AS minimum
               FROM pages WHERE covered_from IS NOT NULL AND covered_from>=? AND covered_from<?
               AND json_extract(params,'$.params.offset')>0
               AND json_extract(params,'$.params.start_date')=json_extract(params,'$.params.end_date')
               GROUP BY covered_from ORDER BY covered_from"""
    bounds = (stamp(since) if since else "", stamp(until) if until else "9999-12-31 23:59:59")
    for ts, expected, minimum in c.execute(query, bounds).fetchall():
        found = c.execute("SELECT count(*) FROM articles WHERE published=?", (ts,)).fetchone()[0]
        check = dict(second=ts, expected=expected, indexed=found, unresolved=found != expected)
        if directory is not None and key:
            try:
                proof = second_proof(c, directory, key, ts, check_index=not index_verified)
                count = proof.covered
                distinct = len(proof.counts)
                if count != expected or count != found or count != distinct:
                    check.update(raw_covered=count, raw_distinct=distinct,
                                 confirmed_duplicates=count-distinct)
                check["unresolved"] = count != expected or found > distinct
                if proof.publisher_conflict():
                    check.update(unresolved=True, issue="出版方末页与同秒源本行数不一致")
            except (ArchiveError, KeyError, ValueError, TypeError, OverflowError, zlib.error):
                check.update(unresolved=True, issue="同秒源本或索引核验失败")
        if minimum != expected:
            check.update(unresolved=True, minimum=minimum, issue="多次末页行数不一致")
        yield check


def auxiliary_page(c, directory, key, proofs, offset, size, before_request, progress,
                   stats, timeout, publisher=None, attempts=4):
    """One resumable supplementary request. It never advances time coverage."""
    first, last = proofs[0].ts, proofs[-1].ts
    lo, hi = local(first), local(last)+SECOND
    for attempt in range(attempts):
        if shutil.disk_usage(directory).free < DISK_RESERVE:
            raise Unavailable("可用空间不足 15 GiB，已保留进度")
        before_request()
        try:
            payload, raw, data = request_page(key, lo, hi, offset, size,
                                              timeout=timeout, publisher=publisher)
            parsed = parse_page(key, data)
            if parsed[2] or any(not first <= t <= last for t in parsed[0]):
                raise ArchiveError("分页复核返回时间或内容异常")
            if publisher and (payload["params"].get("src") != publisher or
                              any(a[2] != publisher for a in parsed[1])):
                raise ArchiveError("出版方复核返回其他来源")
            break
        except (Throttled, Unavailable):
            raise
        except ArchiveError as exc:
            with c:
                c.execute("INSERT INTO failures(checked,since,until,reason) VALUES(?,?,?,?)",
                          (core.now(), first, stamp(hi), str(exc)))
            if attempt+1 == attempts or str(exc).startswith(("出版方", "分页复核")):
                raise
            time.sleep(2**(attempt+1))
    added = save_page(c, directory, key, payload, raw, data, core.now(), None, None, parsed)
    for proof in proofs:
        proof.merge(key, payload["params"], data)
    stats["pages"] += 1
    stats["articles"] += added
    stats["raw_rows"] += len(data["items"])
    stats["rejected"] += len(parsed[2])
    progress(dict(stats, key=key, cursor=first, reconciled=added, checked_seconds=len(proofs),
                  raw_covered=sum(p.covered for p in proofs)))


def reconcile_ties(c, directory, key, before_request, progress, stats, since, until, max_pages, timeout):
    """Only revisit unresolved seconds. Keep historical work out of foreground refreshes."""
    for check in tied_seconds(c, since=since, until=until):
        if not check["unresolved"] or "issue" in check:
            continue
        if max_pages is not None and stats["pages"] >= max_pages:
            return
        expected = check["expected"]
        proof = second_proof(c, directory, key, check["second"])
        if proof.covered >= expected:
            continue
        size = min(CAP[api_for(key)], expected)
        if size < 2:
            continue
        # A timeout may have forced a smaller original page. If all rows fit
        # the published cap now, fetch the whole second once at offset zero.
        offsets = ([0] if expected <= size else
                   [b-size//2 for b in range(size, min(expected, 16*size), size)])
        for offset in offsets:
            if max_pages is not None and stats["pages"] >= max_pages:
                return
            if (offset, size) in proof.overlaps:
                continue
            auxiliary_page(c, directory, key, [proof], offset, size, before_request, progress, stats, timeout)
            if proof.covered >= expected:
                break


def pull(c, directory, key, since, until, before_request=lambda: None, progress=lambda x: None,
         max_pages=None, force=False, *, attempts=5, timeout=32, initial_span=None, provisional=False,
         reconcile_from=None, resume_at=None):
    """Fill gaps backwards, checkpointing only the *proved* part of each response.

    On a full descending page the oldest second can be incomplete. Query that
    second again. If it fills an entire page, paginate just that second and
    require a final short page before marking it covered. Unordered full pages
    are split without guessing which end of the interval the vendor returned.
    """
    api = api_for(key)
    since, until = local(since), local(until)
    if since >= until:
        raise ValueError("采集起点须早于终点")
    if api == BROADCAST and any(x != x.replace(hour=0, minute=0, second=0) for x in (since, until)):
        raise ValueError("文字稿仅支持整日窗口")
    if provisional and (api != BROADCAST or until != since + DAY or not force):
        raise ValueError("临时收录仅适用于当日单期文字稿")
    stats = dict(pages=0, raw_rows=0, articles=0, rejected=0)
    gaps = [(since, until)] if force else collection_windows(c, key, since, until, resume_at)
    for lo, hi in reversed(gaps):
        span = {"news": 5*DAY, "major_news": DAY, "npr": 60*DAY, BROADCAST: DAY}[api]
        if key == "news-sina":
            span = DAY
        if initial_span is not None and api != BROADCAST:
            if initial_span < SECOND:
                raise ValueError("查询窗口不可为空")
            span = initial_span
        failures = 0
        offset = 0
        limit = None
        seen = set()
        while lo < hi:
            if max_pages is not None and stats["pages"] >= max_pages:
                return stats
            if shutil.disk_usage(directory).free < DISK_RESERVE:
                raise Unavailable("可用空间不足 15 GiB，已保留进度")
            start = max(lo, hi - span)
            before_request()
            try:
                payload, raw, data = request_page(key, start, hi, offset, limit, timeout=timeout)
                observed = core.now()
                parsed = parse_page(key, data)
            except (Throttled, Unavailable):
                raise
            except ArchiveError as exc:
                failures += 1
                with c:
                    c.execute("INSERT INTO failures(checked,since,until,reason) VALUES(?,?,?,?)",
                              (core.now(), stamp(start), stamp(hi), str(exc)))
                if failures >= attempts:
                    raise
                if api != BROADCAST and not offset:
                    span = max(SECOND, (hi-start)//2)
                    span = timedelta(seconds=int(span.total_seconds()))
                    limit = max(25, (limit or CAP[api])//2)
                time.sleep(min(12, 2**failures))
                continue
            failures = 0
            times, _, rejected = parsed
            count = len(data["items"])
            capped = bool(data.get("has_more")) or (api != BROADCAST and count >= (limit or CAP[api]))
            oldest, newest = min(times, default=None), max(times, default=None)
            safe = start
            if times and (oldest < stamp(start) or newest >= stamp(hi)):
                # A wrong-window response must not leak into the reading index.
                quarantined = ([], [], [(idx, "out_of_window") for idx in range(count)])
                save_page(c, directory, key, payload, raw, data, observed, None, None, quarantined)
                raise ArchiveError("来源返回窗口以外的记录")
            if capped:
                descending = times and not rejected and all(a >= b for a, b in zip(times, times[1:]))
                if api == BROADCAST:
                    save_page(c, directory, key, payload, raw, data, observed, None, None, parsed)
                    raise ArchiveError("单日文字稿疑似截断")
                if hi - start == SECOND:
                    # Ignore row order when detecting an offset that is not advancing.
                    fingerprint = hashlib.sha256(json.dumps(sorted(
                        json.dumps(v, ensure_ascii=False) for v in data["items"])).encode()).digest()
                    if fingerprint in seen or not count:
                        save_page(c, directory, key, payload, raw, data, observed, None, None, parsed)
                        raise ArchiveError("同秒分页无进展")
                    seen.add(fingerprint)
                    offset += count
                    safe = hi
                elif descending:
                    safe = local(oldest) + SECOND
                    if safe == hi:
                        span = SECOND
                else:
                    safe = hi
                    span = max(SECOND, int((hi-start).total_seconds()//2)*SECOND)
            # A late-evening issue can be retained before an entitlement expires.
            # Do not certify the rest of that date or suppress tomorrow's regular pull.
            proved = safe < hi and not provisional
            added = save_page(c, directory, key, payload, raw, data, observed,
                              safe if proved else None, hi if proved else None, parsed)
            if provisional and not count:
                raise ArchiveError("当晚文字稿暂未返回，未计为完整日，请稍后复查")
            stats["pages"] += 1
            stats["raw_rows"] += count
            stats["articles"] += added
            stats["rejected"] += len(rejected)
            progress(dict(stats, key=key, cursor=stamp(safe)))
            if safe == hi:
                continue
            hi = safe
            offset, limit = 0, None
            seen.clear()
            if api != BROADCAST:
                if span < timedelta(hours=3):
                    span = DAY if api != "npr" else 30*DAY
                if not capped and count < CAP[api]//3:
                    span = min(span*3, DAY*3650)
                elif capped:
                    span = min(span, 120*DAY if api == "npr" else 7*DAY)
    if api != BROADCAST:
        earliest = max(since, local(reconcile_from)) if reconcile_from else since
        reconcile_ties(c, directory, key, before_request, progress, stats, earliest, until, max_pages, timeout)
    return stats


def check_request(row, key):
    """A receipt must prove only time that was actually queried on its own channel."""
    query = row["params"]
    if isinstance(query, str):
        query = json.loads(query)
    api = api_for(key)
    if (not isinstance(query, dict) or query.get("api_name") != api
            or query.get("fields") != FIELDS[api] or not isinstance(query.get("params"), dict)):
        raise ArchiveError("请求清单与语料来源不符")
    params = query["params"]
    if api == BROADCAST:
        start = datetime.strptime(params["date"], "%Y%m%d")
        end = start + DAY
    else:
        if api == "news" and params.get("src") != key.split("-")[1]:
            raise ArchiveError("快讯渠道与归档路径不符")
        start = local(params["start_date"])
        end = local(params["end_date"]) + SECOND
        if params.get("offset") and end - start != SECOND:
            raise ArchiveError("分页不属于同秒窗口")
        if api == "major_news" and "src" in params:
            if (not isinstance(params["src"], str) or not params["src"].strip() or end-start > 28*DAY
                    or row["covered_from"] or row["covered_until"]):
                raise ArchiveError("出版方复核页不能代表全渠道覆盖")
    core.dt(row["fetched"])
    if start >= end:
        raise ArchiveError("请求时间范围无效")
    if bool(row["first"]) != bool(row["last"]) or (row["first"] and
            not start <= local(row["first"]) <= local(row["last"]) < end):
        raise ArchiveError("发布时间超出请求窗口")
    covered = row["covered_from"]
    if bool(covered) != bool(row["covered_until"]):
        raise ArchiveError("覆盖时间缺少一端")
    if covered:
        left = local(covered)
        if (not start <= left < end or local(row["covered_until"]) != end or
                (left != start and (not row["first"] or left != local(row["first"])+SECOND))):
            raise ArchiveError("覆盖时间与请求窗口不符")


def read_receipt(directory, row):
    """Check the HTTP entity, not the gzip container or serialized clean data."""
    try:
        raw = gzip.decompress(raw_file(directory, row["sha256"]).read_bytes())
        if len(raw) != row["raw_bytes"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise ValueError("checksum")
        response = json.loads(raw.decode("utf-8"))
        data = response["data"]
        if (response.get("code") != 0 or not isinstance(data["items"], list)
                or len(data["items"]) != row["raw_count"]):
            raise ValueError("rows")
        query = row["params"]
        if isinstance(query, str):
            query = json.loads(query)
        if query["api_name"] == "major_news" and "src" in query["params"]:
            validate_publisher(query["params"], data, row["covered_from"], row["covered_until"])
        return raw, data
    except (ValueError, OSError, TypeError, KeyError, AttributeError, EOFError, zlib.error):
        raise ArchiveError("源本损坏、缺失或与清单不符") from None


def matches_article(found, item, key):
    if found is None:
        return False
    # item[0] is recomputed from the full normalized body, not just the lead.
    saved = tuple(found)
    return (saved[:5] == item[:5] and saved[6:8] == item[6:8] and
            (saved[5] == item[5] or (key == "major_news" and saved[5] == RAW_BODY)
             or zlib.decompress(saved[5]) == zlib.decompress(item[5])))


def source_item(c, directory, key, article):
    """Recheck the first receipt and selected row before returning any source field."""
    try:
        receipt = c.execute("SELECT * FROM pages WHERE id=?", (article["page"],)).fetchone()
        if (not receipt or receipt["cleaner"] != CLEANER
                or not 0 <= article["pos"] < receipt["raw_count"]):
            raise ArchiveError("正文定位与源本不符")
        check_request(receipt, key)
        _, data = read_receipt(directory, receipt)
        values = data["items"][article["pos"]]
        if len(values) != len(data["fields"]):
            raise ArchiveError("正文原始字段不完整")
        original = dict(zip(data["fields"], values))
        item = normalize(key, original)
        if not matches_article(article, item, key):
            raise ArchiveError("正文与清洗索引不符")
        return original, item
    except (ValueError, TypeError, IndexError, OverflowError, KeyError, zlib.error):
        raise ArchiveError("正文校验未通过，请检查本机源本") from None


def body_text(c, directory, key, article):
    """Resolve an archived body by its first receipt, verifying provenance before display."""
    body = article["body"]
    if body == RAW_BODY:
        _, item = source_item(c, directory, key, article)
        body = item[5]
    try:
        return zlib.decompress(body).decode("utf-8")
    except (ValueError, TypeError, zlib.error):
        raise ArchiveError("正文校验未通过，请检查本机源本") from None


def reclean_receipt(directory, key, receipt):
    """CPU-heavy HTML parsing in an offline worker. No database, network or tokens."""
    try:
        _, data = read_receipt(directory, receipt)
        return parse_page(key, data)
    except (ArchiveError, TypeError, ValueError, KeyError, OverflowError, zlib.error):
        return None


def queued_pages(rows, directory, key, workers, limit):
    """Bound in-flight data. All comparisons remain on the caller's SQLite snapshot."""
    if workers is None:
        for row in rows:
            yield row, None
        return
    pending = deque()
    for row in rows:
        future = workers.submit(reclean_receipt, directory, key, dict(row))
        pending.append((row, future))
        if len(pending) >= limit:
            yield pending.popleft()
    while pending:
        yield pending.popleft()


def check_full_page(c, key, row, data, parsed=None):
    """Reclean every raw row, including repeats, without materialising the entire archive."""
    if row["cleaner"] != CLEANER:
        return False
    reasons = dict(c.execute("SELECT pos,reason FROM rejected WHERE page=?", (row["id"],)))
    if "out_of_window" in reasons.values():
        return (reasons == {i:"out_of_window" for i in range(row["raw_count"])} and
                row["invalid"] == row["raw_count"] and not row["added"] and not row["covered_from"])
    times, articles, rejected = parsed if parsed is not None else parse_page(key, data)
    if (dict(rejected) != reasons or row["invalid"] != len(rejected)
            or row["flagged"] != sum(bool(a[7]) for a in articles)
            or row["first"] != min(times, default=None) or row["last"] != max(times, default=None)):
        return False
    # Keep the first position for duplicates inside one page, exactly as INSERT OR IGNORE.
    unique = {}
    for article in articles:
        unique.setdefault(article[0], article)
    ids = list(unique)
    checked = added = 0
    for start in range(0, len(ids), 300):
        chunk = ids[start:start+300]
        placeholders = ",".join("?" for _ in chunk)
        for found in c.execute(f"SELECT * FROM articles WHERE id IN ({placeholders})", chunk):
            item = unique[found["id"]]
            if not matches_article(found, item, key) or found["page"] > row["id"]:
                return False
            if found["page"] == row["id"]:
                if found["pos"] != item[8]:
                    return False
                added += 1
            checked += 1
    return checked == len(unique) and added == row["added"]


def check_sample(c, key, row, data):
    """Check one item and its lineage per page without logging any content."""
    if not data["items"] or row["cleaner"] != CLEANER:
        return True
    pos = int(row["sha256"][:8], 16) % len(data["items"])
    excluded = c.execute("SELECT reason FROM rejected WHERE page=? AND pos=?", (row["id"],pos)).fetchone()
    if excluded and excluded[0] == "out_of_window":
        return True
    try:
        item = normalize(key, dict(zip(data["fields"], data["items"][pos])))
    except (TypeError, ValueError, OverflowError):
        return bool(c.execute("SELECT 1 FROM rejected WHERE page=? AND pos=?",
                              (row["id"], pos)).fetchone())
    found = c.execute("SELECT * FROM articles WHERE id=?", (item[0],)).fetchone()
    return (matches_article(found,item,key) and found["page"] <= row["id"]
            and (found["page"] != row["id"] or found["pos"] <= pos))


def verify(c, directory, deep=True, key=None, all_rows=False, *, workers=None,
           max_pending=4, progress=None):
    """Offline page checksums and accounting, with a sample or complete index comparison."""
    if all_rows and not (key and deep):
        raise ValueError("逐行核验需要来源和完整源本")
    if workers is not None and (not all_rows or max_pending < 1):
        raise ValueError("并行核验需要逐行模式和有效的页数上限")
    snapshot = not c.in_transaction
    if snapshot:
        c.execute("BEGIN")
    try:
        result = {"database": c.execute("PRAGMA quick_check").fetchone()[0], "broken": [],
                  "foreign_keys": len(c.execute("PRAGMA foreign_key_check").fetchall()),
                  "checked": 0, "samples": 0, "bad_samples": [], "rows_verified": 0,
                  "bad_index_pages": [], "bad_requests": []}
        if deep:
            rows = c.execute("SELECT * FROM pages ORDER BY id")
            next_update = time.monotonic() + 60
            for row, future in queued_pages(rows, directory, key, workers, max_pending):
                if key:
                    try:
                        check_request(row, key)
                    except (ArchiveError, TypeError, ValueError, KeyError, OverflowError, AttributeError):
                        result["bad_requests"].append(row["id"])
                try:
                    prepared = data = None
                    if future is not None:
                        prepared = future.result()
                        if prepared is None:
                            raise ArchiveError("源本读取或清洗失败")
                    else:
                        _, data = read_receipt(directory, row)
                    if all_rows:
                        if not check_full_page(c, key, row, data, prepared):
                            result["bad_index_pages"].append(row["id"])
                        else:
                            result["rows_verified"] += row["raw_count"]
                    elif key and row["cleaner"] == CLEANER and data["items"]:
                        result["samples"] += 1
                        if not check_sample(c, key, row, data):
                            result["bad_samples"].append(row["id"])
                except (ArchiveError, TypeError, ValueError, KeyError, zlib.error):
                    result["broken"].append(row["id"])
                result["checked"] += 1
                if progress and time.monotonic() >= next_update:
                    progress(result["checked"], result["rows_verified"])
                    next_update = time.monotonic() + 60
        stats = summary(c)
        result["index_count_ok"] = c.execute("SELECT count(*) FROM articles").fetchone()[0] == stats["articles"]
        result["rejected_count_ok"] = c.execute("SELECT count(*) FROM rejected").fetchone()[0] == stats["rejected"]
        result["bad_pages"] = c.execute("""SELECT count(*) FROM pages WHERE
            min(raw_count,added,flagged,invalid)<0 OR added+invalid>raw_count OR flagged>raw_count-invalid
            OR (covered_from IS NULL) != (covered_until IS NULL) OR covered_from>=covered_until""").fetchone()[0]
        verified = (all_rows and not result["bad_index_pages"] and not result["broken"]
                    and result["index_count_ok"] and result["rows_verified"] == stats["raw_rows"])
        result["ties"] = list(tied_seconds(c, directory, key, index_verified=verified))
        if deep and key:
            result["quiet_periods"] = [
                dict(start=stamp(a), until=stamp(b), days=(b-a).days)
                for a, b in quiet_periods(c)
            ]
        result["ok"] = (result["database"] == "ok" and not result["broken"] and
                        not any(t["unresolved"] for t in result["ties"]) and
                        not result["bad_requests"] and not result["bad_index_pages"] and (not all_rows or result["rows_verified"] == stats["raw_rows"]) and
                        not result["bad_samples"] and not result["bad_pages"] and not result["foreign_keys"]
                        and result["index_count_ok"] and result["rejected_count_ok"])
        return result
    finally:
        if snapshot:
            c.rollback()
