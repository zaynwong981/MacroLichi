import copy
import gzip
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from macro import governance, core
from macro.store import Store
from macro.sample import SEED


class GovernanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)

    def test_clean_encoded_html_preserves_financial_numbers(self):
        raw = '&lt;article&gt;&lt;p&gt;逆回购利率1.50%，规模2,000亿元&lt;/p&gt;&lt;script&gt;bad()&lt;/script&gt;&lt;/article&gt;&lt;footer&gt;导航&lt;/footer&gt;'
        self.assertEqual(governance.clean_content(raw), '逆回购利率1.50%，规模2,000亿元')

    def test_inline_rate_not_split_and_summary_preserves_amount(self):
        self.assertEqual(governance.clean_content('<p>利率1.<span>40</span>%</p>'), '利率1.40%')
        e={'id':'pboc-omo-test','title':'央行公开市场操作','quote':'开展了1620亿元7天期逆回购操作。同时，开展了6000亿元隔夜逆回购操作。'}
        self.assertEqual(governance.calendar_summary(e),'7天逆回购 1620亿元；隔夜 6000亿元')

    def test_legacy_flattened_footer_removed(self):
        raw = "逆回购利率1.50%，规模200亿元。 打印本页 关闭窗口 法律声明 | 联系我们"
        self.assertEqual(governance.clean_content(raw), "逆回购利率1.50%，规模200亿元。")

    def test_raw_dedup_credentials_and_normalized_lineage(self):
        cap = governance.Capture(self.store)
        payload = {'api_name':'news','params':{'src':'cls'},'token':'secret-test'}
        for _ in range(2):
            cap.raw('Tushare news','https://api.tushare.pro',payload,'{"data":1}')
        e = core.sanitize_event(copy.deepcopy(SEED[0]))
        cap.ingest([e],[],None,[])
        with self.store.connect() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM raw_objects').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT count(*) FROM raw_responses').fetchone()[0],2)
            self.assertNotIn('secret-test',c.execute('SELECT request_meta FROM raw_responses').fetchone()[0])
            self.assertEqual(gzip.decompress(c.execute('SELECT gzip_body FROM raw_objects').fetchone()[0]),b'{"data":1}')
            self.assertEqual(c.execute('SELECT count(*) FROM lineage').fetchone()[0],1)
        self.assertEqual(governance.profile(self.store)['integrity'],'ok')
        cap.fail('LaterLLMFailure')
        self.assertEqual(governance.profile(self.store)['last_run']['status'],'complete')

    def test_bad_row_quarantined_and_removed_source_not_persisted(self):
        e=core.sanitize_event(copy.deepcopy(SEED[0]))
        blocked={**e,'id':'cctv_news-test','source_name':'Tushare · cctv_news'}
        invalid={**e,'id':'bad','quote':'<script>bad()</script>'}
        cap=governance.Capture(self.store)
        result=cap.ingest([blocked,invalid,e],[],None,[])
        self.assertEqual(result['events_accepted'],1)
        self.assertEqual(result['quality_issues'],1)
        self.assertEqual(governance.profile(self.store)['last_run']['status'],'partial')
        self.assertNotIn('cctv_news-test',self.store.events())
        with self.store.connect() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM event_records WHERE event_id='cctv_news-test'").fetchone()[0],0)

    def test_stale_run_is_abandoned_from_heartbeat_but_fresh_run_remains(self):
        old = governance.Capture(self.store)
        fresh = governance.Capture(self.store)
        closed_at = datetime(2026, 9, 21, 8, tzinfo=timezone.utc)
        stale_at = (closed_at - timedelta(hours=2)).isoformat()
        with self.store.connect() as c:
            c.execute(
                "UPDATE ingest_runs SET started_at=?,heartbeat_at=? WHERE id=?",
                (stale_at, stale_at, old.id),
            )
        self.assertEqual(
            governance.close_stale_runs(
                self.store, stale_seconds=3600, at=closed_at.isoformat()
            ),
            1,
        )
        with self.store.connect() as c:
            statuses = dict(c.execute("SELECT id,status FROM ingest_runs"))
            summary = json.loads(
                c.execute("SELECT summary FROM ingest_runs WHERE id=?", (old.id,)).fetchone()[0]
            )
        self.assertEqual(statuses[old.id], "abandoned")
        self.assertEqual(statuses[fresh.id], "running")
        self.assertEqual(summary["reason"], "heartbeat_timeout")

    def test_schema_three_adds_heartbeat(self):
        with self.store.connect() as c:
            columns = {row["name"] for row in c.execute("PRAGMA table_info(ingest_runs)")}
            versions = {row[0] for row in c.execute("SELECT version FROM schema_migrations")}
        self.assertIn("heartbeat_at", columns)
        self.assertIn(3, versions)

    def test_cleaning_does_not_mutate_evidence_or_add_versions(self):
        e=core.sanitize_event(copy.deepcopy(SEED[0])); e['quote']='<p>正文利率1.50%</p>'
        self.store.upsert_events([e])
        governance.normalize_events(self.store,[e,e])
        self.assertEqual(self.store.events()[e['id']][0]['quote'],e['quote'])
        with self.store.connect() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM event_records').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT quote_clean FROM event_records').fetchone()[0],'正文利率1.50%')

    def test_price_refresh_is_not_a_new_fact(self):
        p = {"asset_id":"TEST", "date":"2026-09-01", "close":10,
             "close_at":"2026-09-01T16:00:00+08:00", "available_at":"2026-09-02T00:00:00+08:00",
             "currency":"CNY", "adjustment":"raw", "source_url":"https://example.com"}
        self.store.save_prices([p])
        self.store.save_prices([{**p,"available_at":"2026-09-03T00:00:00+08:00"}])
        with self.store.connect() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM prices').fetchone()[0],1)
        self.assertEqual(self.store.prices('TEST')[0]['available_at'],p['available_at'])

    def test_price_fact_view_has_one_current_row_per_source_and_adjustment(self):
        p = {"asset_id":"TEST", "date":"2026-09-01", "close":10,
             "close_at":"2026-09-01T16:00:00+08:00", "available_at":"2026-09-02T00:00:00+08:00",
             "currency":"CNY", "adjustment":"raw", "source_url":"https://example.com",
             "source_name":"Example"}
        self.store.save_prices([p, {**p, "close": 11, "available_at":"2026-09-03T00:00:00+08:00"}])
        with self.store.connect() as c:
            rows = c.execute("SELECT close FROM price_facts WHERE asset_id='TEST'").fetchall()
        self.assertEqual([row[0] for row in rows], [11])

    def test_report_projection_preserves_original_snapshot(self):
        from macro.service import Service
        report = {"events":[{**SEED[0], "quote":"<p>利率1.5%</p>"}]}
        view = Service.display_report(report)
        self.assertEqual(view['events'][0]['quote_clean'],'利率1.5%')
        self.assertEqual(report['events'][0]['quote'],'<p>利率1.5%</p>')
        self.assertNotIn('quote_clean',report['events'][0])

    def test_cctv_disabled_without_network(self):
        from unittest.mock import patch
        from macro import sources
        with patch.object(sources,'tus') as request:
            self.assertEqual(sources.corpus_events('cctv_news'),[])
            request.assert_not_called()

if __name__=='__main__': unittest.main()
