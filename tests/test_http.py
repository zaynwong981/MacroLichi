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
        self.assertEqual(json.loads(self.fetch("/api/state")[1])["settings"], settings)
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


if __name__ == "__main__":
    unittest.main()
