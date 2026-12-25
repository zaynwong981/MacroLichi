import json, tempfile, threading, unittest, urllib.request, urllib.error
from server import LocalServer, handler_for, open_server, has_portraits
from macro.service import Service


class LocalHTTP(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = Service(self.tmp.name)
        self.server = LocalServer(("127.0.0.1", 0), lambda *a: None)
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

    def test_default_port_fallback_and_strict_explicit_port(self):
        from unittest.mock import patch
        import errno
        with patch("server.LocalServer",side_effect=[OSError(errno.EADDRINUSE,"busy"),
                                                       OSError(errno.EADDRINUSE,"busy"),self.server]) as bind:
            self.assertIs(open_server(self.service),self.server)
            self.assertEqual([call.args[0][1] for call in bind.call_args_list],[8768,8769,8770])
        with patch("server.LocalServer",side_effect=OSError(errno.EADDRINUSE,"busy")) as bind:
            with self.assertRaises(OSError):
                open_server(self.service,8765)
            bind.assert_called_once()
        with patch("server.LocalServer",side_effect=OSError(errno.EACCES,"denied")) as bind:
            with self.assertRaises(OSError):
                open_server(self.service)
            bind.assert_called_once()
        with open_server(self.service,0) as assigned:
            self.assertGreater(assigned.server_port,0)
            self.assertEqual(assigned.server_address[0],"127.0.0.1")

    def test_active_corpus_routes_do_not_publish_isolated_or_raw_files(self):
        from macro import corpus
        data=self.service.store.path.parent
        for key,items in [("news-sina",[["2026-09-10 15:00:00","测试利率","原文测试",None]]),
                          ("cctv_news",[["20260910","独立资料","仅存档"]])]:
            with corpus.connect(data,key,True) as c:
                rows=dict(fields=corpus.FIELDS[corpus.api_for(key)].split(","),items=items)
                raw=json.dumps(dict(code=0,data=rows)).encode()
                corpus.save_page(c,corpus.location(data,key),key,dict(params={}),raw,rows,
                                 "2026-09-10T09:00:00+00:00",None,None)
        result=json.loads(self.fetch("/api/catalog")[1])
        self.assertEqual([r["key"] for r in result["corpus"]],["news-sina"])
        route="/api/catalog/corpus?source=news-sina&day=2026-09-10"
        rows=json.loads(self.fetch(route)[1])["rows"]
        self.assertEqual(rows[0]["title"],"测试利率")
        self.assertNotIn("content",rows[0])
        detail=json.loads(self.fetch("/api/catalog/article?source=news-sina&id="+rows[0]["id"])[1])
        self.assertEqual(detail["content"],"原文测试")
        self.assertEqual(len(detail["digest"]),64)
        for path in (route.replace("news-sina","cctv_news"),
                     "/api/catalog/article?source=cctv_news&id="+rows[0]["id"],
                     "/api/catalog/article?source=cctv_news&original=1&id="+rows[0]["id"],
                     route.replace("2026-09-10","bad"),route+"&page=0",
                     "/api/catalog/article?source=news-sina&id=xyz"):
            self.assertEqual(self.fetch(path)[0],400,path)
        for path in ("/data/isolated/cctv_news/index.sqlite3","/data/corpus/news-sina/index.sqlite3"):
            self.assertEqual(self.fetch(path)[0],404)

    def test_historical_communications_load_only_the_requested_checked_body(self):
        from macro import corpus
        key = "major_news"
        data = self.service.store.path.parent
        dest = corpus.location(data, key)
        stamp = "2020-08-31 11:52:00"
        first = "".join(str(i) for i in range(2200))
        second = first[:400] + "不同版本" + first[400:]
        rows = dict(fields=corpus.FIELDS[key].split(","),
                    items=[["通讯", body, stamp, "发布机构", None] for body in (first, second)])
        payload = dict(params=dict(start_date=stamp, end_date=stamp))
        raw = json.dumps(dict(code=0, data=rows)).encode()
        with corpus.connect(data, key, True) as c:
            corpus.save_page(c, dest, key, payload, raw, rows, "2026-01-01T00:00:00Z",
                             stamp, corpus.local(stamp)+corpus.SECOND)
            articles = c.execute("SELECT * FROM articles ORDER BY pos").fetchall()
            self.assertEqual([a["body"] for a in articles], [corpus.RAW_BODY]*2)
            self.assertTrue(corpus.verify(c, dest, key=key, all_rows=True)["ok"])
            url = "/api/catalog/article?source=major_news&id="+articles[0]["id"].hex()
            self.assertEqual(json.loads(self.fetch(url)[1])["content"], first)
            source = json.loads(self.fetch(url+"&original=1")[1])
            self.assertEqual(source["source_text"], first)
            self.assertNotIn("items", source)
            with c:
                c.execute("UPDATE articles SET pos=1 WHERE id=?", (articles[0]["id"],))
            self.assertEqual(self.fetch(url)[0], 409)
            self.assertEqual(self.fetch(url+"&original=1")[0], 409)
            self.assertFalse(corpus.verify(c, dest, key=key, all_rows=True)["ok"])
            with c:
                c.execute("UPDATE articles SET pos=0 WHERE id=?", (articles[0]["id"],))
            origin = next((dest/"raw").glob("*/*.json.gz"))
            origin.chmod(0o600)
            origin.write_bytes(b"corrupt")
            status, result, _ = self.fetch(url)
            self.assertEqual(status, 409)
            self.assertNotIn("content", json.loads(result))
            self.assertEqual(self.fetch("/api/catalog/corpus?source=major_news&day=2020-08-31")[0], 200)

    def test_source_preferences_and_cleaned_broadcast_boundary(self):
        from unittest.mock import patch
        from macro import broadcast, channels, sources
        from test_broadcast import save, DAY
        data = self.service.store.path.parent
        save(data)
        broadcast.build(data)
        with patch.object(sources, "secret", return_value=""):
            state=json.loads(self.fetch("/api/state")[1])
            token={"X-Macro-Token":state["csrf"]}
            self.assertEqual(self.fetch("/api/sources",{})[0],403)
            self.assertEqual(self.fetch("/api/sources",{"未知":True},token)[0],400)
            self.assertEqual(self.fetch("/api/sources",{"央行公告":1},token)[0],400)
            self.assertEqual(self.fetch("/api/sources",dict.fromkeys(channels.OPTIONS, False),token)[0],200)
            state=json.loads(self.fetch("/api/state")[1])
            self.assertFalse(any(o["enabled"] for o in state["source_options"]))
            self.assertEqual((state["broadcast"]["story_days"],state["broadcast"]["checked_days"]),(1,1))
            rows=json.loads(self.fetch("/api/catalog/corpus?source=broadcast&day="+DAY)[1])["rows"]
            self.assertEqual(len(rows),4)
            url="/api/catalog/article?source=broadcast&id="+rows[0]["id"]
            record=json.loads(self.fetch(url+"&layout=1")[1])
            self.assertTrue(record["cleaned_only"])
            self.assertNotIn("责任编辑",record["content"])
            self.assertNotIn("layout",record)
            self.assertEqual(self.fetch(url+"&original=1")[0],400)
            self.assertEqual(self.fetch(url.replace("broadcast","cctv_news"))[0],400)
            self.assertEqual(self.fetch("/data/derived/broadcast-1.sqlite3")[0],404)

    def test_foreground_check_and_explicit_refresh_have_separate_semantics(self):
        from unittest.mock import patch
        token={"X-Macro-Token":json.loads(self.fetch("/api/state")[1])["csrf"]}
        self.assertEqual(self.fetch("/api/refresh",{})[0],403)
        self.assertEqual(self.fetch("/api/refresh",{"automatic":1},token)[0],400)
        with patch.object(self.service,"start",return_value={"status":"idle"}) as call:
            self.assertEqual(self.fetch("/api/refresh",{"use_llm":True},token)[0],200)
            call.assert_called_with(dict(automatic=False,force=True,use_llm=False))
            self.assertEqual(self.fetch("/api/refresh",{"automatic":True},token)[0],200)
            call.assert_called_with(dict(automatic=True,force=False,use_llm=False))
            self.assertEqual(self.fetch("/api/generate",{},token)[0],200)
            call.assert_called_with({})
        self.assertEqual(self.fetch("/api/settings",{"auto_refresh":False},token)[0],200)
        self.assertFalse(json.loads(self.fetch("/api/state")[1])["auto_refresh"])

    def test_import_is_repeatable_while_browsing(self):
        from macro import catalog
        from pathlib import Path
        from concurrent.futures import ThreadPoolExecutor
        token={"X-Macro-Token":json.loads(self.fetch("/api/state")[1])["csrf"]}
        events=json.loads((Path(__file__).resolve().parents[1]/"examples/import-events.json").read_text(encoding="utf8"))
        payload={"type":"events","rows":events}
        started=threading.Event()
        def write():
            started.set()
            return self.fetch("/api/import",payload,token)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with catalog.connect(self.service.store) as c:
                c.execute("SELECT count(*) FROM events").fetchone()
                future=pool.submit(write)
                self.assertTrue(started.wait(2))
                import time
                time.sleep(.05)
            self.assertEqual(future.result()[0],200)
        self.assertEqual(self.fetch("/api/import",payload,token)[0],200)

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
        self.assertEqual(json.loads(self.fetch("/api/state")[1])["settings"], {**settings, "llm_provider":"openai"})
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
        mark, icon = self.fetch("/mark.svg"), self.fetch("/icon.svg")
        self.assertEqual(mark[0], 200)
        self.assertEqual(icon[0], 200)
        self.assertEqual(mark[2]["Content-Type"], "image/svg+xml")
        self.assertEqual(icon[2]["Content-Type"], "image/svg+xml")
        self.assertEqual(mark[1], icon[1], "The favicon and full mark use the same approved artwork")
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

    def test_legacy_polling_and_full_state_use_the_same_snapshot(self):
        for pointer in (None, "deleted"):
            with self.service.store.connect() as db:
                db.execute("DELETE FROM kv WHERE key='current_report_id'")
                if pointer:
                    db.execute("INSERT INTO kv VALUES ('current_report_id', ?)", (json.dumps(pointer),))
            state = json.loads(self.fetch("/api/state")[1])
            poll = json.loads(self.fetch("/api/current")[1])
            self.assertTrue(state["report"]["id"])
            self.assertEqual(poll["report_id"], state["report"]["id"])

    def test_job_poll_does_not_load_reports(self):
        from unittest.mock import patch
        current = self.service.store.get("current_report_id")
        self.service.store.put("auto_refresh", False)
        with patch.object(self.service, 'state', side_effect=AssertionError('heavy state read')), \
             patch.object(self.service.store, 'report', side_effect=AssertionError('heavy report read')), \
             patch("macro.refresh.due", side_effect=AssertionError("unexpected source check")):
            code, body, _ = self.fetch('/api/job')
            status, pointer, _ = self.fetch('/api/current')
        self.assertEqual(code, 200)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['status'], 'idle')
        self.assertEqual(json.loads(pointer), dict(report_id=current, job=json.loads(body), auto_refresh=False))
        self.assertEqual(self.fetch('/api/current', headers={'Origin':'https://example.org'})[0], 403)

    def test_handbook_is_offline_and_does_not_embed_the_local_report(self):
        from unittest.mock import patch
        report = self.service.store.report()
        with patch.object(self.service, "state", side_effect=AssertionError("private state")), \
             patch.object(self.service.store, "report", side_effect=AssertionError("private snapshot")):
            for route, contains in [("/guide.html", "资讯推荐算法"), ("/guide.css", ".guide-book"),
                                    ("/guide.js", "function score"), ("/ranking-data.js", "星河电池"),
                                    ("/reader.js", "更多资料")]:
                status, body, _ = self.fetch(route)
                self.assertEqual(status, 200)
                self.assertIn(contains.encode(), body)
                self.assertNotIn(report["id"].encode(), body)
            self.assertEqual(self.fetch("/scripts/ranking_examples.py")[0], 404)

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
        self.assertNotIn("ark", state["credentials"])
        for body in [
            {"calendar_view": "week", "glossary": True, "llm_provider": "openai"},
            {"calendar_view": "month", "glossary": False, "llm_provider": "deepseek"},
            {"calendar_view": "day", "glossary": True},
        ]:
            self.assertEqual(self.fetch("/api/settings", body, token)[0], 200)
            settings = json.loads(self.fetch("/api/state")[1])["settings"]
            self.assertEqual(settings, {"llm_provider": "deepseek", **body})
        before = self.service.store.get("settings")
        for provider in ["ark", "bad"]:
            self.assertEqual(self.fetch("/api/settings", {"llm_provider": provider}, token)[0], 400)
            self.assertEqual(self.service.store.get("settings"), before)

    def test_retired_endpoint_is_blocked_before_network(self):
        from unittest.mock import patch
        from macro import llm, sources

        self.assertEqual(set(llm.PROVIDERS), {"openai", "deepseek"})
        self.assertNotIn("ark.cn-beijing.volces.com", sources.ALLOWED)
        with patch.dict('os.environ', {'MACROLICHI_OFFLINE_DEMO': '0'}), patch('macro.sources.urllib.request.build_opener') as network:
            for path in ["/api/plan/v3/chat/completions", "/api/v3/chat/completions"]:
                with self.assertRaisesRegex(sources.SourceError, "来源地址不在允许列表"):
                    sources.request("https://ark.cn-beijing.volces.com" + path)
        network.assert_not_called()

    def test_llm_parse_content_tolerates_markdown_fences(self):
        from macro import llm

        self.assertEqual(llm.parse_content('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(llm.parse_content('```\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(llm.parse_content('  {"a": 1} '), {"a": 1})

    def test_investment_pages_do_not_expose_direct_prompts_or_anonymous_calls(self):
        from unittest.mock import patch
        state = json.loads(self.fetch("/api/state")[1])
        self.assertEqual(state["models"]["openai"], "gpt-6.3-astra")
        for path in ("/investment.js", "/investment.css"):
            self.assertEqual(self.fetch(path)[0], 200)
        for sheet in "abc":
            status, pixels, headers = self.fetch("/portraits-" + sheet + ".webp")
            if not has_portraits():
                self.assertEqual(status, 404)
                continue
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"], "image/webp")
            self.assertEqual(pixels[:4] + pixels[8:12], b"RIFFWEBP")
        self.assertEqual(self.fetch("/resources/investor_skills.json")[0], 404)
        self.assertEqual(self.fetch("/api/investment/reviews?page=-1")[0], 400)
        self.assertEqual(json.loads(self.fetch("/api/investment/reviews")[1])["items"], [])
        token = {"X-Macro-Token": state["csrf"]}
        with patch("macro.llm.request") as network:
            for url in ("/api/investment", "/api/investment/save", "/api/investment/review"):
                self.assertEqual(self.fetch(url, {"prompt":"not accepted"})[0], 403)
                self.assertEqual(self.fetch(url, {}, dict(token, Origin="https://example.org"))[0], 403)
                self.assertEqual(self.fetch(url, {"prompt":"not accepted"}, token)[0], 400)
            stale = dict(report_id="other", event_id="missing", style="buffett")
            for code, body, _ in (self.fetch("/api/investment/context?report_id=other&event_id=missing"),
                                  self.fetch("/api/investment", stale, token)):
                self.assertEqual(code, 400)
                self.assertEqual(json.loads(body)["code"], "report_changed")
            self.assertNotIn("code", json.loads(self.fetch("/api/investment/context")[1]))
        network.assert_not_called()


if __name__ == "__main__":
    unittest.main()
