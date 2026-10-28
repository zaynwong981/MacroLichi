import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from macro import demo, sources, housing
from macro.service import Service
from macro.store import Store


class OfflineDemoTests(unittest.TestCase):
    def test_fresh_demo_is_nonempty_and_preserves_user_changes_on_restart(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {'MACROLICHI_OFFLINE_DEMO':'1'}):
            demo.prepare(root)
            service = Service(root)
            state = service.state()
            self.assertEqual(state['demo_mode'], demo.MARKER)
            self.assertEqual(state['event_version_count'], 4)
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

    def test_existing_unmarked_database_is_refused_without_writes(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(root)
            store.put('private-marker', 'preserve')
            before = Path(store.path).read_bytes()
            with self.assertRaisesRegex(ValueError, '空工作区'):
                demo.prepare(root)
            self.assertEqual(Path(store.path).read_bytes(), before)

    def test_demo_blocks_real_environment_keys_and_every_remote_request(self):
        with patch.dict(os.environ, {'MACROLICHI_OFFLINE_DEMO':'1','ARK_API_KEY':'synthetic-env-key'}), patch('macro.sources.urllib.request.build_opener') as network, patch('pathlib.Path.read_text', side_effect=AssertionError('read private env')):
            self.assertEqual(sources.secret('ARK_API_KEY'), '')
            self.assertEqual(sources.secret('TUSHARE_TOKEN'), '')
            with self.assertRaisesRegex(sources.SourceError, '合成体验'):
                sources.request('https://www.stats.gov.cn/')
            network.assert_not_called()
