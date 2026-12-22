"""Synthetic official-source fixtures, with explicit times and no network."""
import json
import tempfile
import unittest
from datetime import timedelta
from unittest.mock import patch

from macro import channels, core, feed, official, portfolio, refresh, sources
from macro.service import Service

AT = core.dt("2026-09-09T10:32:00-04:00")
FED_URL = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260909a.htm"
RELEASE = "Wed, 9 Sep 2026 14:30:00 GMT"
COMPANY = "0000000421"
CONTACT = "sample@example.org"


def rss(url=FED_URL, timestamp=RELEASE):
    return ("\ufeff<?xml version='1.0'?><rss><channel><item><title>Federal Reserve issues FOMC statement</title>"
            f"<link><![CDATA[{url}]]></link><pubDate>{timestamp}</pubDate></item></channel></rss>")


def series():
    def row(year, month, value, p=False):
        return dict(year=str(year), period=f"M{month:02d}", value=value, footnotes=[{"code":"P"}] if p else [{}])
    return dict(status="REQUEST_SUCCEEDED", Results=dict(series=[
        dict(seriesID="CUUR0000SA0", data=[row(2026,8,"102.6"), row(2025,7,"90"), row(2025,8,"100")]),
        dict(seriesID="CES0000000001", data=[row(2026,7,"385"),row(2026,8,"365",True)]),
        dict(seriesID="LNS14000000", data=[row(2026,8,"4.4"),row(2026,13,"99")])
    ]))


def filing():
    return dict(name="Synthetic Software", tickers=["AAPL"], cik=COMPANY,
                filings=dict(recent=dict(
                    form=["10-Q","4","6-K/A"], filingDate=["2026-09-09"]*3,
                    accessionNumber=["0000000421-26-00000"+str(i) for i in range(3)],
                    acceptanceDateTime=["2026-09-09T12:01:00Z","2026-09-09T12:05:00Z","2026-09-09T13:00:00Z"])))


def sample(url, payload=None, headers=None, **opts):
    if url in official.FEEDS:
        return rss()
    if url == FED_URL:
        return ('<main><div class="col-sm-8"><p>Statement for the synthetic release.</p>'
                '<p>Illustrative content for testing only.</p></div></main>')
    if url == official.BLS_API:
        return json.dumps(series())
    if url == official.TICKERS:
        return json.dumps({"0":{"ticker":"AAPL","cik_str":421}})
    if url == "https://data.sec.gov/submissions/CIK"+COMPANY+".json":
        return json.dumps(filing())
    raise AssertionError(url)


class Official(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        clock = patch.object(core,"now",return_value=AT.isoformat())
        self.now = clock.start()
        self.addCleanup(clock.stop)
        sec = patch.object(sources,"secret",side_effect=lambda k:CONTACT if k=="SEC_CONTACT" else "")
        sec.start()
        self.addCleanup(sec.stop)
        network = patch.object(sources,"request",side_effect=sample)
        self.request = network.start()
        self.addCleanup(network.stop)
        self.s = Service(tmp.name)
        self.store = self.s.store
        self.s.save_sources({k:k in official.CHANNELS for k in channels.OPTIONS})
        self.assets = [a for a in portfolio.baseline()["assets"] if a["id"]=="AAPL"]

    def pull(self, *names):
        statuses, _, results = refresh.collect(self.store, self.assets, names)
        self.s.remember_snapshot("source_status",statuses,core.now())
        return results

    def test_fed_valid_dates_and_links_only(self):
        row = official.fed_rows(rss(),AT)[0]
        self.assertEqual(row["date"],"2026-09-09")
        self.assertEqual(core.dt(row["released_at"]),AT-timedelta(minutes=2))
        self.assertEqual(feed.source_type(row), ("官方原文",20))
        for text in (rss("https://other.example/press"), rss(FED_URL+"?q=2"),
                     rss(timestamp="Wed, 9 Sep 2026 14:30:00"), rss(timestamp="not a date"),
                     rss(timestamp="Wed, 9 Sep 2026 14:40:00 GMT"), "<rss/>", "<!DOCTYPE rss>"):
            with self.assertRaises(sources.SourceError):
                official.fed_rows(text,AT)

    def test_deduped_repeated_fed_check_keeps_first_observation_and_full_detail(self):
        first, = self.pull(official.FED)
        self.assertEqual((first["rows"],first["count"]),(1,1))
        self.assertEqual(len(self.request.call_args_list),3)
        report = self.s.build(AT.isoformat(), False)
        self.assertIn("Illustrative",report["events"][0]["quote"])
        self.assertFalse(official.recent(self.store,[],AT-timedelta(seconds=1)))
        self.now.return_value=(AT+timedelta(minutes=5)).isoformat()
        again, = self.pull(official.FED)
        self.assertEqual(again["count"],0)
        self.assertEqual(len(self.request.call_args_list),5)
        self.assertEqual(self.s.state()["official"][0]["known_at"],AT.isoformat())
        self.assertTrue(refresh.unchanged(report, self.s.build(core.now(),False),[again]))

    def test_bls_batch_calendar_base_preliminary_and_missing_month(self):
        status, = self.pull(official.BLS)
        self.assertEqual(status["status"],"ok")
        self.assertEqual(self.request.call_args.kwargs["payload"], {"seriesid": list(official.SERIES)})
        metrics = status["metrics"]
        self.assertEqual([r["display"] for r in metrics],["+2.6","-20","4.4"])
        self.assertTrue(metrics[1]["preliminary"])
        self.assertNotIn("released_at",metrics[0])
        self.assertEqual(self.s.asof_snapshot("source_status",AT-timedelta(seconds=1),[]),[])
        partial = series()
        partial["Results"]["series"][0]["data"].pop()
        self.assertEqual(len(official.bls_metrics(json.dumps(partial))),2)
        self.now.return_value=(AT+timedelta(minutes=9)).isoformat()
        self.request.side_effect=lambda *a,**k:json.dumps(partial)
        result, = self.pull(official.BLS)
        self.assertTrue(result["partial"])
        self.assertTrue(result["metrics"][0]["retained"])
        self.assertEqual(result["metrics"][0]["observed_at"], AT.isoformat())

    def test_failed_bls_preserves_values_and_backoff_even_with_force(self):
        first, = self.pull(official.BLS)
        self.assertNotIn(official.BLS,refresh.due(self.store,[],AT,True))
        self.now.return_value=(AT+timedelta(minutes=6)).isoformat()
        self.request.side_effect=sources.SourceError("HTTP 429")
        failure, = self.pull(official.BLS)
        self.assertEqual(failure["status"],"error")
        self.assertEqual(failure["last_success_at"],first["checked_at"])
        self.assertEqual(failure["metrics"][0]["display"],"+2.6")
        self.assertNotIn(official.BLS, refresh.due(self.store,[],AT+timedelta(hours=6),True))

    def test_daylight_saving_and_quota(self):
        for month, hour in ((1,21),(7,20)):
            at=core.dt(f"2026-{month:02d}-09T{hour}:33:00+08:00")
            plan=refresh.schedule(at,[])
            self.assertEqual(plan[official.BLS].minute,32)
            self.assertEqual(plan[official.BLS].hour,hour)
            self.assertEqual(plan[official.FED].minute,30)
            self.assertEqual(plan[official.SEC].minute,30)
        self.store.put("official_gate:"+official.BLS,{"attempts":[AT.isoformat()]*24})
        self.assertNotIn(official.BLS, refresh.due(self.store,[],AT,True))

    def test_sec_no_contact_no_assets_no_requests(self):
        self.assertNotIn(official.SEC,refresh.due(self.store,[],AT,True))
        with patch.object(sources,"secret",return_value=""):
            self.assertNotIn(official.SEC,refresh.due(self.store,self.assets,AT,True))
            self.assertEqual(self.pull(official.SEC)[0]["status"],"error")
        self.request.assert_not_called()

    def test_sec_declared_agent_exact_mapping_amendment_time_and_no_credential_storage(self):
        with patch("macro.official.time.sleep"):
            result, = self.pull(official.SEC)
        self.assertEqual((result["status"],result["count"]),("ok",2))
        for call in self.request.call_args_list:
            self.assertIn(CONTACT,call.kwargs["headers"]["User-Agent"])
            self.assertIsNone(call.kwargs["payload"])
        rows = official.recent(self.store,self.assets,AT)
        self.assertEqual(len(rows),2)
        self.assertTrue(rows[0]["accepted_at"].endswith("+00:00"))
        self.assertIsNone(rows[0]["released_at"])
        self.assertEqual(official.recent(self.store,[],AT),[])
        self.assertIn("修订",rows[0]["title"])
        self.assertTrue(rows[0]["source_url"].endswith("/421/000000042126000002/0000000421-26-000002-index.htm"))
        report = self.s.build(AT.isoformat(),False,profile=portfolio.baseline())
        filings = [e for e in report["events"] if e.get("sec_tickers")]
        self.assertEqual(len(filings),2)
        self.assertEqual([r["id"] for r in filings[0]["matches"]],["AAPL"])
        self.assertEqual(filings[0]["phase"],"已受理")
        self.assertFalse(filings[0]["market_responses"])
        with self.store.connect() as db:
            self.assertNotIn(CONTACT, "\n".join(db.iterdump()))
        self.now.return_value = (AT+timedelta(minutes=16)).isoformat()
        self.request.reset_mock()
        with patch("macro.official.time.sleep"):
            again, = self.pull(official.SEC)
        self.assertEqual(again["count"],0)
        self.request.assert_called_once()

    def test_bad_filing_rejected_not_inferred(self):
        for mutate in (lambda d:d.update(cik="77"),lambda d:d.update(tickers=["BABA"]),
                       lambda d:d["filings"]["recent"]["form"].pop(),
                       lambda d:d["filings"]["recent"].update(acceptanceDateTime=["2026-09-09"]*3),
                       lambda d:d["filings"]["recent"].update(accessionNumber=["unknown"]*3)):
            d = filing()
            mutate(d)
            with self.assertRaises(sources.SourceError):
                official.sec_rows(json.dumps(d),COMPANY,{"AAPL"},AT)

    def test_denied_sec_retries_only_after_cooldown(self):
        self.request.side_effect=sources.SourceError("HTTP 403")
        self.assertEqual(self.pull(official.SEC)[0]["status"], "error")
        self.request.assert_called_once()
        self.assertNotIn(official.SEC,refresh.due(self.store,self.assets,AT+timedelta(hours=4),True))

    def test_feed_rate_limit_blocks_secondary_feed_and_detail_requests(self):
        self.request.side_effect=sources.SourceError("HTTP 429")
        first, = self.pull(official.FED)
        self.assertEqual(first["status"],"error")
        self.request.assert_called_once()
        self.assertNotIn(official.FED,refresh.due(self.store,[],AT+timedelta(hours=5),True))

    def test_partial_feed_keeps_the_verified_announcement(self):
        self.request.side_effect=[rss(),sources.SourceError("HTTP 403")]
        status, = self.pull(official.FED)
        self.assertEqual(status["count"],1)
        self.assertTrue(status["partial"])
        self.assertEqual(self.request.call_count,2)
        self.assertNotIn(official.FED,refresh.due(self.store,[],AT+timedelta(hours=5),True))
        self.s.save_sources({official.FED:False})
        self.assertEqual(len(self.s.state()["official"]),1)
