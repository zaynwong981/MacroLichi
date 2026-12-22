#!/usr/bin/env python3
"""Explicit one-off local archive, resumable across days. No LLM or scheduling."""
import argparse
import concurrent.futures
import json
import multiprocessing
import os
import sqlite3
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from macro import archive_publishers, core, corpus, receipts

DATA = ROOT / "data"
LOCK = threading.Lock()


def log(value):
    with LOCK:
        print(json.dumps(value, ensure_ascii=False), flush=True)


class Pacer:
    def __init__(self, rpm):
        self.interval = 60 / rpm
        self.next = 0
        self.lock = threading.Lock()
        self.stopped = threading.Event()

    def wait(self):
        while not self.stopped.is_set():
            with self.lock:
                delta = self.next - time.monotonic()
                if delta <= 0:
                    self.next = time.monotonic() + self.interval
                    return
            self.stopped.wait(delta)
        raise corpus.Unavailable("已暂停")

    def backoff(self):
        with self.lock:
            self.interval = max(self.interval, min(self.interval * 1.15, 3))
            self.next = max(self.next, time.monotonic()+65)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", action="store_true", help="read paid sources and archive locally")
    p.add_argument("--manifest", action="store_true", help="verify and save a portable checksummed pages.jsonl per source")
    p.add_argument("--rebuild", action="store_true", help="reclean from manifests to a fresh offline index")
    p.add_argument("--verify", action="store_true", help="verify every saved raw page offline")
    p.add_argument("--compact", action="store_true",
                   help="fully verify major_news, export its manifest and reclaim old cached bodies offline")
    p.add_argument("--close-year", type=int, metavar="YYYY",
                   help="after year-end, fill that year and recheck late December. With --run also update manifests")
    p.add_argument("--all-rows", action="store_true", help="with --verify, reclean every page and compare every index record")
    selection = p.add_mutually_exclusive_group()
    selection.add_argument("--source", action="append", choices=corpus.ACTIVE + (corpus.BROADCAST,))
    selection.add_argument("--news", action="store_true", help="nine flash sources and major_news only")
    p.add_argument("--recheck-quiet", action="store_true",
                   help="after backfill, re-read 30+ silent days in separate 28-day windows")
    p.add_argument("--reconcile-publishers", action="store_true",
                   help="check unresolved major_news seconds independently by observed publisher")
    p.add_argument("--include-isolated", action="store_true", help="also archive broadcasts in a separate directory")
    p.add_argument("--today-broadcast", action="store_true",
                   help="also retain today's isolated issue after 22:35 without claiming a complete day")
    p.add_argument("--since", help="inclusive China local date/time, default last ten calendar years, broadcasts no earlier than 2017")
    p.add_argument("--until", help="exclusive China local date/time, default now, broadcasts through yesterday")
    p.add_argument("--pages", type=int, help="optional per-source page budget")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--audit-processes", type=int, default=1,
                   help="1-6 offline parsing processes, only with --verify --all-rows")
    p.add_argument("--rpm", type=int, default=90)
    p.add_argument("--refresh", action="store_true", help="also recheck already captured windows")
    args = p.parse_args()
    if args.compact:
        if args.source != ["major_news"] or args.run or args.include_isolated or args.rebuild or args.close_year is not None:
            p.error("精简历史正文缓存需单独使用 --compact --source major_news，全程离线")
        args.verify = args.all_rows = args.manifest = True
    if args.close_year is not None:
        if (args.since or args.until or args.refresh or args.today_broadcast or args.pages is not None
                or args.rebuild or args.recheck_quiet or args.reconcile_publishers):
            p.error("年度补采不能同时指定其他时间、页数、重建或专项复核")
        year = args.close_year
        current = corpus.local(core.now())
        if not max(2017, current.year-10) <= year < current.year:
            p.error("只能在北京时间次年 1 月 1 日后补采近十个已结束的自然年，最早为 2017 年")
        args.since, args.until = f"{year}-01-01", f"{year+1}-01-01"
        if args.run:
            args.manifest = True
    if not 1 <= args.workers <= 8 or not 1 <= args.rpm <= 180 or (args.pages is not None and args.pages < 1):
        p.error("并发数、频率或窗口数超出范围")
    if not 1 <= args.audit_processes <= 6 or (args.audit_processes > 1 and not args.all_rows):
        p.error("--audit-processes 仅可在逐行核验时指定 1 至 6 个本机解析进程")
    if args.manifest:
        args.verify = True
    if args.all_rows and not args.verify:
        p.error("--all-rows 需与 --verify 一起使用")
    if args.rebuild and (args.run or args.verify or args.manifest or args.since or args.until or args.pages):
        p.error("离线重建仅使用现有清单，请单独运行")
    if args.recheck_quiet and (not args.run or args.pages or args.refresh):
        p.error("长空档复查需单独与 --run 使用，不接受 --pages 或 --refresh")
    if args.reconcile_publishers and (not args.run or args.source != ["major_news"]
                                     or args.refresh or args.recheck_quiet or args.include_isolated):
        p.error("出版方复核需单独使用 --run --source major_news --reconcile-publishers")
    if args.pages and not args.run:
        p.error("--pages 仅适用于 --run")
    if args.refresh and not (args.since and args.run):
        p.error("复查已有窗口需指定 --since")
    os.umask(0o077)
    keys = args.source or [k for k in corpus.ACTIVE if not args.news or k != "npr"]
    keys = list(dict.fromkeys(keys + ([corpus.BROADCAST] if args.include_isolated else [])))
    if corpus.BROADCAST in keys and not args.include_isolated:
        p.error("独立文字稿仅在 --include-isolated 下运行")
    now = corpus.local(core.now())
    if args.today_broadcast:
        if (not args.run or not args.include_isolated or args.until or args.pages or args.recheck_quiet):
            p.error("--today-broadcast 需与 --run --include-isolated 一起使用，不能指定截止时刻、页数或空档复核")
        if now.hour*60+now.minute < 22*60+35:
            p.error("北京时间 22:35 后可单独补录当晚文字稿")
    try:
        end = corpus.local(args.until) if args.until else now
        requested_start = corpus.local(args.since) if args.since else None
    except ValueError:
        p.error("日期请使用 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS")
    if end > now:
        p.error("不能将未来日期记为已检查")
    if requested_start and requested_start >= end:
        p.error("起点须早于终点")
    pacer = Pacer(args.rpm)
    destination = DATA/"rebuilds"/core.now().replace(":","-")
    if args.rebuild:
        log(dict(index_directory=str(destination.relative_to(ROOT)), offline=True))
    def run(key, first_pass=False):
        broadcast = key == corpus.BROADCAST
        stop = end.replace(hour=0, minute=0, second=0) if broadcast else end

        def first_day():
            start = requested_start or corpus.research_start(stop)
            if broadcast:
                return max(start.replace(hour=0, minute=0, second=0), datetime(2017, 1, 1))
            return start

        start = first_day()
        directory = corpus.location(DATA, key)
        if not args.run and not args.rebuild and not (directory/"index.sqlite3").exists():
            log({"key": key, "status": "not_started"})
            return False
        last = [None]
        checkpoint = [stop]
        def progress(x):
            if "reconciled" not in x:
                checkpoint[0] = corpus.local(x["cursor"])
            if last[0] is None or time.monotonic() - last[0] > 60:
                log(x)
                last[0] = time.monotonic()
        try:
            if args.rebuild:
                log(receipts.rebuild(DATA, destination, key))
                return True
            with corpus.connect(DATA, key, args.run or args.compact) as c:
                # An offline verification, manifest or historical quiet-period check
                # must not create a fresh "gap" between the last pull and this command.
                use_checkpoint = (args.recheck_quiet or args.reconcile_publishers
                                  or (not args.run and (args.verify or args.manifest)))
                if use_checkpoint and not args.until:
                    through = corpus.summary(c)["through"]
                    if through:
                        stop = corpus.local(through)
                        start = first_day()
                        if stop > now or start >= stop:
                            raise corpus.ArchiveError("请核对起点和现有语料截止时间")
                evening = broadcast and args.today_broadcast and not first_pass
                if args.run and (start < stop or evening):
                    budget = 2 if first_pass else args.pages
                    start_pages = corpus.summary(c)["pages"]

                    supplements = dict(pages=0, raw_rows=0, articles=0, rejected=0)

                    def collect(lo, hi, force=False, span=None, provisional=False):
                        checkpoint[0] = hi
                        for attempt in range(6):
                            try:
                                if args.reconcile_publishers:
                                    archive_publishers.reconcile(c, directory, pacer.wait, progress,
                                                                 supplements, lo, hi, budget)
                                    return
                                left = None if budget is None else budget-(corpus.summary(c)["pages"]-start_pages)
                                # Force only the remainder after a throttle. A completed window
                                # can still need the separate same-second reconciliation.
                                cursor = checkpoint[0] if force and checkpoint[0] > lo else hi
                                corpus.pull(c, directory, key, lo, cursor, pacer.wait, progress,
                                            max_pages=left, force=force and checkpoint[0] > lo,
                                            initial_span=span, provisional=provisional, resume_at=now)
                                return
                            except corpus.Throttled:
                                if attempt == 5:
                                    raise
                                pacer.backoff()
                                log({"key": key, "status": "cooldown"})

                    if args.recheck_quiet:
                        if list(corpus.missing(c, start, stop)):
                            raise corpus.ArchiveError("先完成指定窗口的断点回补，再复查长空档")
                        for a, b in list(corpus.quiet_periods(c)):
                            lo, hi = max(a,start), min(b,stop)
                            while lo < hi:
                                right = min(lo+28*corpus.DAY, hi)
                                collect(lo, right, True, right-lo)
                                lo = right
                    elif start < stop:
                        collect(start, stop, args.refresh)
                        if args.close_year is not None and not first_pass:
                            # Only recheck the year-end tail for delayed releases and revisions.
                            collect(stop - (7 if key == "npr" else 3)*corpus.DAY, stop, True)
                    if evening:
                        collect(stop, stop+corpus.DAY, force=True, provisional=True)
                if first_pass:
                    return True
                c.execute("BEGIN")
                info = corpus.summary(c)
                if args.reconcile_publishers and start < stop:
                    info["publisher_probes"] = supplements
                if evening:
                    info["provisional_issue"] = stop.date().isoformat()
                gaps = list(corpus.missing(c, start, stop))
                info.update(key=key, gaps=len(gaps), since=corpus.stamp(start), until=corpus.stamp(stop),
                            next_gap=[corpus.stamp(x) for x in gaps[-1]] if gaps else None)
                if not gaps and not broadcast:
                    info["pending_rechecks"] = len(corpus.collection_windows(c, key, start, stop, now))
                if args.close_year is not None:
                    info["year"] = args.close_year
                    info["year_articles"] = c.execute(
                        "SELECT count(*) FROM articles WHERE published>=? AND published<?",
                        (info["since"], info["until"])).fetchone()[0]
                    if args.run:
                        info["rechecked_from"] = corpus.stamp(stop - (7 if key == "npr" else 3)*corpus.DAY)
                if args.verify:
                    def audit_progress(checked, verified):
                        with LOCK:
                            print(f"{key}  核对 {checked}/{info['pages']} 页，逐行复核 {verified} 行",
                                  file=sys.stderr, flush=True)
                    info["audit"] = corpus.verify(c, directory, key=key, all_rows=args.all_rows,
                        workers=parsers, max_pending=args.audit_processes+1, progress=audit_progress)
                info["complete_windows"] = not gaps
                if args.verify:
                    ties = info["audit"]["ties"]
                else:
                    ties = corpus.tied_seconds(c, directory, key, since=start, until=stop)
                differences = [tie for tie in ties if tie["unresolved"]]
                info["unresolved_ties"] = len(differences)
                if differences:
                    info["tie_examples"] = differences[:10]
                if args.manifest:
                    # Keep the last good manifest intact on any failed verification.
                    if info.get("audit", {}).get("ok", True) and not gaps and not info["unresolved_ties"]:
                        info["manifest"] = receipts.export(c, directory, key)
                        if args.compact:
                            c.rollback()
                            info["compaction"] = receipts.compact(c, directory, info, now)
                    else:
                        info["manifest_skipped"] = True
                log(info)
                return ((not gaps or bool(args.pages and not (args.verify or args.manifest))) and not info["unresolved_ties"]
                        and info.get("audit", {}).get("ok", True))
        except (corpus.ArchiveError, OSError, ValueError, KeyError, TypeError, sqlite3.Error,
                concurrent.futures.BrokenExecutor) as exc:
            log({"key": key, "status": "partial", "reason": str(exc) if isinstance(exc, corpus.ArchiveError) else type(exc).__name__})
            return False
    # Get fresh pages for every channel before deep history. Longer queues first.
    order = ["major_news", "news-sina", corpus.BROADCAST, "news-jinrongjie", "news-10jqka",
             "news-wallstreetcn", "news-eastmoney", "news-yicai", "news-cls", "news-fenghuang",
             "news-yuncaijing", "npr"]
    keys.sort(key=order.index)
    parsers = None
    if args.audit_processes > 1:
        parsers = concurrent.futures.ProcessPoolExecutor(
            max_workers=args.audit_processes, mp_context=multiprocessing.get_context("spawn"))
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            try:
                if args.run and not args.refresh and not args.recheck_quiet and args.pages is None and len(keys) > 1:
                    list(pool.map(lambda key: run(key, True), keys))
                results = list(pool.map(run, keys))
            except KeyboardInterrupt:
                pacer.stopped.set()
                raise
    except KeyboardInterrupt:
        return 130
    finally:
        if parsers is not None:
            parsers.shutdown(wait=True, cancel_futures=True)
    return 0 if all(results) or not (args.run or args.verify or args.rebuild or args.manifest) else 1


if __name__ == "__main__":
    sys.exit(main())
