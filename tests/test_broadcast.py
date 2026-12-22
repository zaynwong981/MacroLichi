"""Only synthetic receipts. No subscription, personal database or external requests."""
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from macro import (briefing, broadcast, channels, core, corpus, feed, governance, investment_evidence,
                   reading, refresh, sources)
from macro.service import Service

DAY = "2026-12-21"
DAY_KEY = "20261221"
WHEN = "2026-12-21T22:40:00+08:00"
TITLE = "中国人民银行下调贷款市场报价利率"
BODY = "央视网消息（新闻联播）：<p>合成样本，央行本月公布贷款利率。资金成本是否下降，需要核对贷款合同。</p>责任编辑：测试"
SAMPLE = [[DAY_KEY, "【新闻联播】" + TITLE, BODY],
          [DAY_KEY, "国际联播快讯", "第一则合成快讯讲述一项计划。第二则消息记录另一件无关的事情。"],
          [DAY_KEY, "国内联播快讯", "【合成交通项目】首条人工构造的测试快讯。【合成产业动态】第二条用于验证分隔的快讯。"],
          [DAY_KEY, "缺失正文", ""], [DAY_KEY, "重复标题", "重复标题"]]


def receipt(day=DAY_KEY, items=None):
    data = dict(fields=["date", "title", "content"], items=SAMPLE if items is None else items, has_more=False)
    payload = dict(api_name=corpus.BROADCAST, params=dict(date=day), fields=corpus.FIELDS[corpus.BROADCAST])
    return payload, json.dumps(dict(code=0, data=data), ensure_ascii=False).encode(), data


def save(data, day=DAY_KEY, items=None, known=WHEN, complete=True):
    start = datetime.strptime(day, "%Y%m%d")
    lo, hi = (start, start+corpus.DAY) if complete else (None, None)
    with corpus.connect(data, corpus.BROADCAST, write=True) as db:
        corpus.save_page(db, corpus.location(data, corpus.BROADCAST), corpus.BROADCAST,
                         *receipt(day, items), known, lo, hi)


class Broadcast(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.secret = patch.object(sources, "secret", return_value="")
        self.secret.start()
        self.addCleanup(self.secret.stop)
        self.network = patch.object(sources, "request", side_effect=AssertionError("unexpected network"))
        self.http = self.network.start()
        self.addCleanup(self.network.stop)
        self.s = Service(tmp.name)
        self.data = self.s.store.path.parent
        self.s.save_sources(dict.fromkeys(channels.OPTIONS, False))

    def test_clean_deduplicate_resume_and_read_only_detail(self):
        self.assertIsNone(broadcast.inventory(self.data))
        save(self.data)
        self.assertEqual(reading.inventory(self.data), [])
        self.assertEqual(broadcast.build(self.data), dict(added=4, checked=1, skipped=2))
        self.assertEqual(broadcast.build(self.data), dict(added=0, checked=0, skipped=0))
        save(self.data, known="2026-12-22T08:00:00+08:00")
        self.assertEqual(broadcast.build(self.data)["added"], 0)
        info = self.s.state()["broadcast"]
        self.assertEqual((info["articles"], info["pages"], info["first"], info["latest"]), (4,2,DAY,DAY))
        result = reading.browse(self.data, broadcast.KEY, DAY)
        self.assertEqual(result["coverage"], "checked")
        self.assertEqual([x["style"] for x in result["rows"]], ["单篇","合辑","分条","分条"])
        self.assertEqual(result["rows"][0]["title"], TITLE)
        self.assertEqual(reading.browse(self.data, broadcast.KEY, DAY, "合同")["total"], 1)
        self.assertNotIn("content", str(result))
        item = result["rows"][0]["id"]
        record = reading.detail(self.data, broadcast.KEY, item)
        self.assertTrue(record["cleaned_only"])
        self.assertEqual(record["published"], DAY)
        self.assertEqual(record["known_at"], WHEN)
        self.assertIn("贷款合同", record["content"])
        for phrase in ("央视网消息", "责任编辑", "<p>", "快讯"):
            self.assertNotIn(phrase, record["content"])
        for key in (corpus.BROADCAST, broadcast.KEY):
            with self.assertRaises(ValueError):
                reading.detail(self.data, key, item, original=True)
        with self.assertRaises(ValueError):
            reading.browse(self.data, corpus.BROADCAST, DAY)
        self.http.assert_not_called()

    def test_off_keeps_local_analysis_but_never_dates_a_story_at_midnight(self):
        save(self.data)
        broadcast.build(self.data)
        self.assertNotIn(broadcast.CHANNEL, refresh.due(self.s.store, [], core.dt(WHEN), True))
        report = self.s.build(WHEN, False)
        e, = [e for e in report["events"] if e.get("broadcast")]
        self.assertEqual(e["title"], TITLE)
        self.assertNotIn("央视网消息", e["quote"])
        self.assertNotIn("责任编辑", e["quote"])
        self.assertFalse(e.get("released_at"))
        self.assertEqual(e["phase"], "已播出")
        self.assertEqual(feed.source_type(e)[1], 13)
        self.assertFalse(governance.is_excluded(e))
        self.assertFalse(e["market_responses"])
        earlier = self.s.build((core.dt(WHEN)-corpus.SECOND).isoformat(), False)
        self.assertFalse(any(x.get("broadcast") for x in earlier["events"]))
        period, _ = briefing.build(self.s.store, report, "day", DAY)
        selected, = [r for r in period["rows"] if r.get("source")==broadcast.KEY]
        self.assertEqual((selected["published"],selected["article"]), (DAY,e["broadcast"]))
        self.assertFalse(selected["excerpt"])
        self.assertNotIn("快讯", str(period["rows"]))
        fact = investment_evidence.event_material(e, {"id":""})
        self.assertIsNone(fact["published"])
        self.assertEqual(fact["broadcast_day"],DAY)
        self.assertNotIn(e["quote"], json.dumps(fact, ensure_ascii=False))
        self.http.assert_not_called()

    def test_empty_dates_and_provisional_editions_are_distinct(self):
        save(self.data, complete=False)
        save(self.data,"20261220",[])
        broadcast.build(self.data)
        self.assertEqual(broadcast.browse(self.data,DAY)["coverage"], "partial")
        empty = broadcast.browse(self.data,"2026-12-20")
        self.assertEqual((empty["coverage"],empty["total"],empty["empty"]["following"]),("checked",0,DAY))
        self.assertEqual(broadcast.browse(self.data,"2026-12-19")["coverage"], "unseen")
        save(self.data)
        broadcast.build(self.data)
        self.assertEqual(broadcast.browse(self.data,DAY)["coverage"], "checked")
        for key in ("", "../isolated", "0"*40):
            with self.assertRaises(ValueError):
                broadcast.detail(self.data,key)

    def test_empty_tonight_keeps_yesterday_visible(self):
        calls=[]
        def collect(key, a, b, *args, **kwargs):
            day=a.strftime("%Y%m%d")
            calls.append(day)
            return receipt(day, SAMPLE if day==DAY_KEY else [])
        with patch.object(corpus,"request_page",side_effect=collect), patch.object(corpus,"DISK_RESERVE",0):
            result = refresh.update_broadcast(self.data, datetime(2026,12,22,22,35),lambda:None)
        self.assertEqual(calls,["20261221","20261222"])
        self.assertEqual(result["count"],4)
        self.assertTrue(result["partial"])
        self.assertIn("当晚",result["backfill_warning"])
        self.assertEqual(broadcast.browse(self.data,DAY)["total"],4)
        self.assertEqual(broadcast.browse(self.data,"2026-12-22")["coverage"],"partial")

    def test_offline_gap_has_a_bound_and_no_forecast_fetch(self):
        calls=[]
        def collect(key, a, b, *args, **kwargs):
            day=a.strftime("%Y%m%d")
            calls.append(day)
            return receipt(day, [[day,TITLE,BODY]])
        with patch.object(corpus,"request_page",side_effect=collect), patch.object(corpus,"DISK_RESERVE",0):
            result = refresh.update_broadcast(self.data,datetime(2026,12,22,7,5),lambda:None)
        self.assertEqual(calls,["20261221","20261220","20261219"])
        self.assertEqual((result["count"], result["pending_intervals"]),(3,1))

    def test_damaged_source_is_not_published_or_sent_as_a_full_story(self):
        save(self.data)
        broadcast.build(self.data)
        item = broadcast.browse(self.data,DAY)["rows"][0]["id"]
        record = broadcast.detail(self.data,item)
        raw = corpus.raw_file(corpus.location(self.data,corpus.BROADCAST), record["digest"])
        os.chmod(raw,0o600)
        raw.write_bytes(b"damaged")
        with self.assertRaises(corpus.ArchiveError):
            broadcast.detail(self.data,item)
        report=self.s.build(WHEN,False)
        self.assertFalse(any(x.get("broadcast") for x in report["events"]))
        self.assertIn(broadcast.LABEL, report["reading"]["unavailable"])
        with patch.object(broadcast,"inventory",side_effect=sqlite3.DatabaseError("fixture")):
            self.assertIn("error",self.s.state()["broadcast"])

    def test_bad_receipt_never_enters_the_index(self):
        save(self.data,items=[["20261220",TITLE,BODY]])
        with self.assertRaises(corpus.ArchiveError):
            broadcast.build(self.data)
        self.assertEqual(broadcast.inventory(self.data)["articles"],0)
