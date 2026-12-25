import copy
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from macro.service import Service
from macro import governance


class Stability(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = Service(self.tmp.name)
        self.store = self.service.store

    def tearDown(self):
        self.tmp.cleanup()

    def test_selecting_existing_snapshot_survives_reload_without_rewriting_it(self):
        old = self.store.report()
        later = dict(old, id='later', created_at='2099-01-01T00:00:00+08:00')
        self.store.save_report(later)
        self.store.save_report(old, profile=self.store.get('profile'))
        self.assertEqual(self.service.state()['report']['id'], old['id'])
        self.assertEqual(Service(self.tmp.name).store.report()['id'], old['id'])
        self.assertEqual(self.store.report(old['id']), old)
        self.assertEqual(self.store.report('later'), later)

    def test_state_uses_compact_queries_and_history_matches_snapshot(self):
        report = self.store.report()
        with patch.object(self.store, 'events', side_effect=AssertionError('full events read')), patch.object(self.store, 'reports', side_effect=AssertionError('full reports read')):
            state = self.service.state()
        summary = state['history'][0]
        self.assertEqual(summary['event_count'], len(report['events']))
        self.assertEqual(summary['asset_names'], [a['name'] for a in report['profile']['assets']])
        self.assertNotIn('profile', summary)
        self.assertNotIn('events', summary)

    def test_transaction_closes_and_rolls_back_on_error(self):
        with self.assertRaises(RuntimeError):
            with self.store.connect() as conn:
                conn.execute("INSERT INTO kv VALUES ('rollback-test','1')")
                raise RuntimeError('rollback')
        self.assertIsNone(self.store.get('rollback-test'))
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute('SELECT 1')

    def test_import_respects_generation_lock_and_releases_on_validation_error(self):
        self.service.lock.acquire()
        try:
            with self.assertRaisesRegex(ValueError, '任务正在运行'):
                self.service.import_data({'type': 'prices', 'rows': []})
        finally:
            self.service.lock.release()
        with self.assertRaises(ValueError):
            self.service.import_data({'type': 'bad', 'rows': []})
        self.assertTrue(self.service.lock.acquire(blocking=False))
        self.service.lock.release()

    def test_display_labels_leave_evidence_and_phase_intact(self):
        event = {'kind':'news','phase':'已公布','quote':'原文','source_url':'https://tushare.pro/document/2?doc_id=143'}
        original = copy.deepcopy(event)
        result = governance.display_event(event)
        self.assertEqual(result['display_phase'], '资讯已发布')
        self.assertTrue(result['source_is_documentation'])
        self.assertEqual(event, original)
