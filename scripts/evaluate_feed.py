#!/usr/bin/env python3
"""Offline ranking probe. Never reads the saved portfolio, writes reports or contacts a provider."""
import argparse
from collections import Counter
import json
import re
import sqlite3
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from macro import core, feed, portfolio, reading
from macro.store import Store

SCENARIOS = [
    ("市场概览", "general", []), ("现金观望", "cash", []),
    ("A 股", "A", []), ("港股", "HK", []), ("美股", "US", []),
    ("招商银行", "custom", ["600036.SH"]), ("宁德时代", "custom", ["300750.SZ"]),
    ("全部示例证券", "all", []),
]


def review_daily_releases(rows):
    """Flag same-day topics independently of the production deduper.

    Related forecasts, revisions and conflicting figures can be legitimate.
    This is a manual review queue, not a count of definite duplicates.
    """
    counts = Counter()
    for row in rows:
        if row.get("kind") != "news":
            continue
        title = re.sub(r"\s+", "", row["title"])
        if re.search("LPR|贷款市场报价利率", title, re.I):
            counts[row["date"], "lpr"] += 1
        if re.search("人民币[兑对]美元(?:汇率)?中间价", title):
            counts[row["date"], "fixing"] += 1
    return sum(n > 1 for n in counts.values())


def measure(store, cutoff, runs=1):
    results = []
    for label, mode, ids in SCENARIOS:
        profile = portfolio.effective(dict(portfolio.baseline(), selection_mode=mode, selected_ids=ids))
        durations, orders = [], set()
        for _ in range(runs):
            start = time.perf_counter()
            ranked, stats = reading.ranked(store, profile, cutoff)
            durations.append(1000 * (time.perf_counter()-start))
            orders.add(tuple(e["id"] for e in ranked[:10]))
        rows = ranked[:5]
        top = rows[0] if rows else {}
        labels = [e["ranking"] for e in rows]
        # No article text, issuer holdings, URLs, or customer profile in the output.
        results.append(dict(
            scenario=label, scanned=stats["scanned"], channels=stats["channels"],
            unavailable=stats["unavailable"], retrieved=stats["retrieved"],
            candidates=len(ranked), first_five=len(rows),
            repeated_titles=len(rows)-len({feed.normalized_title(x["title"]) for x in rows}),
            daily_topics_to_review=review_daily_releases(rows),
            multiple_outlets=sum(bool(e.get("also_reported_by")) for e in rows),
            issuer_or_sector=sum(r["basis"] in ("企业点名", "行业点名") for r in labels),
            subjects=len({r["subject"] for r in labels}),
            first=core.digest(top["id"]) if rows else None, basis=labels[0]["basis"] if rows else None,
            topic=labels[0]["factor"] if rows else None, topic_type=labels[0]["category"] if rows else None,
            source_type=labels[0]["source"] if rows else None,
            conflicts=sum(e.get("status") == "conflict" for e in rows),
            median_ms=round(statistics.median(durations), 1),
            stable_top_ten=(len(orders) == 1) if runs > 1 else None))
    return dict(cutoff=cutoff.isoformat(), rule_version=core.RULE_VERSION, runs=runs,
                distinct_first=len({x["first"] for x in results if x["first"]}), results=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=ROOT)
    parser.add_argument("--at", help="fixed ISO-8601 cutoff including time zone")
    parser.add_argument("--runs", type=int, default=1, choices=range(1, 11))
    args = parser.parse_args()
    try:
        cutoff = core.dt(args.at or core.now())
        if cutoff > core.dt(core.now()):
            parser.error("截止时间须不晚于当前时刻")
        result = measure(Store(args.workspace, read_only=True), cutoff, args.runs)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.error("请核对本地资料库与截止时间（含时区）：" + type(exc).__name__)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(any(r["unavailable"] or r["stable_top_ten"] is False for r in result["results"]))


if __name__ == "__main__":
    sys.exit(main())
