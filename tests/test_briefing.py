"""The period reader shares the real API, with synthetic evidence and a mocked model."""
import json
import os
from pathlib import Path
import tempfile
from datetime import date
import unittest
from unittest.mock import patch

from macro import briefing, core, demo, investment, llm, portfolio
from macro.service import Service
if __package__:
    from .test_investment import ANSWER, CUTOFF, add_articles, fixture, sample_response
else:
    from test_investment import ANSWER, CUTOFF, add_articles, fixture, sample_response


def news(key, title, day="09", **kwargs):
    stamp = f"2026-09-{day}T08:00:00+08:00"
    row = dict(id=key, title=title, date=stamp[:10], quote="公开快照中的信息。", released_at=stamp,
               known_at=stamp, source_url="https://example.org/item", source_name="资料发布方",
               kind="policy", country="US", factors=["美元利率"])
    return core.sanitize_event(dict(row, **kwargs))


def pair():
    return [news("first", "美联储公布利率决议", "01"), news("second", "美国就业数据发布")]


class PeriodTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.service = fixture(self.root)
        self.store = self.service.store
        self.desk = self.service.investment
        self.query = dict(report_id=self.store.report()["id"], period="month", anchor="2026-09-01")
        answer = dict(ANSWER, impact="月度组合里，特斯拉的融资成本需要再查。", evidence=["E","L1","L2"])
        for p in (patch.dict(os.environ, {"MACROLICHI_OFFLINE_DEMO": "0"}),
                  patch.object(llm, "secret", return_value="test-double"),
                  patch.object(llm, "request", return_value=sample_response(answer))):
            self.mock = p.start()
            self.addCleanup(p.stop)

    def request(self, **kwargs):
        c = self.desk.period_context(self.query)
        return dict({**self.query, "event_id":c["brief"]["event_id"], "style":c["styles"][0]["id"],
                     "provider":c["provider"], "asset_id":"", "web":False}, **kwargs)

    def test_dates_leap_year_timezone_cutoff_and_strata(self):
        now = core.dt(CUTOFF)
        self.assertEqual(briefing.bounds("day","",now), (date(2026,9,9),)*2)
        self.assertEqual(briefing.bounds("month","2024-02-29",now), (date(2024,2,1), date(2024,2,29)))
        self.assertEqual(briefing.bounds("year","2026-01-01",now), (date(2026,1,1), date(2026,9,9)))
        for period, anchor in [("week",""), ("month","2026-02-29"), ("day","2026-09-10"),
                               ("year","2005-01-01"), ("month","20260110"), ("day", None), ([], "")]:
            with self.assertRaises(ValueError):
                briefing.bounds(period, anchor, now)
        windows = list(briefing.slices(*briefing.bounds("year","",now), "year"))
        self.assertEqual(len(windows), 9)
        strata = list(briefing._strata(windows,"year",now))
        self.assertEqual(strata[-1][1], "2026-09-09 12:01:01")
        self.assertTrue(all(a[1] == b[0] for a,b in zip(strata,strata[1:])))
        self.assertEqual(sum(i[2] for i in strata),9*48)

    def test_demo_no_key_network_or_real_profile_and_adr_uses_two_markets(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(llm, "secret", side_effect=AssertionError):
            demo.prepare(tmp)
            svc = Service(tmp)
            r = svc.store.report()
            for period in ("day", "month", "year"):
                c = svc.investment.period_context(dict(report_id=r["id"],period=period))
                data = c["brief"]
                self.assertTrue(c["preview"] and data["ready"])
                self.assertFalse(c["configured"])
                self.assertLessEqual(len(data["rows"]), briefing.MAX_ITEMS[period])
                if period == "day":
                    self.assertGreaterEqual(sum(bool(r.get("layout")) for r in data["rows"]), 2)
                    self.assertNotIn("layout",json.dumps(briefing.materials(data)))
                if period != "day":
                    self.assertEqual(sum("change" in p for p in data["prices"]), 4)
                    self.assertTrue(any(p["links"] for p in data["prices"]))
                with self.assertRaises(ValueError):
                    svc.investment.generate(dict(report_id=r["id"],period=period,style=c["styles"][0]["id"],
                                                 asset_id="",provider="offline",event_id=data["event_id"]))
            r["profile"] = portfolio.effective(dict(portfolio.baseline(),selection_mode="custom",selected_ids=["BABA"]))
            _, route = briefing.build(svc.store, r, "year", preview=True)
            self.assertEqual(route["market"],"both")
            self.assertEqual(len(route["styles"]),6)
            ordinary, _ = briefing.build(svc.store, r, "month")
            self.assertEqual(ordinary["prices"][0]["days"], 0)
        self.mock.assert_not_called()

    def test_only_published_confirmed_eligible_and_within_knowledge_cutoff(self):
        self.store.upsert_events(pair() + [
            news("late","美联储更晚消息",known_at="2026-09-09T12:10:00+08:00"),
            news("pending","美联储待发布",released_at=None), news("conflict","合并冲突",status="conflict"),
            news("import","手工导入的私密文本",imported=True), news("fake","合成样例",example=True),
            news("copy","美国就业数据发布"), news("cctv","新闻联播文字稿",source_name="新闻联播")])
        info = self.desk.period_context(self.query)["brief"]
        self.assertEqual({e["title"] for e in info["rows"]}, {x["title"] for x in pair()})
        self.assertEqual(info["stats"]["slots"],2)
        self.mock.assert_not_called()

    def test_day_independent_of_watchlist_corpus_boundary_and_isolation(self):
        data = self.root / "data"
        add_articles(data, [["2026-09-09 04:15:05","美联储发布货币政策报告","不可外发的正文",None],
                            ["2026-09-09 05:05:05","美联储发布货币政策报告","转载正文",None],
                            ["2026-09-09 11:25:00","美国就业数据公布","正文二",None],
                            ["2026-09-09 12:45:00","美国房价数据公布","超出上限",None],
                            ["2026-09-09 09:30:00","美股某公司宣布大幅减持","个股",None]])
        add_articles(data, [["2026-09-09 08:12:00","美联储利率决定","迟到",None]],
                     "2026-09-10T01:00:00+00:00")
        add_articles(data,[["20260909","美联储就通胀表态","隔离"]],key="cctv_news")
        self.query.update(period="day",anchor="2026-09-09")
        info = self.desk.period_context(self.query)["brief"]
        self.assertEqual(info["stats"]["channels"],1)
        self.assertTrue(info["ready"])
        self.assertEqual(len(info["rows"]),2)
        self.assertFalse(info["prices"])
        material = json.dumps(briefing.materials(info),ensure_ascii=False)
        for part in ("正文", "隔离", "迟到", "特斯拉","苹果","watchlist","减持","房价","tushare","https:"):
            self.assertNotIn(part,material)
        self.mock.assert_not_called()

    def test_coverage_guard_empty_one_item_one_segment_and_forged_requests(self):
        for row in (None, pair()[1], news("unemployment","美国非农就业报告")):
            if row:
                self.store.upsert_events([row])
            self.desk.briefs.clear()
            self.assertFalse(self.desk.period_context(self.query)["brief"]["ready"])
            with self.assertRaises(ValueError):
                self.desk.generate(self.request())
        self.store.upsert_events([pair()[0]])
        self.desk.briefs.clear()
        for kwargs in (dict(web=True),dict(asset_id="TSLA"),dict(style="li"),
                       dict(provider="deepseek"),dict(event_id="old"),dict(anchor="2026-08-01"),dict(day="")):
            with self.assertRaises(ValueError):
                self.desk.generate(self.request(**kwargs))
        self.mock.assert_not_called()

    def test_prices_need_comparable_series_and_observation_dates(self):
        def price(day, value, **kw):
            stamp = "2026-09-0%dT08:00:00+08:00"%day
            return core.validate_price(dict(dict(date=stamp[:10],currency="USD",close=value,
                close_at=stamp,available_at=stamp,source_name="交易所",adjustment="adjusted",
                source_url="https://example.org/tape",asset_id="TSLA"),**kw))
        self.store.save_prices([price(1,100),price(2,101),price(3,126,currency="HKD"),
            price(4,102,available_at="2026-09-11T08:00:00+08:00"),price(5,103,example=True)])
        def read():
            return next(p for p in briefing.build(self.store,self.store.report(),"month")[0]["prices"]
                        if p["id"] == "TSLA")
        self.assertEqual(read()["change"],"+1.00%")
        self.assertEqual(read()["last"],"2026-09-02")
        for override in (dict(adjustment="raw"),dict(corporate_action=True),dict(source_name="另一来源"),
                         dict(source_url="https://example.org/new")):
            self.store.save_prices([price(6,104,**override)])
            self.assertNotIn("change",read())

    def test_model_receives_public_links_not_private_fields_cache_review_and_revisions(self):
        self.store.upsert_events(pair())
        query = self.request()
        item = self.desk.generate(query)
        self.assertTrue(item["period"])
        self.assertFalse(item["cached"])
        sent = self.mock.call_args.args[1]
        self.assertNotIn("tools", sent)
        raw = json.dumps(sent["input"],ensure_ascii=False)
        for field in ("私密备注","32.17","8123456","实际持有","holding","weight","position","exposure_basis",
                      "properties","https://example","TSLA","AAPL"):
            self.assertNotIn(field,raw)
        self.assertIn("特斯拉",raw)
        self.assertIn("connections",raw)
        self.assertTrue(self.desk.generate(query)["cached"])
        saved = self.desk.save(dict(ticket=item["ticket"]))
        self.assertEqual(saved["period"]["start"],"2026-09-01")
        self.assertTrue(self.desk.generate(query)["saved"])
        self.assertEqual(self.desk.reviews()["items"][0]["ticket"],item["ticket"])
        self.mock.assert_called_once()
        self.store.save_report(dict(self.store.report(),id="next"))
        with self.assertRaises(investment.ReportChanged):
            self.desk.generate(query)
        self.mock.assert_called_once()

    def test_expired_material_and_changed_profile_do_not_spend(self):
        self.store.upsert_events(pair())
        q = self.request()
        self.store.upsert_events([news("extra","美联储利率另有更新")])
        key = next(iter(self.desk.briefs))
        self.desk.briefs[key] = (0, *self.desk.briefs[key][1:])
        with patch("macro.investment.time.monotonic",return_value=10000):
            with self.assertRaises(ValueError):
                self.desk.generate(q)
        self.service.save_profile(portfolio.baseline())
        with self.assertRaises(investment.ReportChanged):
            self.desk.generate(q)
        self.mock.assert_not_called()

    def test_same_segment_or_too_few_or_fake_sources_rejected(self):
        self.store.upsert_events(pair()+[news("other","美国经济数据公布")])
        q = self.request()
        info = self.desk.period_context(self.query)["brief"]
        same = [r["id"] for r in info["rows"] if r["published"].startswith("2026-09-09")]
        self.assertEqual(len(same),2)
        for refs in (["E"],["E","L1","L1"],["E","L1","L40"],["E"]+same):
            self.mock.return_value = sample_response(dict(ANSWER,evidence=refs,impact="月度组合里的需求可能分化。"))
            with self.assertRaisesRegex(ValueError,"校验"):
                self.desk.generate(q)
