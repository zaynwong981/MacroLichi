"""A portable, independent manifest for each channel's private raw archive."""
import hashlib
import json
import os
import shutil
import tempfile
from itertools import chain
from pathlib import Path

from . import core, corpus

VERSION = 1
FILENAME = "pages.jsonl"


def line(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))+"\n").encode()


def export(c, directory, key):
    """Atomic manifest of a consistent SQLite cursor. No articles or request credentials."""
    corpus.api_for(key)
    directory = Path(directory)
    if directory.is_symlink() or directory.parent.is_symlink():
        raise corpus.ArchiveError("归档路径不能是符号链接")
    digest = hashlib.sha256()
    handle = tempfile.NamedTemporaryFile(dir=directory, delete=False)
    count = 0
    try:
        with handle:
            def write(obj):
                value = line(obj)
                digest.update(value)
                handle.write(value)
            write(dict(version=VERSION, key=key, created_at=core.now()))
            for row in c.execute("SELECT * FROM pages ORDER BY id"):
                receipt = dict(row)
                receipt["params"] = json.loads(receipt["params"])
                write(receipt)
                count += 1
            footer = dict(pages=count, sha256=digest.hexdigest())
            handle.write(line(footer))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, directory/FILENAME)
        return footer
    finally:
        if os.path.exists(handle.name):
            os.unlink(handle.name)


def records(directory, key):
    """Validate the full manifest before recleaning even the first page."""
    corpus.api_for(key)
    digest = hashlib.sha256()
    with (Path(directory)/FILENAME).open("rb") as stream:
        first = stream.readline()
        header = json.loads(first)
        if header.get("key") != key or header.get("version") != VERSION:
            raise corpus.ArchiveError("清单版本或来源不匹配")
        digest.update(first)
        count = 0
        for raw in stream:
            obj = json.loads(raw)
            if "pages" in obj:
                if (count != obj["pages"] or obj["sha256"] != digest.hexdigest()
                        or stream.read(1)):
                    raise corpus.ArchiveError("清单校验失败")
                break
            count += 1
            if obj["id"] != count or obj["params"]["api_name"] != corpus.api_for(key):
                raise corpus.ArchiveError("清单页序号或接口异常")
            corpus.check_request(obj, key)
            digest.update(raw)
        else:
            raise corpus.ArchiveError("清单缺少校验尾行")
        stream.seek(len(first))
        for _ in range(count):
            yield json.loads(stream.readline())


def rebuild(data, destination, key):
    """Write only a new index. Never replace a live database or duplicate licensed blobs."""
    directory = corpus.location(data, key)
    output = corpus.location(destination, key)
    if output.exists():
        raise corpus.ArchiveError("重建目标已存在，拒绝覆盖")
    items = records(directory, key)
    first = next(items, None)
    if first is None:
        raise corpus.ArchiveError("清单中没有可用页")
    with corpus.connect(destination, key, write=True) as c:
        for row in chain([first], items):
            if shutil.disk_usage(output).free < corpus.DISK_RESERVE:
                raise corpus.Unavailable("可用空间不足，保留已完成的源本和重建进度")
            raw, page = corpus.read_receipt(directory, row)
            parsed = corpus.parse_page(key, page)
            params = row["params"]["params"]
            if (("start_date" in params and any(
                    not params["start_date"] <= t <= params["end_date"] for t in parsed[0]))
                    or ("date" in params and any(t[:10].replace("-","")!=params["date"] for t in parsed[0]))):
                parsed = ([], [], [(idx, "out_of_window") for idx in range(len(page["items"]))])
            corpus.save_page(c, directory, key, row["params"], raw, page, row["fetched"],
                             row["covered_from"], row["covered_until"], parsed, existing=True)
        summary = corpus.summary(c)
        audit = corpus.verify(c, directory, deep=False, key=key)
    if not audit["ok"]:
        raise corpus.ArchiveError("重建索引未通过核验")
    return dict(key=key, **summary, audit=audit)


def compact(c, directory, verified, now):
    """Drop only redundant long-form body caches after complete offline verification.

    A page is immutable. Keep its indexed title, lead, URL, full-content ID and
    first (page, position) intact. Restrict maintenance to the verified receipt
    numbers, so a concurrent append cannot be included accidentally.
    """
    audit = verified["audit"]
    last_page = verified["pages"]
    if (verified["key"] != "major_news" or not audit["ok"] or not verified["complete_windows"]
            or verified["unresolved_ties"] or not last_page
            or last_page != audit["checked"] or verified["manifest"]["pages"] != last_page
            or audit["rows_verified"] != verified["raw_rows"]):
        raise corpus.ArchiveError("需先逐行核验源本和索引并生成清单")
    # Reopen the portable manifest independently before changing any cache.
    restored_pages = sum(1 for _ in records(directory, "major_news"))
    if restored_pages != last_page:
        raise corpus.ArchiveError("清单页数发生变化，请重新核验")

    def size():
        return c.execute("PRAGMA page_count").fetchone()[0] * c.execute("PRAGMA page_size").fetchone()[0]

    def reserve():
        # SQLite can need two temporary copies during VACUUM.
        if shutil.disk_usage(directory).free < 2*size() + corpus.DISK_RESERVE:
            raise corpus.Unavailable("整理空间不足，未处理部分可重新核验后继续")

    before = size()
    cutoff = corpus.stamp(corpus.local(now)-corpus.BODY_CACHE_DAYS*corpus.DAY)
    high = c.execute("SELECT coalesce(max(rowid),0) FROM articles").fetchone()[0]
    converted = 0
    # Bounded transactions keep the WAL small and let foreground readers continue.
    for start in range(1, high+1, 8192):
        reserve()
        with c:
            result = c.execute("""UPDATE articles SET body=? WHERE rowid BETWEEN ? AND ?
                AND page<=? AND published<? AND length(body)>?""",
                (corpus.RAW_BODY, start, min(high, start+8191), last_page, cutoff, len(corpus.RAW_BODY)))
            converted += result.rowcount
    if converted or c.execute("PRAGMA freelist_count").fetchone()[0]:
        reserve()
        c.execute("VACUUM")
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    if (c.execute("PRAGMA quick_check").fetchone()[0] != "ok"
            or c.execute("SELECT count(*) FROM articles WHERE page<=?", (last_page,)).fetchone()[0]
            != verified["articles"]):
        raise corpus.ArchiveError("精简后索引复核未通过，请从源本重建")
    after = size()
    return dict(before_bytes=before, after_bytes=after, saved_bytes=before-after,
                references_added=converted, cached_since=cutoff, verified_through_page=last_page)
