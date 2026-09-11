import copy, tempfile, unittest
from macro import core, llm
from macro.sample import PROFILE, SEED
from macro.store import Store


class EdgeCases(unittest.TestCase):
    def test_exact_seven_day_window(self):
        cutoff = core.dt("2026-09-11T11:00:00+08:00")
        self.assertTrue(
            core.in_window(
                {"date": "2026-09-18", "scheduled_at": "2026-09-18T10:00:00+08:00"},
                cutoff,
            )
        )
        self.assertFalse(
            core.in_window(
                {"date": "2026-09-18", "scheduled_at": "2026-09-18T11:00:00+08:00"},
                cutoff,
            )
        )

    def test_us_date_only_midnight_boundary(self):
        self.assertEqual(
            core.phase(
                {"country": "US", "date": "2026-09-10"},
                core.dt("2026-09-11T01:00:00+08:00"),
            ),
            "待公布",
        )

    def test_old_price_version_stays_available(self):
        with tempfile.TemporaryDirectory() as root:
            s = Store(root)
            p = {
                "asset_id": "BABA",
                "date": "2026-09-09",
                "close": 100,
                "close_at": "2026-09-09T16:00:00-04:00",
                "available_at": "2026-09-10T00:00:00+00:00",
                "currency": "USD",
                "adjustment": "adjusted",
                "source_url": "https://example.com/price",
            }
            s.save_prices(
                [p, dict(p, close=101, available_at="2026-09-12T00:00:00+00:00")]
            )
            self.assertEqual(
                s.prices("BABA", core.dt("2026-09-11T00:00:00+00:00"))[0]["close"], 100
            )
            self.assertEqual(s.prices("BABA")[0]["close"], 101)

    def test_weights_and_bad_symbol(self):
        p = copy.deepcopy(PROFILE)
        for a in p["assets"]:
            a["weight"] = 50
        self.assertRaises(ValueError, core.validate_assets, p)
        p = copy.deepcopy(PROFILE)
        p["assets"][0]["id"] = "../../secret"
        self.assertRaises(ValueError, core.validate_assets, p)

    def test_model_chinese_numeric_prediction_rejected(self):
        e = dict(SEED[1], matches=core.relevance(SEED[1], PROFILE["assets"])[1])
        a = llm.fallback(e)
        a["summary"] = "若政策宽松，相关股票可能上涨百分之十，但也可能回落。"
        self.assertRaises(ValueError, llm.validate, {"analyses": [a]}, [e])

    def test_cost_bound_and_alias_safety(self):
        self.assertAlmostEqual(
            llm.cost_bound(
                {"prompt_tokens": 1000, "completion_tokens": 1000}, "deepseek-flash"
            ),
            0.0015,
        )
        self.assertIsNone(
            llm.cost_bound(
                {"prompt_tokens": 1000, "completion_tokens": 1000}, "unknown"
            )
        )


if __name__ == "__main__":
    unittest.main()
