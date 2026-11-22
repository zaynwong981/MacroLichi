import copy
import json
import tempfile
import unittest
from unittest.mock import patch
from macro import core, portfolio, llm, sources
from macro.service import Service
from macro.sample import SEED


class PortfolioRevision(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.s=Service(self.tmp.name)

    def test_baseline_and_selection_preserve_universe_and_reports(self):
        p=self.s.store.get('profile')
        self.assertEqual(len(p['assets']),15)
        self.assertNotIn('601899.SH',[a['id'] for a in p['assets']])
        original=copy.deepcopy(self.s.store.report())
        for mode,count in [('all',15),('A',4),('HK',2),('US',9),('custom',2)]:
            p.update(selection_mode=mode,selected_ids=['BABA','09988.HK'])
            saved=self.s.save_profile({**p,'refresh_report':True})
            self.assertEqual(len(saved['assets']),15)
            self.assertEqual(len(self.s.store.report()['profile']['assets']),count)
            self.assertEqual(self.s.store.report(original['id']),original)
        p['assets']=p['assets'][:1];p.update(selection_mode='all',selected_ids=[])
        self.assertEqual(len(self.s.save_profile(p)['assets']),15)

    def test_invalid_selection_and_amount(self):
        base=portfolio.baseline()
        for changes in [dict(selection_mode='custom',selected_ids=[]),dict(selection_mode='custom',selected_ids=['UNKNOWN']),dict(horizon='bad')]:
            with self.assertRaises(ValueError):core.validate_assets({**copy.deepcopy(base),**changes})
        for amount in [-1,float('inf'),True,'100']:
            p=copy.deepcopy(base);p['assets'][0]['holding']=amount
            with self.assertRaises(ValueError):core.validate_assets(p)
        p=copy.deepcopy(base);p['assets'][0].update(holding=12345.67,weight=15.5)
        saved=self.s.save_profile(p)
        self.assertEqual(saved['assets'][0]['holding'],12345.67)
        self.assertEqual(saved['assets'][0]['weight'],15.5)
        self.assertEqual(self.s.llm_provider(),'deepseek')

    def test_failed_refresh_preserves_profile_report_and_releases_lock(self):
        before = self.s.store.get('profile')
        report = self.s.store.report()
        p = {**before, 'selection_mode':'custom','selected_ids':['AAPL'], 'refresh_report':True}
        with patch.object(self.s, 'build', side_effect=RuntimeError('test refresh failed')):
            with self.assertRaises(RuntimeError): self.s.save_profile(p)
        self.assertEqual(self.s.store.get('profile'), before)
        self.assertEqual(self.s.store.report(), report)
        with patch.object(llm, 'generate', side_effect=AssertionError('save must stay local')):
            self.s.save_profile(p)
        self.assertEqual([a['id'] for a in self.s.store.report()['profile']['assets']], ['AAPL'])

    def test_save_rejected_during_report_update(self):
        before = self.s.store.get('profile')
        self.s.lock.acquire()
        try:
            with self.assertRaisesRegex(ValueError, '本次修改尚未保存'):
                self.s.save_profile({**before,'selection_mode':'HK','refresh_report':True})
        finally: self.s.lock.release()
        self.assertEqual(self.s.store.get('profile'), before)

    def test_ranking_counts_issuers_not_crosslistings(self):
        assets=portfolio.baseline()['assets']; e={**SEED[0]}; cutoff=core.dt('2026-09-15T00:00:00+08:00')
        one=[a for a in assets if a['id']=='BABA'];two=[a for a in assets if a['issuer']=='alibaba']
        self.assertEqual(core.priority(e,one,cutoff)['total'],core.priority(e,two,cutoff)['total'])
        self.assertEqual(core.priority({**e,'status':'conflict'},assets,cutoff)['total'],0)
        routine={**e,'id':'pboc-omo-test','title':'央行逆回购','kind':'policy'}
        self.assertLess(core.priority(routine,assets,cutoff)['total'],core.priority(e,assets,cutoff)['total'])
        self.assertLessEqual(len(core.brief('测试摘要，'*30)),80)

    def test_nested_llm_payload_omits_private_amounts(self):
        e={**SEED[0],'matches':core.relevance(SEED[0],portfolio.baseline()['assets'])[1]}
        e['holding']=7654321;e['weight']=99
        for a in e['matches']:a.update(holding=7654321,weight=99)
        payloads=[]
        def request(url,payload,**kwargs):
            payloads.append(payload)
            events=json.loads(payload['messages'][1]['content'])['events']
            result={'analyses':[llm.fallback(x) for x in events]}
            return json.dumps({'model':'deepseek-flash','usage':{},'choices':[{'finish_reason':'stop','message':{'content':json.dumps(result,ensure_ascii=False)}}]})
        # Do not write mock model responses into the active project's diagnostic directory.
        with patch.object(llm,'secret',return_value='test'),patch.object(llm,'request',side_effect=request),patch('pathlib.Path.write_text'):
            llm.generate_batch([e],0,'deepseek')
        sent=json.dumps(payloads,ensure_ascii=False)
        for private in ['holding','weight','7654321']: self.assertNotIn(private,sent)
        self.assertEqual(llm.PROVIDERS['deepseek']['url'],'https://api.deepseek.com/chat/completions')

    def test_corpus_gap_window_is_bounded(self):
        calls=[]
        def rows(api,start,end,return_stats):
            calls.append((start,end));return [],{'raw_rows':0}
        with patch.object(sources,'corpus_events',side_effect=rows),patch.object(sources.time,'sleep'):
            sources.corpus_range('news','2026-09-20T00:00:00+08:00','2026-09-20T13:00:00+08:00')
        self.assertEqual(len(calls),3)
        self.assertEqual(calls[0][1],calls[1][0])
        with self.assertRaises(ValueError):sources.corpus_range('news','2026-01-01T00:00:00+08:00','2026-09-28T00:00:00+08:00')
