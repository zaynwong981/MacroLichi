import tempfile
import unittest
from unittest.mock import patch

from macro import core, demo, feed, llm, portfolio
from macro.service import Service
from macro.store import Store


class Recommendations(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = workspace.name
        demo.prepare(self.root)
        self.service = Service(self.root)

    def test_same_official_facts_different_reader_and_no_network_on_save(self):
        with patch.object(llm, 'generate', side_effect=AssertionError('unexpected model call')):
            def switch(**fields):
                profile = {**self.service.store.get('profile'), **fields}
                return self.service.save_profile(dict(profile, refresh_report=True, include_report=True))['report']
            cash = switch(selection_mode='cash', assets=[])
            self.assertEqual(cash['profile']['assets'], [])
            self.assertTrue(all(not e['matches'] for e in cash['events']))
            self.assertIn('现金观察', cash['events'][0]['ranking']['why'])
            self.assertEqual(core.dt(cash['cutoff']), core.dt(demo.CUTOFF))
            watch = switch(selection_mode='custom', selected_ids=['AAPL'], topic='美元利率')
            self.assertEqual(watch['events'][0]['id'], 'synthetic-prior-11')
            self.assertIn('synthetic-2', {e['id'] for e in watch['events']})
            self.assertIn('关注的苹果', watch['events'][0]['ranking']['why'])
            pool = self.service.store.get('profile')['assets']
            next(a for a in pool if a['id'] == 'AAPL').update(position='held', weight=45)
            held = switch(assets=pool)
            self.assertGreater(held['events'][0]['score'], watch['events'][0]['score'])
            self.assertEqual(self.service.store.report(watch['id'])['events'][0]['score'], watch['events'][0]['score'])
            general = switch(selection_mode='general', topic='')
            self.assertEqual(len(general['events']), 7)
            self.assertTrue(all(not e['matches'] for e in general['events']))

    def test_event_duplicates_distinct_announcements_and_cap(self):
        day = '2026-09-09'
        seed = dict(country='CN', kind='news', source_url='https://www.pbc.gov.cn/', source_name='中国人民银行',
                    date=day, known_at=day+'T09:00:00+08:00', quote='合成测试公告。', factors=['中国利率'])
        events = [core.sanitize_event(dict(seed, id=f'item-{i}', title=f'不同公告 {i}')) for i in range(14)]
        events.append(core.sanitize_event(dict(seed, id='duplicate', title='不同公告 2')))
        self.service.store.upsert_events(events)
        r = self.service.build(demo.CUTOFF, False)
        self.assertEqual(r['candidate_count'], 21)
        self.assertEqual(len(r['events']), 10)
        self.assertEqual(len({e['title'] for e in r['events']}), 10)
        self.assertEqual([e['score'] for e in r['events']], sorted([e['score'] for e in r['events']], reverse=True))

    def test_old_forced_provider_migrates_once_manual_choice_survives(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(root)
            store.put('settings', dict(calendar_view='month', glossary=False, llm_provider='deepseek'))
            first = Service(root)
            self.assertEqual(first.llm_provider(), 'openai')
            first.save_settings({'llm_provider':'deepseek'})
            self.assertEqual(Service(root).settings(), dict(calendar_view='month', glossary=False, llm_provider='deepseek'))

    def test_source_conflict_cannot_receive_direction_or_high_rank(self):
        p = portfolio.baseline()
        event = dict(title='招商银行发布公告', country='CN', date='2026-09-09', id='conflict',
                     factors=[], status='conflict', source_url='https://example.com/x', source_name='转引', quote='公告')
        matches = feed.associations(event, p['assets'])
        self.assertEqual(matches[0]['basis'], '企业点名')
        r = feed.rank(event, p, matches, core.dt(demo.CUTOFF))
        self.assertEqual(r['total'], 0)
        self.assertIn('暂停', r['path'])
