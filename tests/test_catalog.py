import hashlib
import json
import tempfile
import unittest
from macro import catalog
from macro.store import Store


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        with self.store.connect() as c:
            for i in range(28):
                c.execute('INSERT INTO event_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                          (str(i),'v1','1','CN','news','2026-09-01','2026-09-01T09:00:00+08:00','A','https://example.com',f'事件 {i} 50%','<正文>','摘要','valid','[]'))
            c.execute("INSERT INTO event_records SELECT event_id,'v2','2',country,kind,event_date,'2026-09-01T02:00:00+00:00','B',source_url,'最新修订',quote_clean,calendar_summary,'warning',flags FROM event_records WHERE event_id='0'")
            for v,at in [(10,'2026-09-01T09:00:00+08:00'),(12,'2026-09-01T02:00:00+00:00')]:
                c.execute('INSERT INTO prices VALUES (?,?,?,?)',('TEST','2026-09-01',str(v),json.dumps(dict(close=v,available_at=at,source_name='A',currency='CNY',adjustment='raw'))))
                c.execute('INSERT INTO fx_observations VALUES (?,?,?,?,?,?)',('USD/CNY','2026-09-01',v,at,'https://example.com',str(v)))

    def test_latest_versions_counts_and_read_only(self):
        before = hashlib.sha256(self.store.path.read_bytes()).hexdigest()
        summary=catalog.overview(self.store)
        self.assertEqual(summary['counts'],dict(events=28,prices=1,fx=1))
        for kind,total in summary['counts'].items():
            self.assertEqual(sum(s['count'] for s in summary['sources'] if s['category']==kind),total)
        self.assertEqual(catalog.event(self.store,'0')['title'],'最新修订')
        for kind in ['prices','fx']:
            self.assertEqual(catalog.records(self.store,kind)['rows'][0]['value'],12)
        with catalog.connect(self.store) as c:
            with self.assertRaises(Exception): c.execute('DELETE FROM event_records')
        self.assertEqual(hashlib.sha256(self.store.path.read_bytes()).hexdigest(),before)

    def test_search_paging_and_errors(self):
        self.assertEqual(catalog.records(self.store,query='%')['total'],27)
        self.assertEqual(catalog.records(self.store,query="' OR 1=1 --")['total'],0)
        self.assertEqual(catalog.records(self.store,source='B')['total'],1)
        result=catalog.records(self.store,page=999)
        self.assertEqual((result['page'],len(result['rows'])),(2,3))
        self.assertNotIn('quote_clean',result['rows'][0])
        for kwargs in [dict(kind='raw'),dict(page=0),dict(query='x'*121)]:
            with self.assertRaises(ValueError): catalog.records(self.store,**kwargs)
        with self.assertRaises(ValueError): catalog.event(self.store,'missing')
