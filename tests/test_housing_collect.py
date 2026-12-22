import json
import tempfile
import unittest
from unittest.mock import patch
from macro import housing,sources
from macro.housing_collect import collect, collect_documents
from macro.store import Store
from tests.test_housing import fixture, URL


class HousingCollectorTests(unittest.TestCase):
    def setUp(self):
        clock=patch('macro.core.now',return_value='2026-10-19T12:00:00+08:00');clock.start();self.addCleanup(clock.stop)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.store=Store(self.tmp.name)
        for month in ['2026-08','2026-09']:
            release,rows=housing.parse_release(fixture(month),URL)
            housing.save_release(self.store,release,rows,known_at='2026-10-19T10:00:00+08:00')

    def test_incremental_rechecks_latest_and_keeps_first_observation(self):
        with patch('macro.housing_collect.discover',return_value={'2026-08':URL,'2026-09':URL}),patch('macro.sources.request',return_value=fixture()) as request:
            result=collect(self.store)
        request.assert_called_once();self.assertEqual(result['accepted'],['2026-09'])
        self.assertEqual(len(housing.release_rows(self.store)),2)
        self.assertEqual(housing.release_rows(self.store)[-1]['known_at'],'2026-10-19T10:00:00+08:00')

    def test_source_failure_keeps_old_month_and_records_issue(self):
        with patch('macro.housing_collect.discover',return_value={'2026-09':URL}),patch('macro.sources.request',side_effect=sources.SourceError('offline')):
            result=collect(self.store)
        self.assertEqual(result['status'],'partial');self.assertEqual(result['errors'][0]['month'],'2026-09')
        self.assertEqual(len(housing.release_rows(self.store)),2)
        with self.store.connect() as c:self.assertEqual(c.execute('SELECT count(*) FROM quality_issues').fetchone()[0],1)

    def test_incomplete_new_release_is_rejected_atomically(self):
        with patch('macro.housing_collect.discover',return_value={'2026-09':URL}),patch('macro.sources.request',return_value='<html>no table</html>'):
            result=collect(self.store)
        self.assertEqual(result['accepted'],[]);self.assertTrue(result['errors'])
        with self.store.connect() as c:self.assertEqual(c.execute('SELECT count(*) FROM housing_facts').fetchone()[0],1120)

    def test_empty_successful_rate_response_is_not_a_success(self):
        raw=json.dumps({'head':{'rep_code':'200'},'data':{'message':'only last year'},'records':[]})
        with patch('macro.sources.request',return_value=raw):result=collect_documents(self.store)
        self.assertEqual(result['documents_accepted'],0)
        self.assertEqual(len(result['errors']),3)
        self.assertEqual(housing.documents(self.store),[])

    def test_lpr_release_day_is_available_once_seen_without_rewriting_history(self):
        def collect_rates(at, five='4.10'):
            raw = json.dumps({'head': {'rep_code':'200'}, 'records': [
                {'showDateCN':'2026-10-21','1Y':'9','5Y':'9'},
                {'showDateCN':'2026-10-19','1Y':'3.6','5Y':five},
                {'showDateCN':'2026-09-21','1Y':'3.6','5Y':'4.25'}]})
            with patch('macro.core.now', return_value=at), patch('macro.sources.request',
                    side_effect=[raw, sources.SourceError('skip'), sources.SourceError('skip')]):
                result = collect_documents(self.store)
            self.assertEqual(result['documents_accepted'], 2)
            self.assertFalse(any(e['source']=='lpr' for e in result['errors']))
            return housing.documents(self.store, at)

        first = collect_rates('2026-10-19T01:05:00+00:00')
        self.assertEqual([d['date'] for d in first], ['2026-10-19', '2026-09-21'])
        self.assertEqual(first[0]['published_at'], '2026-10-19T09:05:00+08:00')
        self.assertEqual(first[0]['time_basis'], 'first_observation')
        self.assertFalse(housing.documents(self.store, '2026-10-19T09:04:59+08:00'))
        self.assertEqual(first, collect_rates('2026-10-19T05:30:00+00:00'))
        self.assertEqual(first, collect_rates('2026-10-20T00:00:00+00:00'))
        newer = collect_rates('2026-10-20T01:00:00+00:00', '4.05')
        self.assertEqual(newer[0]['rates']['5y'], 4.05)
        self.assertEqual(first, housing.documents(self.store, '2026-10-19T12:00:00+08:00'))
        with self.store.connect() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM housing_documents').fetchone()[0], 3)

    def test_repeated_offline_stops_after_three_without_losing_baseline(self):
        manifest={f'2020-{i:02d}':URL for i in range(1,13)}
        with patch('macro.housing_collect.discover',return_value=manifest),patch('macro.sources.request',side_effect=sources.SourceError('offline')) as request:
            result=collect(self.store)
        self.assertEqual(request.call_count,3);self.assertEqual(len(result['errors']),3)
        self.assertEqual(len(housing.release_rows(self.store)),2)
