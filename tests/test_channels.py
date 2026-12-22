"""Source switches are permissions for the next network check, never deletion rules."""
import os
import tempfile
import unittest
from unittest.mock import patch

from macro import broadcast, channels, core, official, portfolio, refresh, sources
from macro.service import Service
from scripts.configure_sec import save

AT = core.dt("2026-12-22T22:36:00+08:00")


class Switches(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = Service(tmp.name)
        self.store = self.s.store
        self.assets = portfolio.baseline()["assets"]
        self.off = dict.fromkeys(channels.OPTIONS, False)
        mock = patch.object(sources,"secret",side_effect=lambda k:"research@example.org" if k=="SEC_CONTACT" else "sample")
        self.secret = mock.start()
        self.addCleanup(mock.stop)
        self.env = patch.dict(os.environ, {"MACROLICHI_OFFLINE_DEMO":"0","MACROLICHI_FREE_SOURCES":"0"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def due(self, force=True):
        return refresh.due(self.store, self.assets, AT, force)

    def test_all_switches_declared_public_options_off_and_legacy_domestic_on(self):
        opts = self.s.state()["source_options"]
        self.assertEqual(len(opts), 30)
        self.assertEqual(set(o["id"] for o in opts), set(channels.OPTIONS))
        self.assertFalse(channels.US_OPT_IN.intersection(self.due()))
        self.assertIn(broadcast.CHANNEL, self.due())
        self.assertIn("国家统计局日历", self.due())
        self.assertNotIn("research@example.org", str(self.s.state()))
        self.assertEqual(set(self.due()) - set(channels.OPTIONS),
                         {"行情 "+a["id"] for a in self.assets})

    def test_every_source_can_run_on_its_own_and_persist_across_restart(self):
        for name in channels.OPTIONS:
            with self.subTest(channel=name):
                self.s.save_sources({**self.off, name:True})
                plan = self.due()
                if name in (channels.HK, channels.HK_PUBLIC, channels.US, channels.A):
                    expected = "A" if name == channels.A else "US" if name == channels.US else "HK"
                    self.assertEqual(set(plan), {"行情 "+a["id"] for a in self.assets if a["market"]==expected})
                else:
                    self.assertEqual(plan, [name])
        self.s.save_sources({**self.off, official.FED:True})
        self.assertEqual(channels.preferences(Service(self.store.path.parent.parent).store), {**self.off, official.FED:True})

    def test_disabling_all_does_not_change_saved_material_or_allow_manual_refresh(self):
        current = self.store.report()
        self.store.put("source_status", [{"name":"央行公告", "status":"ok","checked_at":core.now()}])
        self.s.save_sources(self.off)
        self.assertEqual(self.due(False), [])
        self.assertEqual(self.due(True), [])
        with self.assertRaisesRegex(ValueError,"已关闭"):
            self.s.collect_housing({})
        self.assertEqual(self.store.report(),current)
        self.assertEqual(self.store.get("source_status")[0]["name"], "央行公告")
        self.assertEqual(self.s.start({"automatic":True})["status"],"idle")
        with patch.object(sources,"request",side_effect=AssertionError) as req:
            refresh.collect(self.store,self.assets, list(channels.OPTIONS))
            req.assert_not_called()

    def test_no_credentials_or_invalid_preferences(self):
        with patch.object(sources, "secret", return_value=""):
            for value in (None, [], {"unknown":True}, {"央行公告":1}, {official.SEC:True}):
                with self.assertRaises(ValueError):
                    self.s.save_sources(value)
            self.assertFalse(channels.PAID.intersection(self.due()))
            self.assertFalse(any("行情 "+a["id"] in self.due() for a in self.assets if a["market"]=="A"))
        self.assertIsNone(self.store.get("source_preferences"))
        self.store.put("demo_mode", True)
        with self.assertRaises(ValueError):
            self.s.save_sources({official.FED:True})

    def test_hong_kong_and_calendar_fallback_cannot_bypass_off_switch(self):
        hk = dict(id="00700.HK", market="HK", currency="HKD")
        with patch.object(sources,"nyfed_events") as ny, patch.object(sources,"bls_primary",
                side_effect=sources.SourceError("HTTP 403")), patch.object(sources,"_HK_RETRY_AFTER", 0), \
                patch.object(sources,"tus",side_effect=sources.SourceError("not available")) as tus, \
                patch.object(sources,"yahoo_prices",return_value=[]) as yahoo:
            result = sources.collect([hk], include_corpus=False, enabled={"BLS 日历", channels.HK})
            self.assertTrue(all(r["status"]=="error" for r in result[3]))
            ny.assert_not_called()
            yahoo.assert_not_called()
            tus.assert_called_once()
            sources.collect([hk],include_corpus=False,enabled={channels.NYFED,channels.HK_PUBLIC})
            ny.assert_called_once()
            yahoo.assert_called_once()
            tus.assert_called_once()

    def test_only_selected_housing_document_is_requested(self):
        self.s.save_sources({**self.off, "中国货币网 LPR":True})
        with patch("macro.housing_collect.collect") as house, patch.object(sources, "request",
                side_effect=sources.SourceError("offline")) as req:
            _,_,items=refresh.collect(self.store,[],self.due())
            house.assert_not_called()
            req.assert_called_once()
            self.assertIn("chinamoney.com.cn",req.call_args.args[0])
            self.assertEqual([x["name"] for x in items], ["中国货币网 LPR"])

    def test_free_mode_permanently_blocks_tushare_for_this_process(self):
        with patch.dict(os.environ, {"MACROLICHI_FREE_SOURCES":"1", "TUSHARE_TOKEN":"synthetic"}), \
                patch.object(sources, "secret", _REAL_SECRET):
            self.assertEqual(sources.secret("TUSHARE_TOKEN"), "")
            with self.assertRaisesRegex(sources.SourceError,"免费"):
                sources.request("https://api.tushare.pro")
            with patch.object(sources, "secret", side_effect=lambda k: _REAL_SECRET(k) if k=="TUSHARE_TOKEN" else ""):
                self.assertFalse(set(self.due()).intersection(channels.PAID))

    def test_contact_writer_only_changes_one_assignment(self):
        path = self.store.path.parent / "test.env"
        path.write_text("OTHER=keep\nSEC_CONTACT=old@example.org\n",encoding="utf-8")
        save(path,"new@example.org")
        self.assertEqual(path.read_text(encoding="utf-8"),"OTHER=keep\nSEC_CONTACT=new@example.org\n")
        with self.assertRaises(ValueError):
            save(path,"bad\nheader@example.org")
        save(path,"")
        self.assertEqual(path.read_text(encoding="utf-8"),"OTHER=keep\n")


_REAL_SECRET = sources.secret
