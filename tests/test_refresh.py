"""Deterministic slot, failure, concurrency and public-calendar regressions."""
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from unittest.mock import patch

from bs4 import BeautifulSoup

from macro import core, corpus, feed, governance, llm, portfolio, refresh, sources
from macro.service import Service

AT = core.dt("2026-12-16T11:55:00+08:00")
FRESH = "资讯 · 新浪财经快讯"
KEY = "news-sina"


class RefreshTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = Service(tmp.name)
        self.store = self.s.store

    def finish(self):
        deadline = time.monotonic()+4
        while self.s.job["status"]=="running" and time.monotonic()<deadline:
            time.sleep(.01)
        self.assertNotEqual(self.s.job["status"],"running")
        return self.s.job

    def test_release_slots_and_china_midnight(self):
        half_hour = AT.replace(minute=35)
        a = refresh.schedule(half_hour-timedelta(seconds=1), [])
        b = refresh.schedule(half_hour, [])
        self.assertEqual(b[FRESH], half_hour)
        self.assertEqual(a[FRESH], half_hour-timedelta(minutes=30))
        self.assertEqual(refresh.schedule(AT, [])[FRESH], half_hour)
        self.assertEqual(refresh.schedule(AT.replace(hour=12,minute=5), [])[FRESH],
                         half_hour+timedelta(minutes=30))
        self.assertEqual(b["资讯 · 国家政策法规库"].strftime("%H:%M"),"08:55")
        late=refresh.schedule(AT.replace(hour=22,minute=40), [])
        self.assertEqual(late["资讯 · 长篇通讯"].strftime("%H:%M"),"22:35")
        midnight=refresh.schedule(AT.replace(hour=0,minute=0), [])
        self.assertEqual(midnight[FRESH].isoformat(),"2026-12-15T23:35:00+08:00")
        self.assertEqual(len(set(b)&set(refresh.INFORMATION)),11)
        self.assertNotIn(corpus.BROADCAST,refresh.INFORMATION.values())

    def test_slot_crossed_during_fetch_with_longer_denial_cooldown(self):
        def due(status="ok",elapsed=5,detail=""):
            self.store.put("source_status",[dict(name=FRESH,status=status,detail=detail,
                checked_at=(AT+timedelta(seconds=1)).isoformat(),slot=(AT-timedelta(hours=1)).isoformat())])
            return refresh.due(self.store,[],AT+timedelta(minutes=elapsed))
        with patch.object(sources,"secret",return_value="example"),patch.dict("os.environ",{"MACROLICHI_OFFLINE_DEMO":"0"}):
            self.assertIn(FRESH,due())
            self.assertNotIn(FRESH,due("error"))
            self.assertIn(FRESH,due("error",25))
            self.assertNotIn(FRESH,due("error",25,"无权限"))
            self.assertIn(FRESH,due("error",1500,"HTTP 403"))
        with patch.object(sources,"secret",return_value=""):
            self.assertNotIn(FRESH,refresh.due(self.store,[],AT,True))

    def test_gap_when_computer_was_closed_latest_first(self):
        data=self.store.path.parent
        end=corpus.local(AT)
        calls=[]
        def empty(key,start,stop,*args,**kwargs):
            calls.append((start,stop))
            fields=corpus.FIELDS["news"]
            payload=dict(params=dict(src="sina",start_date=corpus.stamp(start),end_date=corpus.stamp(stop-corpus.SECOND)))
            data=dict(fields=fields.split(","),items=[],has_more=False)
            return payload,json.dumps(dict(code=0,data=data)).encode(),data
        with patch.object(corpus,"request_page",side_effect=empty), patch.object(corpus,"DISK_RESERVE",0):
            refresh.update_channel(data,KEY,end-timedelta(days=8),lambda:None)
            calls.clear()
            result=refresh.update_channel(data,KEY,end,lambda:None)
            self.assertEqual(calls[0],(end-timedelta(days=1),end))
            self.assertEqual(result["pending_intervals"],1)
            result=refresh.update_channel(data,KEY,end,lambda:None)
            self.assertEqual(result["pending_intervals"],0)
        with corpus.connect(data,KEY) as c:
            self.assertEqual(list(corpus.missing(c,end-timedelta(days=10),end)),[])

    def test_concurrent_backfill_preserves_committed_news_and_partial_counts(self):
        end = corpus.local(AT)
        data = self.store.path.parent
        published = corpus.stamp(end-corpus.SECOND)
        old = end-timedelta(days=8)

        def request(key, start, stop, *args, **kwargs):
            if old < stop < end-timedelta(days=2):
                raise sqlite3.OperationalError("database is locked")
            when = corpus.stamp(stop-corpus.SECOND)
            count = 1 if stop == end else 2 if stop == end-timedelta(days=2) else 0
            response = dict(fields=corpus.FIELDS["major_news"].split(","), has_more=False,
                            items=[[f"测试 {i}", "已入库的通讯", when, "测试社", None] for i in range(count)])
            params = dict(start_date=corpus.stamp(start), end_date=when)
            return dict(params=params), json.dumps(dict(code=0, data=response)).encode(), response

        with patch.object(corpus, "request_page", side_effect=request), patch.object(corpus, "DISK_RESERVE", 0):
            refresh.update_channel(data, "major_news", old, lambda: None)
            result = refresh.update_channel(data, "major_news", end, lambda: None)
        self.assertEqual((result["status"], result["count"], result["latest"]), ("ok", 1, published))
        self.assertEqual(result["backfilled"], 2)
        self.assertIn("下次检查", result["backfill_warning"])
        self.assertIn("新增 1 条", result["detail"])
        with corpus.connect(data, "major_news") as c:
            self.assertEqual(corpus.summary(c)["articles"], 3)
            self.assertEqual(list(corpus.missing(c, old, end)), [(old, end-timedelta(days=3))])

    def test_only_temporary_lock_on_optional_catchup_downgrades_to_warning(self):
        delta = dict(articles=3, raw_rows=5, rejected=1)
        for effects in ([sqlite3.OperationalError("database is locked")],
                        [delta, sqlite3.OperationalError("disk I/O error")],
                        [delta, sqlite3.DatabaseError("database disk image is malformed")]):
            with self.subTest(effects=effects), patch.object(sources, "secret", return_value="fixture"), \
                    patch.object(corpus, "pull", side_effect=effects):
                statuses, _, results = refresh.collect(self.store, [], [FRESH])
                self.assertEqual(results[0]["status"], "error")
                self.assertIn("暂不可读", statuses[0]["detail"])
        busy = sqlite3.OperationalError("unknown")
        busy.sqlite_errorcode = 517
        self.assertTrue(refresh.is_busy(busy))
        self.assertTrue(refresh.is_busy(sqlite3.OperationalError("database table is locked: pages")))
        with patch.object(corpus, "pull", side_effect=[delta, corpus.ArchiveError("网络超时")]):
            result = refresh.update_channel(self.store.path.parent, KEY, corpus.local(AT), lambda: None)
        self.assertEqual((result["count"], result["backfill_warning"]), (3, "网络超时"))

    def test_current_and_last_good_observations_are_distinct(self):
        old=[dict(name="A",status="ok",checked_at="2026-12-14T06:00:00Z",latest="2026-12-14"),
             dict(name="B",status="empty",checked_at="2026-12-14T06:00:00Z")]
        new=[dict(name="A",status="error",checked_at="2026-12-15T06:00:00Z")]
        combined=refresh.combine(old,new,["A","B"])
        self.assertEqual(combined[1],old[1])
        self.assertEqual(combined[0]["last_success_at"],old[0]["checked_at"])
        self.assertEqual(combined[0]["latest"],old[0]["latest"])
        self.assertEqual(combined[0]["status"],"error")

    def test_public_worker_only_receives_security_identifiers(self):
        asset=dict(portfolio.baseline()["assets"][0],weight=25,holding=54321)
        name="行情 "+asset["id"]
        status=dict(name=name,status="empty",count=0,checked_at=core.now())
        with patch.object(sources, "secret", return_value="fixture"), \
                patch.object(sources,"collect",return_value=([],[],None,[status])) as collect:
            refresh.collect(self.store,[asset],[name])
        public_assets=collect.call_args.args[0]
        self.assertEqual(set(public_assets[0]),{"id","market","currency"})
        self.assertFalse(collect.call_args.kwargs["include_corpus"])

    def test_replay_respects_cutoff_never_changes_active_report(self):
        previous=self.store.report()
        with patch.object(llm,"generate") as model,patch.object(refresh,"collect") as collect:
            self.s.start(dict(cutoff="2026-08-01T12:00:00+08:00",use_llm=True))
            job=self.finish()
        self.assertEqual(job["status"],"done")
        self.assertNotEqual(previous["id"],job["report_id"])
        self.assertEqual(self.store.report(),previous)
        model.assert_not_called()
        collect.assert_not_called()

    def test_failed_automatic_refresh_keeps_snapshot_and_does_not_use_model(self):
        previous=self.store.report()
        error=dict(status="error",name=FRESH,detail="模拟中断",checked_at=core.now(),count=0)
        with patch.object(refresh,"due",return_value=[FRESH]), \
             patch.object(refresh,"collect",return_value=([error],None,[error])),patch.object(llm,"generate") as generate:
            self.s.start(dict(automatic=True,use_llm=True))
            self.assertEqual(self.finish()["status"],"error")
        generate.assert_not_called()
        self.assertEqual(self.store.report(),previous)
        self.assertEqual(self.store.get("source_status")[0]["status"],"error")

    def test_slow_network_does_not_undo_new_portfolio_and_only_one_job_runs(self):
        entered, continued = threading.Event(),threading.Event()
        def slow(*args):
            entered.set()
            continued.wait(3)
            return [],None,[]
        with patch.object(refresh,"due",return_value=[FRESH]),patch.object(refresh,"collect",side_effect=slow), \
             patch.object(llm,"generate") as model:
            self.s.start(dict(automatic=True))
            self.assertTrue(entered.wait(2))
            try:
                with self.assertRaises(ValueError):
                    self.s.start(dict(force=True))
                self.s.save_profile(dict(self.store.get("profile"),selection_mode="cash",refresh_report=True))
            finally:
                continued.set()
            self.assertEqual(self.finish()["status"],"done")
        self.assertEqual(self.store.report()["profile"]["selection_mode"],"cash")
        model.assert_not_called()

    def test_observation_history_keeps_legacy_and_more_than_180_checks(self):
        start = AT - timedelta(days=30)
        first = dict(fetched_at=start.isoformat(), value="early")
        old = [dict(at=start.isoformat(), value=first)]
        self.store.put("fx_history", old)
        self.assertIsNone(self.s.asof_snapshot("fx", start-corpus.SECOND))
        self.assertEqual(self.s.asof_snapshot("fx", start), first)
        for i in range(190):
            at = start + timedelta(minutes=30*(i+1))
            self.s.remember_snapshot("fx", dict(fetched_at=at.isoformat(), value=i), at.isoformat())
        self.assertEqual(self.store.get("fx_history"), old)
        self.assertEqual(self.s.asof_snapshot("fx", start), first)
        self.assertEqual(self.s.asof_snapshot("fx", start+timedelta(minutes=30))["value"], 0)
        self.s.remember_snapshot("fx", dict(value="late import"), (start+corpus.SECOND).isoformat())
        self.assertEqual(self.store.get("fx")["value"], 189)
        self.assertEqual(self.s.asof_snapshot("fx", (start+corpus.SECOND).astimezone(core.UTC))["value"],
                         "late import")
        self.assertIsNone(self.s.asof_snapshot("fx", start-corpus.SECOND))

    def test_empty_automatic_poll_keeps_analysis_but_records_the_check(self):
        original = self.s.build(core.now(), False)
        enriched = dict(original, mode="测试解读", run=dict(validated_events=1), id="saved-reading")
        self.store.save_report(enriched)
        row = dict(name=FRESH, status="empty", count=0, checked_at=core.now())
        with patch.object(refresh, "due", return_value=[FRESH]), \
             patch.object(refresh, "collect", return_value=([row], None, [row])), \
             patch.object(llm, "generate") as llm_call:
            self.s.start(dict(automatic=True))
            job = self.finish()
        self.assertEqual(job["status"], "done")
        self.assertTrue(job.get("unchanged"))
        self.assertEqual(self.store.report()["id"], enriched["id"])
        self.assertEqual(self.store.get("source_status"), [row])
        llm_call.assert_not_called()
        changed = dict(enriched, events=[dict(id="new", version="new")])
        self.assertFalse(refresh.unchanged(enriched, changed, [row]))
        verified = dict(changed, events=[dict(changed["events"][0], lpr_check={"digest":"example"})])
        self.assertFalse(refresh.unchanged(changed, verified, [row]))
        self.assertFalse(refresh.unchanged(enriched, enriched, [dict(row, count=1)]))
        self.assertFalse(refresh.unchanged(enriched, enriched, [dict(row, status="error")]))
        self.assertFalse(refresh.unchanged(enriched, enriched, [dict(row, name="央行公告")]))
        self.assertFalse(refresh.unchanged(dict(enriched, sources=[dict(row,status="error")]), enriched, [row]))
        warning = dict(row, backfill_warning="待补查")
        self.assertFalse(refresh.unchanged(enriched, enriched, [warning]))
        self.assertFalse(refresh.unchanged(dict(enriched, sources=[warning]), enriched, [row]))
        unrelated = dict(enriched, sources=[dict(row,name="BLS 日历",status="error")])
        self.assertTrue(refresh.unchanged(unrelated, unrelated, [row]))

    def test_disable_background_and_automatic_history_grouping(self):
        self.s.save_settings(dict(auto_refresh=False))
        self.assertEqual(self.s.start(dict(automatic=True))["status"],"idle")
        with self.assertRaises(ValueError):
            self.s.save_settings(dict(auto_refresh=1))
        previous=self.store.report()
        for i in ("one","two"):
            self.store.save_report(dict(previous,id=i),automatic=True)
        ids=[item["id"] for item in self.store.report_summaries()]
        self.assertIn("two",ids)
        self.assertIn(previous["id"],ids)
        self.assertNotIn("one",ids)
        self.assertEqual(self.store.report("one")["id"],"one")

    def test_first_observed_is_not_a_factual_revision(self):
        e = dict(self.store.report()["events"][0],id="artificial-event")
        self.store.upsert_events([dict(e,first_observed_at=AT.isoformat()),
                                  dict(e,first_observed_at=(AT+timedelta(minutes=2)).isoformat())])
        self.assertEqual(len(self.store.events(event_id=e["id"])[e["id"]]),1)
        self.assertEqual(governance.calendar_summary(dict(title="2026-11 · 70城",quote="公报")),"2026-11 · 70城")

    def test_single_provider_error_is_reported_without_accessing_stale_results(self):
        with patch.object(sources,"bls_events",side_effect=sources.SourceError("HTTP 403")):
            rows,prices,fx,statuses=sources.collect([],names=["BLS 日历"],include_corpus=False)
        self.assertEqual(statuses[0]["status"],"error")
        self.assertNotIn("alternate",statuses[0])

    def test_empty_last_close_not_reported_as_latest_available(self):
        series = dict(meta={"exchangeTimezoneName":"America/New_York"},
                      indicators={"adjclose":[{"adjclose":[10,None]}]},
                      timestamp=[int(core.dt(f"2026-01-{d}T09:30:00-05:00").timestamp()) for d in ("05","06")])
        payload=json.dumps(dict(chart={"result":[series]}))
        with patch.object(sources,"request",return_value=payload),patch.object(sources,"now",return_value="2026-01-07T22:00:00+00:00"):
            _,prices,_,statuses=sources.collect([dict(id="TEST",currency="USD",market="US")],names=["行情 TEST"])
        self.assertEqual([r["date"] for r in prices],["2026-01-05"])
        self.assertEqual(statuses[0]["pending_close"],"2026-01-06")
        self.assertEqual(statuses[0]["latest"],"2026-01-05")


    def test_release_review_looks_beyond_duplicate_headlines(self):
        from scripts.evaluate_feed import review_daily_releases
        def row(title, day="2026-12-01"):
            return dict(title=title, date=day, kind="news")
        rows = [row("LPR下调"), row("当月贷款市场报价利率公布"), row("人民币兑美元中间价下调"),
                row("人民币对美元汇率中间价报7.20"), row("离岸人民币兑美元短线上行")]
        self.assertEqual(review_daily_releases(rows), 2)
        self.assertEqual(review_daily_releases([rows[0], row("LPR公布","2026-11-22"), *rows[3:]]), 0)

    def test_offline_benchmark_does_not_read_or_replace_a_user_portfolio(self):
        import sqlite3
        from macro.store import Store
        from scripts.evaluate_feed import measure
        read=Store(self.store.path.parent.parent,read_only=True)
        with self.assertRaises(sqlite3.OperationalError):
            read.put("read-only-probe",{})
        before=self.store.report()["id"]
        with patch.object(read,"get",side_effect=AssertionError("unexpected personal data")), \
             patch.object(sources,"request",side_effect=AssertionError("unexpected network")):
            probe=measure(read,core.dt(self.store.report()["cutoff"]),2)
        self.assertEqual(len(probe["results"]),8)
        self.assertTrue(all(r["stable_top_ten"] for r in probe["results"]))
        self.assertNotIn("quote",json.dumps(probe))
        self.assertEqual(before,self.store.report()["id"])

    def test_broadcast_and_derived_import_metadata_cannot_enter_the_feed(self):
        from macro.sample import SEED
        old=SEED[0]
        for fields in [dict(source_name="新闻联播文字稿"),dict(source_name="TUSHARE · CCTV_NEWS"),
                       dict(id="cctv_news-old"),dict(corpus={"key":"cctv_news"})]:
            with self.assertRaisesRegex(ValueError,"独立归档"):
                self.s.import_data(dict(type="events",rows=[dict(old,**fields)]))
        event=dict(old,id="legitimate",corpus=dict(key="news-sina"),quote="正文提到新闻联播",
                   _matches=[1],repo_changes=[2],lpr_check={"source_name":"自行声明"})
        self.s.import_data(dict(type="events",rows=[event]))
        saved=self.store.events(event_id="legitimate")["legitimate"][0]
        self.assertFalse(set(saved).intersection(("corpus","_matches","repo_changes","lpr_check")))


class CalendarTests(unittest.TestCase):
    def test_official_repo_date_only_never_invents_midnight(self):
        entry=dict(url="https://www.pbc.gov.cn/entry",list_date="2026-11-09")
        page=BeautifulSoup('<article>央行开展了10亿元7天期逆回购操作。</article>',"html.parser")
        with patch.object(sources,"soup",return_value=page), patch.object(sources,"now",return_value=AT.isoformat()):
            e=sources.pboc_detail_event(entry)
        self.assertIsNone(e["released_at"])
        self.assertEqual(e["precision"],"date")
        self.assertEqual(core.phase(e,AT),"已公布")

    def test_official_repo_catchup_includes_next_page_once(self):
        latest=[dict(url="1",list_date="2026-12-15"),dict(url="2",list_date="2026-12-14")]
        prior=[latest[1],dict(url="3",list_date="2026-12-13"),dict(url="4",list_date="2026-12-12")]
        with patch.object(sources,"pboc_page_entries",side_effect=[(latest,30),(prior,30)]) as pages, \
             patch.object(sources,"pboc_detail_event",side_effect=lambda row:row["url"]):
            self.assertEqual(sources.pboc_events("2026-12-13"),["1","2","3"])
            self.assertEqual(pages.call_count,2)

    @staticmethod
    def ny_page(month,link="",day="02",time_value="08:30"):
        return f"""<div>All Eastern Time</div><table><tr><td class="ts-data-table-head">{month} 2026</td></tr>
          <tr><td><div>{day}<span class="ts-accordion-content">
          <a href="https://www.bls.gov/x">Employment Situation</a>({time_value})
          <a href="https://example.com/fake">Consumer Price Index</a>(12:00)
          </span></div></td></tr></table><a href="{link}">NEXT MONTH</a>"""

    def test_nyfed_resolves_stale_landing_time_and_source(self):
        link="/research/calendars/i-dec26.html"
        with patch.object(sources,"now",return_value=AT.isoformat()), \
             patch.object(sources,"request",side_effect=[sources.SourceError("HTTP 403"),
                self.ny_page("November",link),self.ny_page("December")]):
            events=sources.bls_events()
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]["scheduled_at"],"2026-12-02T08:30:00-05:00")
        self.assertEqual(events[0]["source_url"],"https://www.newyorkfed.org"+link)
        self.assertEqual(events[0]["source_name"],"纽约联储经济日历")
        self.assertEqual(feed.source_type(events[0])[1],17)

    def test_nyfed_summer_offset_rejects_unlabelled_timezone_and_missing_time(self):
        def parse(html):
            return sources.nyfed_releases(BeautifulSoup(html,"html.parser"),sources.NYFED)
        self.assertEqual(parse(self.ny_page("June"))[0]["scheduled_at"],"2026-06-02T08:30:00-04:00")
        self.assertFalse(parse(self.ny_page("June",time_value="")))
        self.assertFalse(parse(self.ny_page("June",day="33")))
        with self.assertRaises(sources.SourceError):
            parse(self.ny_page("June").replace("All Eastern Time",""))
        with self.assertRaises(sources.SourceError):
            parse("Page Not Found")

    def test_cross_month_fomc_meeting_is_not_dropped(self):
        html = """<div class="panel"><div class="panel-heading">2026 FOMC Meetings</div>
                <div class="fomc-meeting"><p class="fomc-meeting__month">Apr/May</p>
                <p class="fomc-meeting__date">30-1*</p></div></div>"""
        with patch.object(sources,"soup",return_value=BeautifulSoup(html,"html.parser")):
            e=sources.fed_events()[0]
        self.assertEqual((e["start_date"],e["date"]),("2026-04-30","2026-05-01"))
