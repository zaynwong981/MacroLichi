import json
import tempfile
import unittest
from unittest.mock import patch
from macro import core, llm, portfolio
from macro.sample import SEED
from macro.service import Service


class DeepSeekDefault(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = Service(self.tmp.name)

    def test_new_install_and_missing_or_invalid_provider_default_to_deepseek(self):
        self.assertEqual(self.service.llm_provider(), 'deepseek')
        self.assertEqual(self.service.state()['settings']['llm_provider'], 'deepseek')
        for provider in [None, '', 'unknown']:
            self.service.store.put('settings', {'llm_provider': provider})
            self.assertEqual(self.service.llm_provider(), 'deepseek')

    def test_switch_persists_preserving_reader_preferences_and_reports(self):
        old_report = self.service.store.report()
        old_profile = self.service.store.get('profile')
        self.service.save_settings({'calendar_view':'month','glossary':False,'llm_provider':'ark'})
        self.service.save_settings({'llm_provider':'deepseek'})
        restored = Service(self.tmp.name)
        self.assertEqual(restored.llm_provider(), 'deepseek')
        self.assertEqual(restored.store.get('settings'), {'calendar_view':'month','glossary':False,'llm_provider':'deepseek'})
        self.assertEqual(restored.store.report(), old_report)
        self.assertEqual(restored.store.get('profile'), old_profile)
        # An explicit user choice of Ark still works.
        restored.save_settings({'llm_provider':'ark'})
        self.assertEqual(restored.llm_provider(), 'ark')

    def test_canonical_model_payload_and_structured_output(self):
        event = {**SEED[0], 'matches': core.relevance(SEED[0], portfolio.baseline()['assets'])[1]}
        event['holding'] = 7654321
        for asset in event['matches']:
            asset.update(holding=7654321, weight=99)
        payloads = []
        def response(url, payload, **kwargs):
            payloads.append(payload)
            events = json.loads(payload['messages'][1]['content'])['events']
            analyses = [llm.fallback(e) for e in events]
            return json.dumps({'model':'deepseek-flash','usage':{},'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'analyses':analyses},ensure_ascii=False)}}]})
        with patch.object(llm,'secret',return_value='synthetic'), patch.object(llm,'request',side_effect=response), patch('pathlib.Path.write_text'):
            results, run = llm.generate_batch([event],provider=self.service.llm_provider())
        self.assertEqual(payloads[0]['model'], 'deepseek-flash')
        self.assertEqual(payloads[0]['thinking'], {'type':'disabled'})
        self.assertEqual(payloads[0]['response_format'], {'type':'json_object'})
        self.assertEqual(set(results), {event['id']})
        self.assertEqual(run['pricing_checked'], '2026-10-19')
        sent = json.dumps(payloads,ensure_ascii=False)
        for private in ['holding','weight','7654321']:
            self.assertNotIn(private,sent)
