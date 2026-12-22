import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from macro import catalog, demo, sources, housing
from macro.service import Service
from macro.store import Store


class OfflineDemoTests(unittest.TestCase):
    def test_existing_workspace_check_closes_read_handle_on_every_exit(self):
        real_connect = sqlite3.connect
        for state in ('marked', 'unmarked', 'missing-table'):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as root:
                store = Store(Path(root) / 'demo #1')
                if state == 'marked':
                    store.put('demo_mode', demo.MARKER)
                elif state == 'missing-table':
                    with store.connect() as connection:
                        connection.execute('DROP TABLE kv')
                before = store.path.read_bytes()
                readers = []

                def capture(*args, **kwargs):
                    connection = real_connect(*args, **kwargs)
                    readers.append(connection)
                    return connection

                try:
                    with patch('macro.demo.sqlite3.connect', side_effect=capture):
                        if state == 'marked':
                            demo.prepare(store.path.parent.parent)
                        else:
                            with self.assertRaisesRegex(ValueError, '空工作区'):
                                demo.prepare(store.path.parent.parent)
                    self.assertEqual(len(readers), 1)
                    with self.assertRaises(sqlite3.ProgrammingError):
                        readers[0].execute('SELECT 1')
                    self.assertEqual(store.path.read_bytes(), before)
                finally:
                    for connection in readers:
                        connection.close()

    def test_fresh_demo_is_nonempty_and_preserves_user_changes_on_restart(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {'MACROLICHI_OFFLINE_DEMO':'1'}):
            demo.prepare(root)
            service = Service(root)
            state = service.state()
            self.assertEqual(state['demo_mode'], demo.MARKER)
            self.assertEqual(state['event_version_count'], 17)
            self.assertEqual(catalog.records(service.store)["total"],17)
            self.assertEqual(catalog.records(service.store,"prices")["total"],16)
            with service.store.connect() as db:
                db.execute("DELETE FROM event_records WHERE event_id='synthetic-repo'")
            self.assertEqual(catalog.records(Service(root).store)["total"],17)
            self.assertGreater(len(state['report']['events']), 0)
            self.assertEqual(len(housing.overview(service.store)['history']), 3)
            self.assertEqual(housing.overview(service.store)['coverage']['missing'], [])
            calendar=housing.calendar_events(service.store,demo.CUTOFF,['深圳'])
            self.assertTrue(all(e['source_name']=='合成体验数据（非官方事实）' for e in calendar))
            self.assertTrue(all(e['fact_status']=='合成示例' for e in calendar))
            self.assertTrue(all(not value for value in state['credentials'].values()))
            service.store.put('housing_profile', {'cities':['北京'], 'properties':[]})
            demo.prepare(root)
            self.assertEqual(Service(root).store.get('housing_profile')['cities'], ['北京'])

    def test_demo_clock_survives_city_and_portfolio_edits(self):
        with tempfile.TemporaryDirectory() as root:
            demo.prepare(root)
            svc = Service(root)
            saved = svc.save_housing({"cities": ["广州"], "properties": []})
            self.assertEqual(saved["report"]["cutoff"], demo.CUTOFF)
            self.assertIn("历史", saved["report"]["mode"])
            profile = dict(svc.store.get("profile"), selection_mode="custom", selected_ids=["BABA"])
            report = svc.save_profile(dict(profile, refresh_report=True, include_report=True))["report"]
            self.assertEqual(report["cutoff"], demo.CUTOFF)
            with patch("macro.core.now", return_value="2025-01-01T08:00:00+08:00"):
                context = svc.investment.period_context(dict(report_id=report["id"], period="month"))
                self.assertTrue(context["preview"])
                self.assertTrue(context["brief"]["ready"])
                self.assertEqual(context["route"]["market"], "both")

    def test_reopened_demo_stays_local_even_when_flag_is_omitted(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"MACROLICHI_OFFLINE_DEMO":"0"}):
            demo.prepare(root)
            svc = Service(root)
            with patch.object(sources, "secret", side_effect=AssertionError), patch("macro.refresh.due") as due:
                self.assertFalse(any(svc.state()["credentials"].values()))
                self.assertEqual(svc.start(dict(force=True))["status"], "idle")
                with self.assertRaisesRegex(ValueError,"合成演示"):
                    svc.collect_housing({})
                due.assert_not_called()

    def test_existing_unmarked_database_is_refused_without_writes(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(root)
            store.put('private-marker', 'preserve')
            before = Path(store.path).read_bytes()
            with self.assertRaisesRegex(ValueError, '空工作区'):
                demo.prepare(root)
            self.assertEqual(Path(store.path).read_bytes(), before)

    def test_demo_blocks_real_environment_keys_and_every_remote_request(self):
        with patch.dict(os.environ, {'MACROLICHI_OFFLINE_DEMO':'1','DEEPSEEK_API_KEY':'synthetic-env-key'}), patch('macro.sources.urllib.request.build_opener') as network, patch('pathlib.Path.read_text', side_effect=AssertionError('read private env')):
            self.assertEqual(sources.secret('DEEPSEEK_API_KEY'), '')
            self.assertEqual(sources.secret('TUSHARE_TOKEN'), '')
            with self.assertRaisesRegex(sources.SourceError, '合成体验'):
                sources.request('https://www.stats.gov.cn/')
            network.assert_not_called()
