import json
import tempfile
import unittest

from macro import boundaries, core, governance
from macro.store import Store


class BoundaryCleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)

    def test_cleanup_removes_boundary_prices_and_source_owned_nodes(self):
        cap = governance.Capture(self.store)
        good = {
            "id": "major_news-good",
            "title": "其他来源事件",
            "country": "CN",
            "source_name": "Tushare · major_news",
            "source_url": "https://tushare.pro/document/2?doc_id=195",
            "quote": "正文提到 CCTV，但不是 cctv_news 来源。",
            "known_at": "2026-09-21T00:00:00+00:00",
            "date": "2026-09-21",
            "kind": "news",
        }
        removed = {
            **good,
            "id": "cctv_news-old",
            "title": "待删除来源事件",
            "source_name": "Tushare · cctv_news",
        }
        self.store.upsert_events([good, removed])
        with self.store.connect() as c:
            removed_version = c.execute(
                "SELECT version FROM events WHERE id='cctv_news-old'"
            ).fetchone()[0]
            c.execute(
                """INSERT INTO event_records VALUES
                (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    removed["id"], removed_version, governance.CLEANER_VERSION,
                    "CN", "news", removed["date"], removed["known_at"],
                    removed["source_name"], removed["source_url"], removed["title"],
                    removed["quote"], removed["title"], "excluded", "[]",
                ),
            )
        boundary_price = {
            "asset_id": "BABA", "date": "2019-12-31", "close": 10,
            "close_at": "2019-12-31T16:00:00-05:00",
            "available_at": "2026-09-20T00:00:00+00:00", "currency": "USD",
            "adjustment": "adjusted", "source_url": "https://example.com",
            "source_name": "Example",
        }
        valid_price = {**boundary_price, "date": "2020-01-02", "close_at": "2020-01-02T16:00:00-05:00"}
        self.store.save_prices([boundary_price, valid_price])
        with self.store.connect() as c:
            version = core.price_version(boundary_price)
            c.execute(
                "INSERT INTO lineage VALUES (?,?,?,?,?)",
                (cap.id, "行情 BABA", "price", "BABA:2019-12-31", version),
            )
            report = {
                "events": [removed, good],
                "sources": [
                    {"name": "Tushare cctv_news", "status": "ok"},
                    {"name": "Tushare major_news", "status": "ok"},
                ],
            }
            c.execute("INSERT INTO reports VALUES (?,?,?)", ("r", core.now(), json.dumps(report, ensure_ascii=False)))
            c.execute("INSERT INTO kv VALUES (?,?)", ("source_status", json.dumps(report["sources"], ensure_ascii=False)))

        with self.store.connect() as c:
            result = boundaries.cleanup_connection(c)
        self.assertEqual(result["boundary_prices"], 1)
        self.assertEqual(result["source_events"], 1)
        with self.store.connect() as c:
            self.assertEqual(boundaries.boundary_audit(c)["boundary_prices"], 0)
            self.assertEqual(boundaries.boundary_audit(c)["source_events"], 0)
            self.assertEqual(c.execute("SELECT count(*) FROM events WHERE id='major_news-good'").fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT count(*) FROM prices").fetchone()[0], 1)
            report = json.loads(c.execute("SELECT body FROM reports WHERE id='r'").fetchone()[0])
            sources = json.loads(c.execute("SELECT value FROM kv WHERE key='source_status'").fetchone()[0])
        self.assertEqual([event["id"] for event in report["events"]], ["major_news-good"])
        self.assertEqual([source["name"] for source in report["sources"]], ["Tushare major_news"])
        self.assertEqual([source["name"] for source in sources], ["Tushare major_news"])


if __name__ == "__main__":
    unittest.main()
