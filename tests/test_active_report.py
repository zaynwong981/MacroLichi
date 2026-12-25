"""Exercise the same save/reopen path as an existing client without refresh flags."""
import json
import tempfile
import unittest
from unittest.mock import patch

from macro import portfolio
from macro.service import Service


class ActiveReport(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = work.name
        self.service = Service(self.root)
        self.store = self.service.store

    def test_save_always_selects_the_matching_report(self):
        before = self.store.report()
        profile = dict(self.store.get("profile"), selection_mode="custom", selected_ids=["AAPL"])
        with patch("macro.llm.generate", side_effect=AssertionError("local save only")):
            saved = self.service.save_profile(profile)
            self.assertEqual(self.store.report()["profile"], portfolio.effective(saved))
            saved = self.service.save_profile(dict(profile, selected_ids=["BABA"], refresh_report=False))
        self.assertEqual(Service(self.root).store.report()["profile"], portfolio.effective(saved))
        self.assertEqual(self.store.report(before["id"]), before)

    def test_reactivating_old_report_cannot_revert_new_selection(self):
        old = self.store.report()
        p = dict(self.store.get("profile"), selection_mode="custom", selected_ids=["AAPL"])
        saved = self.service.save_profile(dict(p, refresh_report=True))
        current = self.store.report()
        with self.assertRaisesRegex(ValueError, "组合"):
            self.store.save_report(old)
        self.assertEqual(self.store.report(), current)
        self.assertEqual(self.store.get("profile"), saved)
        self.store.save_report(old, activate=False)
        self.assertEqual(self.store.report(old["id"]), old)
        self.assertEqual(self.store.report(), current)

    def test_a_profile_cannot_be_changed_by_an_unpaired_key_write(self):
        before = self.store.get("profile")
        with self.assertRaisesRegex(ValueError, "save_profile"):
            self.store.put("profile", dict(before, selection_mode="US"))
        self.assertEqual(self.store.get("profile"), before)

    def test_portfolio_save_retains_the_selected_city_in_a_fixed_demo(self):
        from macro import demo
        with tempfile.TemporaryDirectory() as root:
            demo.prepare(root)
            s = Service(root)
            s.save_housing({"cities": ["广州"], "properties": []})
            p = dict(s.store.get("profile"), selection_mode="custom", selected_ids=["BABA"])
            s.save_profile(dict(p, refresh_report=True))
            active = Service(root).store.report()
            self.assertEqual(active["housing"]["profile"]["cities"], ["广州"])
            self.assertEqual(active["cutoff"], demo.CUTOFF)
            self.assertEqual([a["id"] for a in active["profile"]["assets"]], ["BABA"])

    def test_opening_an_old_split_save_restores_the_pair_without_rewriting_history(self):
        previous = self.store.report()
        profile = dict(self.store.get("profile"), selection_mode="custom", selected_ids=["AAPL"])
        with self.store.connect() as db:
            db.execute("UPDATE kv SET value=? WHERE key='profile'", (json.dumps(profile),))
        with patch("macro.llm.generate", side_effect=AssertionError("must stay local")), \
                patch("macro.sources.request", side_effect=AssertionError("no refresh")):
            recovered = Service(self.root).store.report()
        self.assertEqual(recovered["profile"], portfolio.effective(profile))
        self.assertEqual(recovered["cutoff"], previous["cutoff"])
        self.assertEqual(self.store.report(previous["id"]), previous)
        self.assertEqual(Service(self.root).store.report(), recovered)

    def test_what_if_reports_cannot_replace_the_live_portfolio(self):
        old = self.store.report()
        alternative = dict(self.store.get("profile"), selection_mode="US")
        scenario = self.service.build(old["cutoff"], False, profile=alternative)
        self.assertEqual(self.store.report(scenario["id"]), scenario)
        self.assertEqual(self.store.report(), old)
