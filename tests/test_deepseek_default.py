import json
import tempfile
import unittest
from unittest.mock import patch
from macro import core, llm, portfolio, sources
from macro.sample import SEED
from macro.service import Service


class ProviderDefaults(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = Service(self.tmp.name)

    def test_new_install_and_legacy_values_use_openai(self):
        self.assertEqual(self.service.llm_provider(), 'openai')
        self.assertEqual(self.service.state()['settings']['llm_provider'], 'openai')
        for provider in [None, '', 'unknown', 'ark']:
            self.service.store.put('settings', {'llm_provider': provider})
            self.assertEqual(self.service.llm_provider(), 'openai')
            self.assertEqual(self.service.state()['settings']['llm_provider'], 'openai')
            restored = Service(self.tmp.name)
            self.assertEqual(restored.store.get('settings')['llm_provider'], 'openai')

    def test_migration_preserves_reader_preferences_and_historical_reports(self):
        old_report = self.service.store.report()
        old_profile = self.service.store.get('profile')
        old_history = self.service.store.report_summaries()
        # Simulate persisted settings written by the previous release.
        self.service.store.put('settings', {'calendar_view':'month','glossary':False,'llm_provider':'ark'})
        for _ in range(2):
            restored = Service(self.tmp.name)
            self.assertEqual(restored.store.get('settings'), {'calendar_view':'month','glossary':False,'llm_provider':'openai'})
            self.assertEqual(restored.store.report(), old_report)
            self.assertEqual(restored.store.report_summaries(), old_history)
            self.assertEqual(restored.store.get('profile'), old_profile)

    def test_removed_provider_is_rejected_without_changing_settings(self):
        before = self.service.store.get('settings')
        with self.assertRaisesRegex(ValueError, '请选择 OpenAI 或 DeepSeek'):
            self.service.save_settings({'calendar_view':'month','llm_provider':'ark'})
        self.assertEqual(self.service.store.get('settings'), before)
        with patch.object(llm, 'secret') as secret, patch.object(llm, 'request') as network:
            with self.assertRaises(sources.SourceError):
                llm.generate([], provider='ark')
            with self.assertRaises(sources.SourceError):
                llm.generate_batch([], provider='ark')
        secret.assert_not_called()
        network.assert_not_called()

    def test_state_never_reads_retired_key(self):
        with patch.object(sources, 'secret', return_value='') as secret:
            state = self.service.state()
        self.assertEqual(set(state['credentials']), {'openai','deepseek','tushare','sec'})
        self.assertCountEqual([c.args[0] for c in secret.call_args_list],
                              ['OPENAI_API_KEY', 'DEEPSEEK_API_KEY', 'TUSHARE_TOKEN', 'SEC_CONTACT'])

    def test_missing_deepseek_key_never_calls_network(self):
        with patch.object(llm, 'secret', return_value=''), patch.object(llm, 'request') as network:
            with self.assertRaisesRegex(sources.SourceError, '未配置 DeepSeek'):
                llm.generate([], provider="deepseek")
        network.assert_not_called()

    def test_canonical_model_payload_and_structured_output(self):
        event = {**SEED[0], 'matches': core.relevance(SEED[0], portfolio.baseline()['assets'])[1]}
        event['holding'] = 7654321
        for asset in event['matches']:
            asset.update(holding=7654321, weight=99)
        payloads = []
        def response(url, payload, **kwargs):
            self.assertEqual(url, "https://api.deepseek.com/chat/completions")
            self.assertEqual(kwargs["timeout"], 55)
            payloads.append(payload)
            events = json.loads(payload['messages'][1]['content'])['events']
            analyses = [llm.fallback(e) for e in events]
            return json.dumps({'model':'deepseek-flash','usage':{},'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'analyses':analyses},ensure_ascii=False)}}]})
        with patch.object(llm,'secret',return_value='synthetic'), patch.object(llm,'request',side_effect=response), patch('pathlib.Path.write_text'):
            results, run = llm.generate_batch([event], provider="deepseek")
        self.assertEqual(payloads[0]['model'], 'deepseek-flash')
        self.assertEqual(payloads[0]['thinking'], {'type':'disabled'})
        self.assertEqual(payloads[0]['response_format'], {'type':'json_object'})
        self.assertEqual(set(results), {event['id']})
        self.assertEqual(run['pricing_checked'], '2026-10-19')
        sent = json.dumps(payloads,ensure_ascii=False)
        for private in ['holding','weight','7654321']:
            self.assertNotIn(private,sent)
