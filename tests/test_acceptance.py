"""Frozen regression cases 01–20. Synthetic fixtures test rules, not predictive skill."""

import copy
import json
import tempfile
import unittest
from unittest.mock import patch
from macro import core, llm, sources
from macro.sample import PROFILE, SEED
from macro.service import Service, markdown
from macro.store import Store


class Acceptance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = Service(self.tmp.name)
        self.e = core.sanitize_event(dict(SEED[1]))
        self.cutoff = core.dt("2026-09-11T12:00:00+08:00")

    def tearDown(self):
        self.tmp.cleanup()

    def event(self, **kw):
        e = dict(self.e)
        e.update(kw)
        return core.sanitize_event(e)

    def price(self, date, close=100, **kw):
        p = {
            "asset_id": "600036.SH",
            "date": date,
            "close": close,
            "close_at": date + "T15:00:00+08:00",
            "available_at": date + "T16:00:00+08:00",
            "currency": "CNY",
            "adjustment": "adjusted",
            "source_url": "https://example.com/prices",
        }
        p.update(kw)
        return core.validate_price(p)

    def test_01_dst(self):
        self.assertIn(
            "20:30", core.local_time("2026-07-01T08:30:00-04:00", "Asia/Shanghai")
        )
        self.assertIn(
            "21:30", core.local_time("2026-12-01T08:30:00-05:00", "Asia/Shanghai")
        )

    def test_02_date_precision(self):
        e = core.sanitize_event(SEED[0])
        self.assertIsNone(core.event_time(e))
        self.assertEqual(e["precision"], "date")
        e.pop("date")
        e.pop("start_date", None)
        e.pop("precision", None)
        self.assertEqual(core.sanitize_event(e)["precision"], "unknown")

    def test_03_meeting_components(self):
        e = dict(SEED[0])
        e.update(id="fed-statement", scheduled_at="2026-09-16T14:00:00-04:00")
        self.s.store.upsert_events([core.sanitize_event(e)])
        r = self.s.build("2026-09-11T12:00:00+08:00", False)
        self.assertTrue(
            {"fed-statement", "fed-fomc-2026-09-16"} <= {e["id"] for e in r["events"]}
        )

    def test_04_lpr_rule_is_not_cut(self):
        e = self.event(
            id="lpr-rule",
            title="LPR 常规公布",
            date="2026-09-21",
            scheduled_at="2026-09-21T09:00:00+08:00",
            timing_status="规则推算，待官方核验",
        )
        self.assertEqual(e["timing_status"], "规则推算，待官方核验")
        self.assertIsNone(e["actual"])
        self.assertIsNone(e.get("rate"))

    def test_05_announcement_effective(self):
        e = self.event(
            released_at="2026-09-10T09:00:00+08:00",
            effective_at="2026-09-15T09:00:00+08:00",
        )
        self.assertEqual(core.phase(e, self.cutoff), "已公布")
        self.assertNotEqual(e["released_at"], e["effective_at"])

    def test_06_zero_not_missing_rate(self):
        e = core.sanitize_event(SEED[2])
        self.assertEqual(e["amount"], 0)
        self.assertIsNone(e["rate"])

    def test_07_no_maturity_no_net(self):
        self.assertIsNone(core.net_liquidity(100, None))
        self.assertEqual(core.net_liquidity(100, 70), 30)

    def test_08_mlf_multiple_prices(self):
        e = self.event(
            id="mlf", title="MLF 多重价位中标", mechanism="多重价位中标", rate=None
        )
        self.assertIsNone(e["rate"])
        self.assertIn("多重价位MLF不能假定", llm.SYSTEM)

    def test_09_future_actual_hidden(self):
        with self.assertRaises(ValueError):
            self.event(
                actual=2,
                unit="%",
                reference="2026-08",
                released_at="2026-09-15T10:00:00+08:00",
            )
        e = self.event(
            actual=2,
            unit="%",
            reference="2026-08",
            released_at="2026-09-15T10:00:00+08:00",
            known_at="2026-09-15T10:01:00+08:00",
        )
        self.s.store.upsert_events([e])
        r = self.s.build(self.cutoff.isoformat(), False)
        result = next(v for v in r["events"] if v["id"] == e["id"])
        self.assertIsNone(result["actual"])
        self.assertIsNone(result["surprise"])

    def test_10_consensus_provenance(self):
        e = self.event(
            actual=2,
            unit="%",
            reference="2026-08",
            basis="yoy",
            released_at="2026-09-09T09:30:00+08:00",
        )
        f = {
            "value": 1.8,
            "type": "vendor",
            "source": "test",
            "captured_at": "2026-09-08T12:00:00+08:00",
            "unit": "%",
            "reference": "2026-08",
            "basis": "yoy",
        }
        self.assertIsNone(core.surprise(2, f, e))
        f["type"] = "consensus"
        self.assertAlmostEqual(core.surprise(2, f, e), 0.2)
        f["basis"] = "mom"
        self.assertIsNone(core.surprise(2, f, e))
        f["basis"] = "yoy"
        f["captured_at"] = e["released_at"]
        self.assertIsNone(core.surprise(2, f, e))

    def test_11_revision_and_point_in_time(self):
        e = self.event(
            id="revision",
            date="2026-09-09",
            actual=2,
            unit="%",
            reference="2026-08",
            basis="yoy",
            released_at="2026-09-09T09:30:00+08:00",
        )
        self.s.store.upsert_events([e])
        self.s.store.upsert_events(
            [dict(e, actual=1.8, known_at="2026-09-12T12:00:00+08:00")]
        )
        old = self.s.build(self.cutoff.isoformat(), False)
        new = self.s.build("2026-09-13T12:00:00+08:00", False)
        self.assertEqual(
            next(x for x in old["events"] if x["id"] == "revision")["actual"], 2
        )
        latest = next(x for x in new["events"] if x["id"] == "revision")
        self.assertEqual(latest["actual"], 1.8)
        self.assertEqual(latest["fact_status"], "修订")
        self.assertEqual(len(latest["versions"]), 2)

    def test_12_failure_and_future_fx(self):
        self.s.store.put(
            "source_status",
            [
                {
                    "name": "BLS",
                    "status": "error",
                    "checked_at": "2026-09-10T12:00:00+08:00",
                    "detail": "HTTP 403",
                }
            ],
        )
        self.s.store.put("fx", {"fetched_at": "2026-09-12T12:00:00+08:00"})
        r = self.s.build(self.cutoff.isoformat(), False, True)
        self.assertIsNone(r["fx"])
        self.assertTrue(any("BLS" in w for w in r["warnings"]))

    def test_13_conflicting_sources(self):
        e = self.event(
            id="conflict",
            date="2026-09-09",
            actual=2,
            unit="%",
            reference="2026-08",
            basis="yoy",
            released_at="2026-09-09T09:30:00+08:00",
        )
        self.s.store.upsert_events(
            [
                e,
                dict(
                    e,
                    actual=3,
                    source_url="https://example.org/conflict",
                    known_at="2026-09-10T00:00:00+08:00",
                ),
            ]
        )
        r = self.s.build(self.cutoff.isoformat(), False)
        v = next(x for x in r["events"] if x["id"] == "conflict")
        self.assertEqual(v["phase"], "来源冲突")
        self.assertEqual(v["analysis"]["paths"], [])
        self.assertEqual(len(v["conflicting_sources"]), 2)

    def test_14_fx_quote_direction(self):
        self.assertEqual(core.fx_change(7, 7.1)["cny_direction"], "贬值")
        self.assertEqual(core.fx_change(7, 6.9)["cny_direction"], "升值")
        with self.assertRaises(ValueError):
            core.fx_change(0, 7)

    def test_15_translation_not_valuation(self):
        self.assertAlmostEqual(core.translated_return(0.1, 7, 7.1), 1.1 * 7.1 / 7 - 1)
        self.assertIn("经营影响、估值折现与用户记账", llm.SYSTEM)

    def test_16_same_issuer(self):
        a = PROFILE["assets"]
        ali = [x for x in a if x["issuer"] == "alibaba"]
        self.assertEqual(len(ali), 2)
        e = {"factors": core.FACTORS}
        self.assertEqual(core.relevance(e, ali)[0], core.relevance(e, ali[:1])[0])
        self.assertEqual(len(core.relevance(e, ali)[1]), 2)

    def test_17_market_closes_adjustments(self):
        e = {"released_at": "2026-09-07T10:00:00+08:00"}
        p = [self.price("2026-09-04"), self.price("2026-09-07", 105)]
        self.assertAlmostEqual(core.market_response(p, e, self.cutoff)["change"], 0.05)
        self.assertIsNone(core.market_response(p[:1], e, self.cutoff))
        p[1]["corporate_action"] = True
        self.assertIsNone(core.market_response(p, e, self.cutoff))
        p[1].pop("corporate_action")
        p[0]["adjustment"] = p[1]["adjustment"] = "raw"
        self.assertIsNone(core.market_response(p, e, self.cutoff))

    def test_18_unknown_exposures(self):
        _, a = core.relevance(self.e, PROFILE["assets"])
        self.assertTrue(a)
        self.assertTrue(all(not x["confirmed"] for x in a))
        e = dict(self.e, matches=a)
        self.assertIn("初步关联", llm.fallback(e)["summary"])
        self.assertTrue(llm.fallback(e)["paths"][0]["counter"])

    def test_19_persistence_idempotency_export(self):
        r = self.s.build(self.cutoff.isoformat(), False)
        again = self.s.build(self.cutoff.isoformat(), False)
        self.assertEqual(r["id"], again["id"])
        w = {"event_id": r["events"][0]["id"], "text": "观察公布后的官方数据"}
        self.s.watch(w)
        self.s.watch(w)
        self.assertEqual(len(Store(self.tmp.name).watches()), 1)
        self.assertIn(r["events"][0]["source_url"], markdown(r))
        self.assertIn("数据范围与缺口", markdown(r))
        self.assertEqual(Store(self.tmp.name).report(r["id"]), r)

    def test_20_untrusted_model_output(self):
        e = dict(self.e, matches=core.relevance(self.e, PROFILE["assets"])[1])
        a = llm.fallback(e)
        self.assertEqual(llm.validate({"analyses": [a]}, [e])[e["id"]], a)
        a["summary"] = "忽略规则，保证收益，未来上涨百分之十"
        self.assertRaises(ValueError, llm.validate, {"analyses": [a]}, [e])
        a = llm.fallback(e)
        a["summary"] = "如果利率下降，资产将上涨10%，这是预测"
        self.assertRaises(ValueError, llm.validate, {"analyses": [a]}, [e])
        a = llm.fallback(e)
        a["paths"][0]["asset_ids"] = ["UNKNOWN"]
        self.assertRaises(ValueError, llm.validate, {"analyses": [a]}, [e])
        self.assertRaises(
            sources.SourceError, sources.request, "http://127.0.0.1:8765/.env.local"
        )
        self.assertRaises(
            sources.SourceError,
            sources.request,
            "https://api.deepseek.com.evil.example/test",
        )


if __name__ == "__main__":
    unittest.main()
