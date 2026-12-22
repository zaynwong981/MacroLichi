"""The manual must use the deployed scoring functions, not a second approximation."""
from copy import deepcopy
from pathlib import Path
import unittest

from bs4 import BeautifulSoup
from macro import core, feed
from macro.service import Service
from scripts import ranking_examples as examples


class Handbook(unittest.TestCase):
    def test_shipped_cases_and_term_dictionary_match_production(self):
        self.assertEqual(examples.OUTPUT.read_text(encoding="utf-8"), examples.javascript(),
                         "Regenerate web/ranking-data.js with scripts/ranking_examples.py --write")
        self.assertEqual(examples.HANDBOOK.read_text(encoding="utf-8"), examples.handbook(),
                         "Regenerate the Markdown handbook with scripts/ranking_examples.py --write")
        data = examples.data()
        self.assertEqual(data["version"], core.RULE_VERSION)
        self.assertIn("KEY_EVENTS", data["patterns"]["feed"])
        self.assertIn("NUMBER", data["patterns"]["signals"])
        self.assertIn("LPR", data["patterns"]["release_facts"])
        self.assertIn("600036.SH", data["industries"])

    def test_examples_show_time_ties_repetition_and_conflicts(self):
        expected = {
            "watch": ("CDAB", [74.18, 74, 74, 59]),
            "held": ("DACB", [82, 82, 74.18, 67]),
            "later": ("ACBD", [74.5, 68.09, 60, 56]),
            "conflict": ("DBCA", [82, 78, 74.18, 0]),
        }
        for case in examples.data()["cases"]:
            order, final = expected.pop(case["id"])
            self.assertEqual("".join(r["id"] for r in case["rows"]), order)
            self.assertEqual([r["final"] for r in case["rows"]], final)
            for r in case["rows"]:
                self.assertEqual(r["base"], 0 if r["conflict"] else round(sum(r["parts"]), 2))
                self.assertAlmostEqual(r["base"] - r["penalty"], r["final"])
        self.assertFalse(expected)

    def test_local_guide_links_and_formula_labels(self):
        web = Path(__file__).resolve().parents[1] / "web"
        dom = BeautifulSoup((web / "guide.html").read_text(encoding="utf-8"), "html.parser")
        for node in dom.select("[src],link[href]"):
            self.assertTrue((web / (node.get("src") or node["href"])).is_file())
        pages = {n["data-guide-page"] for n in dom.select("[data-guide-page]")}
        self.assertEqual(pages, {"start", "research", "assets", "reading", "refresh", "ranking", "settings"})
        self.assertEqual(pages, {n["data-guide-panel"] for n in dom.select("[data-guide-panel]")})
        for text in ("--demo --workspace", "时段材料怎样选出", "主要经营市场", "住宅公报", "设置与数据",
                     "历史回放", "事件日历", "资料可得时间", "数据启动台"):
            self.assertIn(text, dom.text)
        self.assertFalse(dom.select('[src^="http"]'))
        self.assertNotIn("v0.9.2", dom.text)
        for button in dom.select("[data-jump]"):
            self.assertEqual(len(dom.find_all(id=button["data-jump"])), 1)
        self.assertGreaterEqual(len(dom.select("math[aria-label]")), 3)
        self.assertEqual([n.text for n in dom.select(".guide-sum b")], ["35","25","20","15","5"])
        for text in ("0.75", "0.78", "74.18", "12,000", "3,000"):
            self.assertIn(text, dom.text)

    def test_saved_order_expands_only_reproducible_charges_without_mutation(self):
        rows = []
        for i in range(5):
            title = "公司更新 Widget 业务" if i < 2 else f"公司业务进展 {i}"
            r = dict(version=core.RULE_VERSION, subject="issuer:one", category="企业", story="业务进展")
            rows.append(dict(id=str(i), title=title, score=80-i, ranking=r, kind="news",
                             source_name="模拟来源", quote=title, actual=i, fact_status="媒体报道"))
        events = feed.shortlist(rows)
        original = deepcopy(events)
        result = Service.display_report({"events":events})["events"]
        self.assertEqual(events, original)
        for event in result:
            ranking = event["ranking"]
            parts = ranking["repeat_costs"]
            self.assertEqual(ranking["total"], max(0, ranking["base_score"]-sum(parts.values())))
        self.assertTrue(any(r["ranking"]["repeat_costs"]["product"] == 16 for r in result))
        self.assertTrue(any(r["ranking"]["repeat_costs"]["title"] == 35 for r in result))
        self.assertTrue(any(r["ranking"]["repeat_costs"]["subject"] == 32 for r in result))
        self.assertTrue(any(r["ranking"]["repeat_costs"]["category"] == 14 for r in result))
        self.assertEqual(result[-1]["ranking"]["total"], 0)
        events[0]["ranking"]["diversity_penalty"] = 2
        self.assertNotIn("repeat_costs", Service.display_report({"events":events})["events"][0]["ranking"])
        events[0]["ranking"]["version"] = "older"
        self.assertFalse(any("repeat_costs" in e["ranking"]
                             for e in Service.display_report({"events":events})["events"]))
