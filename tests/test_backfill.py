import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from bs4 import BeautifulSoup

from macro import backfill, governance, sources
from macro.store import Store


class BackfillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)

    def test_approved_plan_has_exact_assets_and_half_open_boundaries(self):
        end = date(2026, 9, 21)
        job_id = backfill.ensure_job(self.store, end)
        with self.store.connect() as connection:
            job = connection.execute("SELECT * FROM backfill_jobs WHERE id=?", (job_id,)).fetchone()
            scope = json.loads(job["scope_json"])
            assets = [row[0] for row in connection.execute("SELECT DISTINCT target FROM backfill_chunks WHERE job_id=? AND source='price' ORDER BY target", (job_id,))]
            news = connection.execute("SELECT min(start_date),max(end_date) FROM backfill_chunks WHERE job_id=? AND source='news'", (job_id,)).fetchone()
        self.assertEqual(scope["scope_code"], backfill.SCOPE_CODE)
        self.assertEqual(assets, sorted(["600036.SH", "300750.SZ", "00700.HK", "09988.HK", "BABA", "PDD"]))
        self.assertEqual(tuple(news), ("2024-01-01", "2026-09-21"))
        self.assertEqual(backfill.ensure_job(self.store), job_id)

    def test_month_day_and_year_windows_do_not_gap_or_overlap(self):
        for function in (backfill.month_windows, backfill.day_windows, backfill.year_windows):
            rows = list(function(date(2024, 1, 1), date(2026, 3, 5)))
            self.assertEqual(rows[0][0], date(2024, 1, 1))
            self.assertEqual(rows[-1][1], date(2026, 3, 5))
            self.assertTrue(all(left[1] == right[0] for left, right in zip(rows, rows[1:])))

    def test_provider_rows_have_response_level_lineage_without_token(self):
        capture = governance.Capture(self.store)
        response_id = capture.raw(
            "Tushare news",
            "https://api.tushare.pro",
            {"api_name": "news", "params": {"src": "cls"}, "token": "must-not-persist"},
            '{"data":{"fields":["datetime","title","content"],"items":[]}}',
        )
        capture.row(response_id, "Tushare news", "news:x", "hash", "corpus_row", None, 0)
        with self.store.connect() as connection:
            meta = connection.execute("SELECT request_meta FROM raw_responses").fetchone()[0]
            row = connection.execute("SELECT entity_type,entity_id FROM raw_rows").fetchone()
        self.assertNotIn("must-not-persist", meta)
        self.assertEqual(tuple(row), ("corpus_row", None))

    def test_historical_corpus_uses_observation_time_and_stable_id(self):
        raw = [{"datetime": "2024-01-02 10:00:00", "title": "央行开展逆回购", "content": "央行开展逆回购操作"}]
        with patch.object(sources, "tus", return_value=raw), patch.object(sources, "now", side_effect=["2026-09-20T00:00:00+00:00", "2026-09-21T00:00:00+00:00"]):
            first = sources.corpus_events("news", "2024-01-02", "2024-01-03")[0]
            second = sources.corpus_events("news", "2024-01-02", "2024-01-03")[0]
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(first["released_at"], "2024-01-02T10:00:00+08:00")
        self.assertGreater(first["known_at"], first["released_at"])
        self.assertNotEqual(first["known_at"], second["known_at"])

    def test_bea_duplicate_rows_collapse_to_indicator_and_timestamp(self):
        year = datetime.now(timezone.utc).year
        html = "<table>" + "".join(
            "<tr><td>GDP September 30 8:30 AM</td></tr>" for _ in range(2)
        ) + "</table>"
        with patch.object(sources, "soup", return_value=BeautifulSoup(html, "html.parser")):
            rows = sources.bea_events()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], f"{year}-09-30")

    def test_bea_distinguishes_simultaneous_gdp_and_outlays_across_years(self):
        html = """<table><tr><th>Year 2026</th></tr>
          <tr><td>December 22 8:30 AM</td><td>GDP, State GDP and State Personal Income</td></tr>
          <tr><td>December 22 8:30 AM</td><td>Personal Income and Outlays, November 2026</td></tr>
          <tr><th>Year 2027</th></tr>
          <tr><td>January 25 8:30 AM</td><td>GDP, 4th Quarter 2026</td></tr></table>"""
        with patch.object(sources, "soup", return_value=BeautifulSoup(html, "html.parser")):
            rows = sources.bea_events()
        self.assertEqual([e['title'] for e in rows],
                         ['美国 GDP 发布', '美国个人收入与支出（含 PCE）', '美国 GDP 发布'])
        self.assertEqual(rows[0]['scheduled_at'], rows[1]['scheduled_at'])
        self.assertNotEqual(rows[0]['id'], rows[1]['id'])
        self.assertEqual([e['date'] for e in rows], ['2026-12-22', '2026-12-22', '2027-01-25'])

    def test_truncation_splits_chunk_and_parent_is_not_admitted(self):
        job_id = backfill.ensure_job(self.store, date(2024, 2, 1))
        with self.store.connect() as connection:
            row = dict(connection.execute("SELECT * FROM backfill_chunks WHERE job_id=? AND source='npr' ORDER BY start_date LIMIT 1", (job_id,)).fetchone())
        row["job_id"] = job_id
        self.assertTrue(backfill._split_if_truncated(self.store, row, 1000))
        with self.store.connect() as connection:
            parent_status = connection.execute("SELECT status FROM backfill_chunks WHERE job_id=? AND source='npr' AND start_date=? AND end_date=?", (job_id, row["start_date"], row["end_date"])).fetchone()[0]
            children = connection.execute("SELECT count(*) FROM backfill_chunks WHERE job_id=? AND source='npr' AND request_meta LIKE '%split_from%'", (job_id,)).fetchone()[0]
        self.assertEqual(parent_status, "split")
        self.assertEqual(children, 2)

    def test_stale_running_chunk_becomes_resumable(self):
        job_id = backfill.ensure_job(self.store, date(2024, 1, 2))
        old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        with self.store.connect() as connection:
            connection.execute("UPDATE backfill_chunks SET status='running',started_at=? WHERE job_id=? AND source='official' AND target='fed'", (old, job_id))
        backfill.recover_stale_chunks(self.store, job_id)
        with self.store.connect() as connection:
            status = connection.execute("SELECT status FROM backfill_chunks WHERE job_id=? AND source='official' AND target='fed'", (job_id,)).fetchone()[0]
        self.assertEqual(status, "pending")

    def test_yahoo_range_does_not_admit_previous_local_date(self):
        payload = {
            "chart": {"result": [{
                "meta": {"exchangeTimezoneName": "America/New_York"},
                "timestamp": [
                    int(datetime(2019, 12, 31, 17, tzinfo=timezone.utc).timestamp()),
                    int(datetime(2020, 1, 2, 17, tzinfo=timezone.utc).timestamp()),
                ],
                "indicators": {"quote": [{}], "adjclose": [{"adjclose": [10, 11]}]},
            }]}
        }
        with patch.object(sources, "request", return_value=json.dumps(payload)):
            rows = sources.yahoo_prices(
                {"id": "BABA", "market": "US", "currency": "USD"},
                date(2020, 1, 1),
                date(2020, 12, 31),
            )
        self.assertEqual([row["date"] for row in rows], ["2020-01-02"])


if __name__ == "__main__":
    unittest.main()
