"""Research audience, scope, display order and outbound material boundaries."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from macro import core, demo, housing, investment_evidence as evidence
from macro import investment_model as model, investor_selection as routing, portfolio
from macro.service import Service


def selection(*tickers):
    return portfolio.effective(dict(portfolio.baseline(), selection_mode="custom", selected_ids=list(tickers)))


class Routing(unittest.TestCase):
    def test_six_distinct_per_topic_and_market(self):
        for name, (_, domestic, overseas) in routing.ORDERS.items():
            for market, order in [("A", domestic), ("US", overseas)]:
                self.assertEqual(set(order.split()), {k for k, v in model.SKILLS.items() if v["market"] == market}, name)
                self.assertEqual(len(order.split()), 6)

    def test_publisher_beats_unrelated_holdings_and_provider_default(self):
        for title, market, first in [
            ("央行公开市场操作", "CN", "li"), ("人行隔夜逆回购", "CN", "li"),
            ("美联储议息会议", "US", "dalio"), ("美国非农就业", "US", "dalio"),
            ("日本央行调整政策利率", "US", "dalio"), ("中美国债利差", "both", "qiu"),
            ("美元兑人民币汇率变化", "both", "li"), ("美债收益率上行", "US", "marks"),
            ("中国国债发行", "CN", "qiu"), ("A股成交额创年内新高", "CN", "feng"),
            ("纳斯达克收盘大跌", "US", "livermore"), ("恒生指数盘后反弹", "both", "feng"),
            ("特斯拉宣布扩建工厂", "US", "lynch"), ("国家统计局发布房价数据", "CN", "li"),
            ("未署名的市场消息", "both", "duan")]:
            event = dict(id="e", country="CN", title=title, corpus={"key": "news-sina"})
            for profile in (selection("TSLA"), selection("600036.SH"), selection("BABA","300750.SZ")):
                route = routing.select(profile, event)
                self.assertEqual((route["market"], route["styles"][0]), (market, first), title)
        e = dict(id="pboc-omo-test", title="央行公开市场操作", source_name="中国人民银行",
                 country="US", factors=["中国利率"], matches=[])
        report = dict(profile=selection("TSLA"))
        self.assertEqual(routing.select(report["profile"], e)["market"], "CN")
        self.assertIn("到期量", evidence.targets(report, e)[0]["note"])
        for mode in ("cash", "general"):
            p = dict(report["profile"], selection_mode=mode)
            self.assertEqual(routing.select(p, dict(e, matches=[dict(id="TSLA")]))["market"], "CN")

    def test_adr_business_and_override_are_independent_of_listing(self):
        profile = selection("BABA", "PDD", "TSLA")
        for title, lead in [("阿里巴巴国内业务订单", "A"), ("美联储利率决议", "US"),
                            ("境内平台监管", "A"), ("美股盘后大跌", "US")]:
            event = dict(title=title, country="US", matches=[dict(id=t, basis="企业点名") for t in ("BABA","TSLA","PDD")])
            route = routing.select(profile, event)
            for order in route["orders"]:
                markets = [model.SKILLS[k]["market"] for k in order["styles"]]
                if order["id"] == "TSLA":
                    self.assertEqual(markets, ["US"]*6)
                else:
                    self.assertEqual(markets.count("A"), 3)
                    self.assertEqual(markets[0], lead)
                self.assertEqual(list(model.visible_styles(profile, event, order)), order["styles"])
        a = selection("BABA")["assets"][0]
        self.assertTrue(portfolio.china_listing(a))
        self.assertFalse(portfolio.china_listing(dict(a, business_market="other")))
        self.assertFalse(portfolio.china_listing(dict(a, id="NEW", name="某外国企业 ADR")))
        self.assertTrue(portfolio.china_listing(dict(a, id="NEW", business_market="CN")))
        p = selection("600036.SH")
        p["assets"][0]["business_market"] = "CN"
        with self.assertRaisesRegex(ValueError, "主要经营市场"):
            core.validate_assets(p)

    def test_industry_adapts_to_the_chosen_security(self):
        p = selection("600519.SH", "600036.SH", "TSLA")
        event = dict(title="业务进展", country="CN",
                     matches=[dict(id=code, basis="企业点名") for code in ("600519.SH", "600036.SH", "TSLA")])
        route = routing.select(p, event)
        self.assertEqual([o["styles"][0] for o in route["orders"]], ["duan","qiu","lynch"])
        self.assertTrue(all(o["market"] == "both" for o in route["orders"]))

    def test_policy_subject_and_matching_securities_keep_separate_rosters(self):
        profile = selection("600036.SH", "TSLA", "00700.HK", "BABA")
        event = dict(id="pboc-omo-current", title="央行开展逆回购", kind="policy", country="CN",
                     factors=["中国利率"], matches=[dict(id=a["id"], factors=["中国利率"])
                                                     for a in profile["assets"]])
        targets = evidence.targets(dict(profile=profile), event)
        self.assertEqual(targets[0]["name"], "事件本身")
        self.assertEqual(targets[0]["id"], "")
        self.assertIn("到期量", targets[0]["note"])
        route = routing.select(profile, event, targets)
        for target, order in zip(targets, route["orders"]):
            self.assertEqual(order["market"], "both" if target["id"] else "CN")
            self.assertEqual(list(model.visible_styles(profile, event, target)), order["styles"])
        direct = dict(event, matches=[dict(id="600036.SH", basis="企业点名")])
        self.assertEqual(evidence.targets(dict(profile=profile), direct)[0]["id"], "600036.SH")
        hk = selection("00700.HK")
        self.assertEqual(routing.select(hk, event)["market"], "both")

    def test_preview_is_interactive_without_secrets_network_or_spend(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"MACROLICHI_OFFLINE_DEMO": "1"}):
            demo.prepare(d)
            svc = Service(d)
            r = svc.store.report()
            query = dict(report_id=r["id"], event_id="synthetic-repo")
            with patch("macro.llm.secret", side_effect=AssertionError("accessed key")), patch("macro.llm.request") as http:
                context = svc.investment.context(query)
                self.assertFalse(context["configured"])
                self.assertIn("中标", context["preview"]["check"])
                self.assertEqual(context["route"]["market"], "CN")
                self.assertEqual(context["targets"][0]["name"], "事件本身")
                self.assertEqual(context["route"]["orders"][1]["market"], "both")
                self.assertTrue(context["route"]["alternates"])
                self.assertEqual(len(context["styles"]), 6)
                with self.assertRaises(ValueError):
                    svc.investment.generate(dict(query, style="li", provider="offline", asset_id=""))
                http.assert_not_called()

    def test_housing_only_aggregate_is_sent_and_unverified_releases_cannot_generate(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"MACROLICHI_OFFLINE_DEMO": "0"}):
            demo.prepare(d)
            svc = Service(d)
            svc.store.put("demo_mode", None)
            r = dict(svc.store.report(), id="current", mode="观察框架")
            svc.store.save_report(r)
            query = dict(report_id="current", event_id="housing-2026-08", day="2026-09-09")
            with self.assertRaises(ValueError):
                svc.investment.context(query)
            with svc.store.connect() as c:
                c.execute("UPDATE housing_releases SET body=json_remove(body,'$.synthetic','$.source_name'),"
                          "source_url='https://www.stats.gov.cn/test/' WHERE month='2026-08'")
            with patch("macro.llm.secret", return_value="synthetic"):
                ctx = svc.investment.context(query)
                self.assertEqual(ctx["route"]["market"], "CN")
                self.assertEqual(ctx["targets"][0]["name"], "住宅市场")
                self.assertFalse(ctx["topic"])
                with self.assertRaises(ValueError):
                    svc.investment.generate(dict(query, style="li", provider="openai", web=True, asset_id=""))
                with patch("macro.llm.complete", side_effect=ValueError("stop")) as call:
                    with self.assertRaisesRegex(ValueError, "stop"):
                        svc.investment.generate(dict(query, style="li", provider="openai", asset_id=""))
                    payload = call.call_args.args[2][1]["content"]
                    self.assertIn("上涨", payload)
                    self.assertNotIn("深圳", payload)
                    self.assertNotIn("housing_rows", payload)
                    self.assertNotIn("properties", payload)
            event = svc.read_event(r, query["event_id"], query["day"])
            self.assertTrue(event["housing_official"])
            self.assertEqual(len(event["housing_rows"]), 2)
            self.assertEqual(len(event["housing_counts"]), len(housing.TYPES))
            for dist in event["housing_counts"]:
                self.assertEqual(sum(v for k,v in dist.items() if k != "name"), 70)
            self.assertNotIn("深圳", json.dumps(evidence.event_material(event, {}), ensure_ascii=False))

    def test_hidden_securities_do_not_vote_in_event_or_period_research(self):
        from macro import briefing
        raw = dict(portfolio.baseline(), selection_mode="custom", selected_ids=["TSLA"])
        event = dict(id="mixed", country="US", title="业绩披露", kind="news",
                     matches=[dict(id=t, basis="企业点名") for t in ("600036.SH", "TSLA")])
        with self.subTest(scope="event"):
            self.assertEqual([x["id"] for x in evidence.targets(dict(profile=raw), event)], ["TSLA"])
            self.assertEqual(routing.select(raw, event), routing.select(portfolio.effective(raw), event))
            self.assertEqual(routing.select(raw, event)["market"], "US")
        with tempfile.TemporaryDirectory() as d:
            demo.prepare(d)
            svc = Service(d)
            report = dict(svc.store.report(), profile=raw)
            for period in ("month", "year"):
                with self.subTest(scope=period):
                    brief, route = briefing.build(svc.store, report, period, preview=True)
                    self.assertEqual(route["market"], "US")
                    self.assertEqual(route, briefing.build(svc.store, dict(report, profile=portfolio.effective(raw)),
                                                           period, preview=True)[1])
                    self.assertEqual([item["id"] for item in brief["prices"]], ["TSLA"])

    def test_one_company_mention_does_not_change_a_different_targets_market(self):
        p = selection("TSLA", "AAPL")
        weak = dict(id="AAPL", basis="主题匹配")
        strong = dict(id="TSLA", basis="企业点名")
        event = dict(id="policy", title="中国央行调整利率", country="CN", kind="policy", matches=[weak])
        baseline = routing.select(p, event)["styles"]
        for matches in ([weak, strong], [strong, weak]):
            mixed = dict(event, matches=matches)
            route = routing.select(p, mixed)
            orders = {r["id"]:r for r in route["orders"]}
            self.assertEqual(orders["AAPL"]["styles"], baseline)
            self.assertEqual(orders["AAPL"]["market"], "CN")
            self.assertEqual(orders["TSLA"]["market"], "US")
            self.assertEqual(list(model.visible_styles(p, mixed, weak)), baseline)
