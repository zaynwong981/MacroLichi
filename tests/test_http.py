import json, tempfile, threading, unittest, urllib.request, urllib.error
from http.server import ThreadingHTTPServer
from server import handler_for
from macro.service import Service


class LocalHTTP(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = Service(self.tmp.name)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), lambda *a: None)
        self.port = self.server.server_port
        self.server.RequestHandlerClass = handler_for(self.service, self.port)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.url = "http://127.0.0.1:" + str(self.port)

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.tmp.cleanup()

    def fetch(self, path, body=None, headers=None):
        h = {"Content-Type": "application/json"}
        h.update(headers or {})
        req = urllib.request.Request(
            self.url + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers=h,
        )
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                req, timeout=3
            ) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as r:
            return r.code, r.read(), dict(r.headers)

    def test_private_files_and_csrf(self):
        for path in [
            "/.env.local",
            "/data/macro.sqlite3",
            "/../.env.local",
            "/server.py",
        ]:
            self.assertEqual(self.fetch(path)[0], 404)
        self.assertEqual(
            self.fetch("/api/state", headers={"Host": "evil.example"})[0], 403
        )
        self.assertEqual(
            self.fetch("/api/state", headers={"Origin": "https://evil.example"})[0], 403
        )
        self.assertEqual(self.fetch("/api/generate", {})[0], 403)

    def test_housing_routes_privacy_and_validation(self):
        state=json.loads(self.fetch('/api/state')[1])
        token={'X-Macro-Token':state['csrf']}
        self.assertEqual(self.fetch('/housing.js')[0],200)
        self.assertEqual(self.fetch('/api/housing?city=%E6%B7%B1%E5%9C%B3')[0],200)
        self.assertEqual(self.fetch('/api/housing?city=INVALID')[0],400)
        status,body,_=self.fetch('/api/housing/archive')
        self.assertEqual(status,200)
        self.assertEqual(json.loads(body)['history'],[])
        self.assertEqual(self.fetch('/api/housing/archive?city=INVALID')[0],400)
        for route in ['profile','scenario','collect']:
            self.assertEqual(self.fetch('/api/housing/'+route,{})[0],403)
        self.assertEqual(self.fetch('/api/housing/profile',{'cities':[{}]},token)[0],400)
        status,body,_=self.fetch('/api/housing/profile',{'cities':['深圳','广州'],'properties':[]},token)
        self.assertEqual(status,200)
        self.assertEqual(json.loads(body)['report']['housing']['profile']['cities'],['深圳','广州'])
        status,body,_=self.fetch('/api/housing/scenario',{'balance':12000,'months':12,'rate':0,'delta_bp':0},token)
        self.assertEqual(status,200);self.assertEqual(json.loads(body)['current']['first'],1000)
        self.assertEqual(self.fetch('/api/housing/scenario',{'balance':10,'months':0,'rate':2},token)[0],400)

    def test_mutation_and_export(self):
        status, b, h = self.fetch("/api/state")
        self.assertEqual(status, 200)
        state = json.loads(b)
        self.assertIn("frame-ancestors", h["Content-Security-Policy"])
        report = state["report"]
        csrf = {"X-Macro-Token": state["csrf"]}
        body = {
            "event_id": report["events"][0]["id"],
            "text": "UI integration test watch",
        }
        self.assertEqual(self.fetch("/api/watch", body, csrf)[0], 200)
        self.assertEqual(len(self.service.store.watches()), 1)
        status, b, h = self.fetch("/api/export?id=" + report["id"])
        self.assertEqual(status, 200)
        self.assertIn("Markdown".lower(), h["Content-Type"])
        self.assertIn("宏观事件周报", b.decode())
        self.assertEqual(self.fetch("/api/profile", {"assets": []}, csrf)[0], 400)
        self.assertEqual(self.fetch("/api/report?id=missing")[0], 404)

    def test_calendar_settings_and_brand_assets(self):
        state = json.loads(self.fetch("/api/state")[1])
        token = {"X-Macro-Token": state["csrf"]}
        settings = {"calendar_view": "month", "glossary": False}
        self.assertEqual(self.fetch("/api/settings", settings)[0], 403)
        self.assertEqual(self.fetch("/api/settings", settings, token)[0], 200)
        self.assertEqual(json.loads(self.fetch("/api/state")[1])["settings"], {**settings, "llm_provider":"ark"})
        path = (
            "/api/calendar?report_id="
            + state["report"]["id"]
            + "&start=2026-09-01&end=2026-09-30"
        )
        status, body, _ = self.fetch(path)
        self.assertEqual(status, 200)
        self.assertGreater(len(json.loads(body)["events"]), 0)
        self.assertEqual(self.fetch("/api/calendar?start=bad")[0], 400)
        self.assertEqual(
            self.fetch(path, headers={"Origin": "https://evil.example"})[0], 403
        )
        self.assertEqual(self.fetch("/logo.png")[2]["Content-Type"], "image/png")
        self.assertEqual(self.fetch("/display.js")[0], 200)

    def test_read_only_catalog_routes(self):
        self.assertEqual(self.fetch('/catalog.js')[0],200)
        for path in ['/api/catalog','/api/catalog/records?kind=prices','/api/catalog/records?kind=fx']:
            self.assertEqual(self.fetch(path)[0],200)
            self.assertEqual(self.fetch(path,headers={'Origin':'https://evil.example'})[0],403)
        for path in ['/api/catalog/records?kind=raw','/api/catalog/records?page=no','/api/catalog/event?id=missing']:
            self.assertEqual(self.fetch(path)[0],400)

    def test_v040_profile_save_refreshes_active_report(self):
        state=json.loads(self.fetch('/api/state')[1])
        original=state['report']
        profile=state['profile']
        profile.update(selection_mode='US',refresh_report=True,simplified=True)
        code,body,_=self.fetch('/api/profile',profile,{'X-Macro-Token':state['csrf']})
        self.assertEqual(code,200)
        self.assertEqual(len(json.loads(body)['assets']),15)
        current=json.loads(self.fetch('/api/state')[1])
        self.assertEqual(len(current['report']['profile']['assets']),9)
        self.assertTrue(all(a['market']=='US' for a in current['report']['profile']['assets']))
        self.assertEqual(self.service.store.report(original['id'])['profile'],original['profile'])

    def test_custom_save_returns_the_matching_report(self):
        state = json.loads(self.fetch('/api/state')[1])
        original = self.service.store.report()
        p = state['profile']
        p.update(selection_mode='custom', selected_ids=['00700.HK','AAPL'],
                 simplified=True, refresh_report=True, include_report=True)
        code, body, _ = self.fetch('/api/profile', p, {'X-Macro-Token':state['csrf']})
        self.assertEqual(code, 200)
        saved = json.loads(body)
        self.assertEqual(len(saved['profile']['assets']), 15)
        self.assertEqual([a['id'] for a in saved['report']['profile']['assets']], ['00700.HK','AAPL'])
        self.assertEqual(saved['report']['id'], self.service.store.report()['id'])
        self.assertEqual(self.service.store.report(original['id']), original)
        self.assertNotIn('include_report', saved['profile'])

    def test_job_poll_does_not_load_reports(self):
        from unittest.mock import patch
        with patch.object(self.service, 'state', side_effect=AssertionError('heavy state read')):
            code, body, _ = self.fetch('/api/job')
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)['status'], 'idle')

    def test_get_failure_returns_recoverable_json(self):
        from unittest.mock import patch
        with patch.object(self.service, 'state', side_effect=RuntimeError('private details')):
            code, body, _ = self.fetch('/api/state')
        self.assertEqual(code, 500)
        self.assertIn('请稍后重试', json.loads(body)['error'])
        self.assertNotIn('private details', body.decode())

    def test_csv_import(self):
        state = json.loads(self.fetch("/api/state")[1])
        csv = "asset_id,date,close,close_at,available_at,currency,adjustment,source_url\nBABA,2026-09-08,100,2026-09-08T16:00:00-04:00,2026-09-09T00:00:00+00:00,USD,adjusted,https://example.com/prices\n"
        self.assertEqual(
            self.fetch(
                "/api/import",
                {"type": "prices", "csv": csv},
                {"X-Macro-Token": state["csrf"]},
            )[0],
            200,
        )
        self.assertEqual(len(self.service.store.prices("BABA")), 1)

    def test_llm_provider_settings_roundtrip(self):
        state = json.loads(self.fetch("/api/state")[1])
        token = {"X-Macro-Token": state["csrf"]}
        self.assertIn("ark", state["credentials"])
        # 旧客户端只传两项设置时仍可保存，且不丢失已有模型选择。
        self.assertEqual(
            self.fetch(
                "/api/settings",
                {"calendar_view": "week", "glossary": True},
                token,
            )[0],
            200,
        )
        self.assertEqual(
            self.fetch(
                "/api/settings",
                {"calendar_view": "week", "glossary": True, "llm_provider": "ark"},
                token,
            )[0],
            200,
        )
        settings = json.loads(self.fetch("/api/state")[1])["settings"]
        self.assertEqual(settings["llm_provider"], "ark")
        self.assertEqual(
            self.fetch(
                "/api/settings",
                {"calendar_view": "day", "glossary": True},
                token,
            )[0],
            200,
        )
        self.assertEqual(
            json.loads(self.fetch("/api/state")[1])["settings"]["llm_provider"],
            "ark",
        )
        self.assertEqual(
            self.fetch(
                "/api/settings",
                {"calendar_view": "week", "glossary": True, "llm_provider": "bad"},
                token,
            )[0],
            400,
        )

    def test_ark_uses_subscription_endpoint_only(self):
        from macro import llm, sources

        url = llm.PROVIDERS["ark"]["url"]
        # 只允许 Agent Plan 订阅端点；标准按量计费端点会产生额外费用。
        self.assertIn("ark.cn-beijing.volces.com/api/plan/", url)
        self.assertNotEqual(url, "https://ark.cn-beijing.volces.com/api/v3/chat/completions")
        self.assertIn("ark.cn-beijing.volces.com", sources.ALLOWED)
        self.assertEqual(llm.PROVIDERS["ark"]["model"], "ark-code-latest")
        self.assertEqual(llm.PROVIDERS["ark"]["key"], "ARK_API_KEY")

    def test_llm_parse_content_tolerates_markdown_fences(self):
        from macro import llm

        self.assertEqual(llm.parse_content('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(llm.parse_content('```\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(llm.parse_content('  {"a": 1} '), {"a": 1})


if __name__ == "__main__":
    unittest.main()
