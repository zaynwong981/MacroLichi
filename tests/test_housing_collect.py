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

    def test_repeated_offline_stops_after_three_without_losing_baseline(self):
        manifest={f'2020-{i:02d}':URL for i in range(1,13)}
        with patch('macro.housing_collect.discover',return_value=manifest),patch('macro.sources.request',side_effect=sources.SourceError('offline')) as request:
            result=collect(self.store)
        self.assertEqual(request.call_count,3);self.assertEqual(len(result['errors']),3)
        self.assertEqual(len(housing.release_rows(self.store)),2)
