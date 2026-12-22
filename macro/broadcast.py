"""Local, read-only publication of cleaned News Broadcast stories.

The paid receipt archive stays separate. The derived index contains titles, leads
and pointers only. A selected text is reconstructed from its verified receipt.
"""
import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from . import core, corpus

KEY = "broadcast"
VERSION = "broadcast-1"
LABEL = "央视《新闻联播》整理稿"
CHANNEL = "资讯 · 新闻联播整理稿"
LINK = "https://tv.cctv.com/lm/xwlb/"
PREFIX = re.compile(r"^(?:(?:央视网消息|央视网讯|央视网|央视新闻)(?:[（(《]新闻联播[）)》])?|"
                    r"新闻联播|主持人|播音员)(?:[：:，,]\s*|\s+)")
END = re.compile(r"(?:[（(]央视网[）)]|(?:责任编辑|编辑|责编)[：:][\u4e00-\u9fff ]{2,12})\s*$")
ROUNDUP = re.compile(r"联播快讯|国内快讯|国际快讯|联播简讯")
# Split only on an explicit new heading. Old plaintext frequently has no
# separators at all. Keep that edition intact instead of guessing its claims.
HEADING = re.compile(r"(?:^|(?<=[。！？\n]))\s*(?:【([^】\n]{4,72})】|\[([^\]\n]{4,72})\])\s*")
BREAK = re.compile(r"(?<=[。！？])(?=[^”’」』])")


def clean(title, content):
    title = re.sub(r"^(?:\[新闻联播\]|【新闻联播】|《新闻联播》)\s*", "", corpus.plain(title)).strip()
    body = PREFIX.sub("", corpus.plain(content)).strip()
    body = re.sub(r"^各位观众[，,]?(?:晚上好|大家好)[！!，,。]?(?:欢迎收看(?:今天的)?《?新闻联播》?[。！!])?", "", body).strip()
    body = END.sub("", body).strip()
    if not title or not body or len(body) < 8 or body == title:
        return []
    if body.startswith(title) and len(body) > len(title)+10 and body[len(title)] in " \n：:":
        body = body[len(title):].lstrip(" \n：:")
    pieces = []
    if ROUNDUP.search(title):
        headings = list(HEADING.finditer(body))
        if len(headings) > 1 and not body[:headings[0].start()].strip():
            pieces = [((h[1] or h[2]).strip(), body[h.end():j.start() if j else None].strip())
                      for h, j in zip(headings, headings[1:]+[None])]
            if not all(len(text) >= 8 for _, text in pieces):
                pieces = []
    cleaned = []
    for headline, text in pieces or [(title, body)]:
        paragraphs = []
        for block in text.splitlines():
            buf = ""
            for part in BREAK.split(block.strip()):
                if buf and (len(buf)+len(part) > 155 or (ROUNDUP.search(title) and not pieces)):
                    paragraphs.append(buf)
                    buf = ""
                buf += part
            if buf:
                paragraphs.append(buf)
        cleaned.append((headline, "\n\n".join(paragraphs), "分条" if pieces else
                        "合辑" if ROUNDUP.search(title) else "单篇"))
    return cleaned


def path(data):
    return Path(data) / "derived" / (VERSION + ".sqlite3")


@contextmanager
def _connect(data, write=False):
    p = path(data)
    if p.is_symlink() or p.parent.is_symlink():
        raise corpus.ArchiveError("联播整理索引不能使用符号链接")
    if write:
        p.parent.mkdir(mode=0o700, exist_ok=True)
    db = sqlite3.connect(p.resolve().as_uri() + ("?mode=rwc" if write else "?mode=ro"), uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        if write:
            os.chmod(p, 0o600)
            db.executescript("""
                CREATE TABLE IF NOT EXISTS receipts(page INTEGER PRIMARY KEY,sha TEXT,fetched TEXT,
                    raw_count INTEGER,skipped INTEGER,day TEXT,complete INTEGER);
                CREATE INDEX IF NOT EXISTS receipt_day ON receipts(day);
                CREATE TABLE IF NOT EXISTS stories(id TEXT PRIMARY KEY,day TEXT,title TEXT,lead TEXT,
                    page INTEGER,pos INTEGER,part INTEGER,style TEXT,known TEXT,digest TEXT);
                CREATE INDEX IF NOT EXISTS story_day ON stories(day,pos,part);
            """)
        yield db
    finally:
        db.close()


def _id(day, title, text):
    return hashlib.sha256("\0".join((VERSION, day, title, text)).encode()).hexdigest()[:40]


def _stories(page, directory):
    corpus.check_request(page, corpus.BROADCAST)
    _, data = corpus.read_receipt(directory, page)
    if not data["items"]:
        return [], 0
    if not set(("date", "title", "content")).issubset(data["fields"]):
        raise corpus.ArchiveError("新闻联播原始字段缺失")
    stories, skipped = [], 0
    for pos, values in enumerate(data["items"]):
        if len(values) != len(data["fields"]):
            raise corpus.ArchiveError("新闻联播记录列数不一致")
        item = dict(zip(data["fields"], values))
        if str(item["date"]) != page["day"].replace("-", ""):
            raise corpus.ArchiveError("新闻联播播出日期与源本不一致")
        parts = clean(item["title"], item["content"])
        skipped += not parts
        for part, (title, text, style) in enumerate(parts):
            stories.append((_id(page["day"], title, text), page["day"], title[:260], text[:180],
                            page["id"], pos, part, style, page["fetched"], page["sha256"]))
    return stories, skipped


def build(data):
    """Verify once per receipt. Re-running only reads newly appended pages."""
    directory = corpus.location(data, corpus.BROADCAST)
    if not (directory / "index.sqlite3").is_file():
        return dict(added=0, checked=0, skipped=0)
    checked = skipped = added = 0
    with corpus.connect(data, corpus.BROADCAST) as src, _connect(data, True) as dst:
        saved = {row[0]: row[1] for row in dst.execute("SELECT page,sha FROM receipts")}
        for page in src.execute("SELECT * FROM pages ORDER BY id"):
            if page["id"] in saved:
                if page["sha256"] != saved[page["id"]]:
                    raise corpus.ArchiveError("联播源本目录发生变化，需重新核对整理索引")
                continue
            try:
                key = json.loads(page["params"])["params"]["date"]
                day = date.fromisoformat(f"{key[:4]}-{key[4:6]}-{key[6:]}").isoformat()
                rows, omitted = _stories(dict(page, day=day), directory)
            except (KeyError, TypeError, ValueError, IndexError):
                raise corpus.ArchiveError("联播归档字段或日期无效，未发布该页") from None
            with dst:
                before = dst.total_changes
                dst.executemany("INSERT OR IGNORE INTO stories VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
                added += dst.total_changes-before
                dst.execute("INSERT INTO receipts VALUES(?,?,?,?,?,?,?)",
                            (page["id"],page["sha256"],page["fetched"],page["raw_count"],omitted,day,
                             int(bool(page["covered_from"] and page["covered_until"]))))
            checked += 1
            skipped += omitted
    return dict(added=added, checked=checked, skipped=skipped)


def inventory(data):
    if not path(data).is_file():
        return None
    with _connect(data) as db:
        row = db.execute("""SELECT count(*) articles,min(day) first,max(day) latest,
                            count(DISTINCT day) story_days FROM stories""").fetchone()
        stats = db.execute("""SELECT count(*) pages,sum(raw_count) raw_rows,sum(skipped) rejected,
                              count(DISTINCT day) checked_days, max(fetched) checked_at,
                              max(CASE WHEN complete THEN day END) through FROM receipts""").fetchone()
        return dict(**dict(row), **dict(stats), key=KEY, name=LABEL, date_only=True)


def detail(data, identifier):
    if not isinstance(identifier, str) or not re.fullmatch("[0-9a-f]{40}", identifier):
        raise ValueError("联播记录编号无效")
    with _connect(data) as db:
        row = db.execute("SELECT * FROM stories WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise ValueError("未找到整理稿")
    with corpus.connect(data, corpus.BROADCAST) as src:
        page = src.execute("SELECT * FROM pages WHERE id=?", (row["page"],)).fetchone()
        if not page or page["sha256"] != row["digest"]:
            raise corpus.ArchiveError("整理稿与源本位置不符")
        corpus.check_request(page, corpus.BROADCAST)
        _, raw = corpus.read_receipt(corpus.location(data, corpus.BROADCAST), page)
        try:
            record = dict(zip(raw["fields"], raw["items"][row["pos"]]))
            title, text, style = clean(record["title"], record["content"])[row["part"]]
        except (KeyError, TypeError, IndexError):
            raise corpus.ArchiveError("联播原始记录已变化") from None
        if _id(row["day"], title, text) != identifier:
            raise corpus.ArchiveError("联播整理稿校验失败")
        return dict(title=title, content=text[:60000], truncated=len(text)>60000, publisher=LABEL,
                    published=row["day"], known_at=row["known"], cleaner=VERSION, digest=row["digest"],
                    position=row["pos"], flags=[style], url=LINK, cleaned_only=True, style=style)


def browse(data, day, query="", page=1):
    if not isinstance(page, int) or not 1 <= page <= 100000 or len(query)>120:
        raise ValueError("联播整理稿查询参数无效")
    day = date.fromisoformat(day).isoformat()
    where = " WHERE day=? AND (instr(lower(title),lower(?)) OR instr(lower(lead),lower(?)))"
    args = (day, query, query)
    with _connect(data) as db:
        total = db.execute("SELECT count(*) FROM stories"+where, args).fetchone()[0]
        pages = max(1, (total+24)//25)
        page = min(page, pages)
        rows = db.execute("SELECT id,title,day AS published,style FROM stories"+where+
                          " ORDER BY pos,part,id LIMIT 25 OFFSET ?", (*args, (page-1)*25)).fetchall()
        done = db.execute("SELECT max(complete) FROM receipts WHERE day=?", (day,)).fetchone()[0]
        previous = db.execute("SELECT max(day) FROM stories WHERE day<?", (day,)).fetchone()[0]
        following = db.execute("SELECT min(day) FROM stories WHERE day>?", (day,)).fetchone()[0]
    return dict(key=KEY, day=day, total=total, pages=pages, page=page, date_only=True,
                coverage="checked" if done else "partial" if done is not None else "unseen",
                rows=[dict(r, publisher=LABEL, flags="") for r in rows],
                empty=dict(previous=previous, following=following), through=None)


def events(data, first, last, cutoff):
    """Day-precision news. Never turn the storage key at midnight into publication time."""
    from . import signals
    if not path(data).is_file():
        return
    last = min(last, cutoff.astimezone(core.CN).date())
    with _connect(data) as db:
        rows = db.execute("""SELECT * FROM stories WHERE day BETWEEN ? AND ? ORDER BY day DESC,pos,part""",
                          (first.isoformat(), last.isoformat()))
        for row in rows:
            if core.dt(row["known"]) > cutoff:
                continue
            # Keep unsplit collections out of issuer matching and investor prompts.
            if row["style"] == "合辑" or signals.NOISE.search(row["title"]):
                continue
            factors = signals.classify(row["title"])
            if not factors and len(row["title"]) <= 25:
                factors = signals.classify(row["title"] + " " + row["lead"][:90])
            yield dict(id="tv-story-"+row["id"], version=row["id"], broadcast=row["id"],
                       title=row["title"], country="CN", date=row["day"], precision="date",
                       source_name=LABEL, source_url=LINK, quote=row["lead"], factors=factors,
                       known_at=row["known"], kind="news", fact_status="联播整理稿 · 仅播出日",
                       actual=None, forecast=None)
