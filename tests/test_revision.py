import copy
import tempfile
import unittest
from macro import core
from macro.service import Service
from macro.sample import PROFILE, SEED


class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.s = Service(self.tmp.name)
        self.report = self.s.store.report()

    def test_simplified_new_asset_gets_mapping(self):
        p = {**copy.deepcopy(PROFILE), "simplified": True}
        p["assets"] = [
            {"id": "601398.SH", "name": "工商银行", "market": "A", "weight": None}
        ]
        saved = self.s.save_profile(p)
        asset = saved["assets"][0]
        self.assertEqual(asset["currency"], "CNY")
        self.assertEqual(asset["issuer"], "601398.SH")
        self.assertTrue(asset["factors"])
        self.assertFalse(asset["confirmed"])
        self.assertTrue(core.relevance(SEED[0], [asset])[1])

    def test_edit_ticker_does_not_inherit_prior_identity(self):
        p = copy.deepcopy(PROFILE)
        a = p["assets"][0]
        a.update(id="ORCL", market="US", name="Oracle")
        p["simplified"] = True
        saved = self.s.save_profile(p)["assets"][0]
        self.assertEqual(saved["issuer"], "ORCL")
        self.assertEqual(saved["currency"], "USD")
        self.assertIn("美元利率", saved["factors"])
        self.assertNotEqual(saved["issuer"], "cmb")

    def test_known_cross_listings_keep_same_issuer(self):
        p = copy.deepcopy(PROFILE)
        p["simplified"] = True
        saved = self.s.save_profile(p)
        assets = {a["id"]: a for a in saved["assets"]}
        self.assertEqual(assets["BABA"]["issuer"], assets["09988.HK"]["issuer"])
        self.assertEqual(
            self.s.store.report(self.report["id"])["profile"], self.report["profile"]
        )

    def test_settings_persist_and_reject_invalid_values(self):
        self.s.save_settings({"calendar_view": "month", "glossary": False})
        self.assertEqual(
            Service(self.tmp.name).state()["settings"],
            {"calendar_view": "month", "glossary": False, "llm_provider": "deepseek"},
        )
        for settings in [
            {"calendar_view": "year", "glossary": True},
            {"calendar_view": "week", "glossary": "false"},
            {"calendar_view": "day", "glossary": True, "timezone": "UTC"},
        ]:
            with self.assertRaises(ValueError):
                self.s.save_settings(settings)

    def test_calendar_spans_and_future_known_exclusion(self):
        rows = self.s.calendar(self.report["id"], "2026-09-01", "2026-09-30")["events"]
        meeting = next(e for e in rows if e["id"] == SEED[0]["id"])
        self.assertEqual(meeting["calendar_start"], "2026-09-15")
        self.assertEqual(meeting["calendar_date"], "2026-09-16")
        future = {
            **copy.deepcopy(SEED[0]),
            "id": "future",
            "known_at": "2026-09-10T00:00:00+08:00",
        }
        self.s.store.upsert_events([core.sanitize_event(future)])
        self.assertNotIn(
            "future",
            [
                e["id"]
                for e in self.s.calendar(self.report["id"], "2026-09-01", "2026-09-30")[
                    "events"
                ]
            ],
        )

    def test_calendar_converts_us_timestamp_to_beijing_next_day(self):
        event = {
            **copy.deepcopy(SEED[0]),
            "id": "us-midnight",
            "scheduled_at": "2026-09-16T14:00:00-04:00",
            "precision": "minute",
        }
        self.s.store.upsert_events([core.sanitize_event(event)])
        rows = self.s.calendar(self.report["id"], "2026-09-17", "2026-09-17")["events"]
        self.assertEqual(
            next(e for e in rows if e["id"] == "us-midnight")["calendar_date"],
            "2026-09-17",
        )
        self.assertNotIn(
            "us-midnight",
            [
                e["id"]
                for e in self.s.calendar(self.report["id"], "2026-09-16", "2026-09-16")[
                    "events"
                ]
            ],
        )

    def test_calendar_includes_outside_week_without_llm_or_new_report(self):
        event = {
            **copy.deepcopy(SEED[0]),
            "id": "october",
            "date": "2026-10-20",
            "start_date": "2026-10-19",
        }
        self.s.store.upsert_events([core.sanitize_event(event)])
        rows = self.s.calendar(self.report["id"], "2026-10-01", "2026-10-31")["events"]
        self.assertEqual(rows[0]["id"], "october")
        self.assertEqual(rows[0]["analysis"]["paths"], [])
        self.assertEqual(len(self.s.store.reports()), 1)

    def test_calendar_bounds_ignore_view_window_and_unavailable_news(self):
        base = self.s.calendar(self.report["id"], "2026-09-01", "2026-09-30")["bounds"]
        for id, kind, known, day in [
            ("earliest", "schedule", "2026-09-01T00:00:00+08:00", "2020-01-02"),
            ("latest", "schedule", "2026-09-01T00:00:00+08:00", "2027-02-03"),
            ("future-known", "schedule", "2099-01-01T00:00:00+08:00", "2099-01-02"),
            ("raw-news", "news", "2026-09-01T00:00:00+08:00", "2000-01-01"),
        ]:
            e = {**copy.deepcopy(SEED[0]), "id": id, "kind": kind,
                 "known_at": known, "date": day, "start_date": day}
            e.pop("scheduled_at", None)
            e.pop("released_at", None)
            self.s.store.upsert_events([core.sanitize_event(e)])
        result = self.s.calendar(self.report["id"], "2030-01-01", "2030-01-01")
        self.assertEqual(result["events"], [])
        self.assertEqual(result["bounds"], {"first": "2020-01-02", "last": "2027-02-03"})
        self.assertNotEqual(base, result["bounds"])

    def test_calendar_bounds_empty_when_no_available_events(self):
        from unittest.mock import patch
        with patch.object(self.s.store, "events", return_value={}):
            data = self.s.calendar(self.report["id"], "2026-09-01", "2026-09-30")
        self.assertEqual(data["bounds"], {"first": None, "last": None})
        self.assertEqual(data["events"], [])

    def test_calendar_rejects_invalid_or_unbounded_ranges(self):
        for start, end in [
            ("2026-09-30", "2026-09-01"),
            ("2026-01-01", "2026-12-31"),
            ("bad", "2026-09-01"),
        ]:
            with self.assertRaises(ValueError):
                self.s.calendar(self.report["id"], start, end)

    def test_calendar_conflict_does_not_emit_direction(self):
        base = {
            **copy.deepcopy(SEED[1]),
            "id": "conflict-calendar",
            "scheduled_at": "2026-09-08T10:00:00+08:00",
            "date": "2026-09-08",
            "actual": 1,
            "unit": "%",
            "reference": "2026-08",
            "basis": "YoY",
            "released_at": "2026-09-08T10:00:00+08:00",
        }
        other = {
            **base,
            "actual": 2,
            "source_url": "https://example.com/revised",
            "known_at": "2026-09-09T12:00:30+08:00",
        }
        self.s.store.upsert_events(
            [core.sanitize_event(base), core.sanitize_event(other)]
        )
        e = next(
            e
            for e in self.s.calendar(self.report["id"], "2026-09-01", "2026-09-30")[
                "events"
            ]
            if e["id"] == base["id"]
        )
        self.assertEqual(e["phase"], "来源冲突")
        self.assertEqual(e["analysis"]["paths"], [])

    def test_raw_news_not_promoted_to_calendar(self):
        event = {**copy.deepcopy(SEED[0]), "id": "raw-news", "kind": "news"}
        self.s.store.upsert_events([core.sanitize_event(event)])
        rows = self.s.calendar(self.report["id"], "2026-09-01", "2026-09-30")["events"]
        self.assertNotIn("raw-news", [e["id"] for e in rows])
