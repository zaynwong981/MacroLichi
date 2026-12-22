"""The fixtures are artificial. No API, local token, provider text or personal data."""
import gzip
import hashlib
import json
import os
import tempfile
import unittest
import zlib
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from macro import core, corpus, reading, receipts, sources

KEY = "news-sina"
START = datetime(2026, 8, 1, 10, 0)
STOP = START + 8*corpus.SECOND
OBSERVED = "2026-08-01T02:05:00+00:00"


def flash(n, title="中国央行下调利率", body="模拟内容"):
    return [corpus.stamp(START + n*corpus.SECOND), title, body, None]


def page(key, items, more=False, params=None):
    api = corpus.api_for(key)
    params = dict(params or {})
    if api == "news":
        params.setdefault("src", key.split("-")[1])
    query = dict(api_name=api, params=params, fields=corpus.FIELDS[api])
    data = dict(fields=query["fields"].split(","), items=items, has_more=more)
    raw = (json.dumps({"code":0, "data":data}, ensure_ascii=False, indent=1)+"\n").encode()
    return query, raw, data


class Archive(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.folder = corpus.location(self.data, KEY)
        self.db = corpus.connect(self.data, KEY, True)
        self.c = self.db.__enter__()
        self.addCleanup(self.db.__exit__, None, None, None)
        disk = patch.object(corpus, "DISK_RESERVE", 0)
        disk.start()
        self.addCleanup(disk.stop)

    def run_pull(self, *pages, **kwargs):
        calls = []
        def fetch(key, lo, hi, offset, limit, **opts):
            calls.append((lo, hi, offset, limit))
            return pages[len(calls)-1]
        with patch.object(corpus, "request_page", side_effect=fetch):
            value = corpus.pull(self.c, self.folder, KEY, START, STOP, **kwargs)
        return value, calls

    def save(self, items, observed=OBSERVED, lo=START, hi=STOP):
        return corpus.save_page(self.c, self.folder, KEY,
            *page(KEY, items, params=dict(src="sina", token="never-save", start_date=corpus.stamp(lo),
                                          end_date=corpus.stamp(hi-corpus.SECOND))), observed, lo, hi)

    def test_archive_timestamps_are_local_whole_seconds(self):
        for value, expected in (
            ("1900-01-01", "1900-01-01 00:00:00"),
            ("2026-12-16T16:59:59.998+00:00", "2026-12-17 00:59:59"),
            ("1999-12-31T23:05:00-07:00", "2000-01-01 14:05:00"),
            ("2024-02-29 01:02:03.000005", "2024-02-29 01:02:03"),
        ):
            self.assertEqual(corpus.stamp(value), expected)
            self.assertEqual(corpus.stamp(value), corpus.local(value).strftime(corpus.FORMAT))

    def test_exact_bytes_redaction_and_inclusive_end(self):
        raw = page(KEY, [flash(1)])[1]
        with patch.object(sources, "secret", return_value="test-secret"), \
             patch.object(sources, "request", return_value=raw) as call:
            args = corpus.request_page(KEY, START, STOP)
            self.assertEqual(args[1], raw)
            self.assertTrue(call.call_args.kwargs["raw_bytes"])
            self.assertEqual(args[0]["params"], dict(src="sina", start_date=corpus.stamp(START),
                                                    end_date=corpus.stamp(STOP-corpus.SECOND)))
            self.assertNotIn("token", args[0])
            self.assertEqual(corpus.save_page(self.c, self.folder, KEY, *args, OBSERVED, START, STOP), 1)
        sha = hashlib.sha256(raw).hexdigest()
        path = corpus.raw_file(self.folder, sha)
        self.assertEqual(gzip.decompress(path.read_bytes()), raw)
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o777, 0o400)
        with self.assertRaises(corpus.ArchiveError):
            corpus.raw_file(self.folder, "../bad")
        self.assertNotIn("test-secret", str(tuple(self.c.execute("SELECT * FROM pages").fetchone())))

    def test_unauthorized_or_damaged_response_never_becomes_empty_success(self):
        with patch.object(sources, "secret", return_value="test-secret"):
            for body, error in ((b'{bad}', corpus.ArchiveError),
                                (b'{"code":0,"a":"\xff"}', corpus.ArchiveError),
                                (b'{"code":0,"msg":"test-secret"}', corpus.ArchiveError),
                                (b'{"code":40203}', corpus.Unavailable),
                                (json.dumps(dict(code=1,msg="接口每分钟限频")).encode(), corpus.Throttled),
                                (json.dumps(dict(code=1,msg="每天限制")).encode(), corpus.Unavailable)):
                with self.subTest(body=body), patch.object(sources, "request", return_value=body):
                    with self.assertRaises(error):
                        corpus.request_page(KEY, START, STOP)
        self.assertEqual(list(corpus.missing(self.c, START, STOP)), [(START, STOP)])
        for data in (None, {"items":[],"has_more":True}, {"fields":["title"],"items":[["x"]]},
                     {"items":[],"has_more":"false"}):
            with self.assertRaises(corpus.ArchiveError):
                corpus.parse_page(KEY, data)

    def test_normalization_and_raw_accounting(self):
        sample = [flash(1, "", "【央行公告】<p>测试&nbsp;利率</p><script>discard()</script>"),
                  flash(2, "仅标题", ""), flash(3,"",""), flash(4,"同题","第一次"),
                  flash(4,"同题","第二次")]
        self.assertEqual(self.save(sample), 4)
        self.assertEqual(self.save(sample), 0)
        info = corpus.summary(self.c)
        self.assertEqual((info["raw_rows"],info["articles"],info["duplicates"],info["rejected"]),(10,4,4,2))
        article = self.c.execute("SELECT * FROM articles WHERE pos=0").fetchone()
        self.assertEqual(article["title"],"央行公告")
        self.assertNotIn("discard", zlib.decompress(article["body"]).decode())
        self.assertIn("derived_title", article["flags"])
        self.assertEqual(len(list((self.folder/"raw").glob("*/*.json.gz"))),1)
        self.assertTrue(corpus.verify(self.c,self.folder,key=KEY)["ok"])

    def test_gap_resume_rechecks_boundary_second(self):
        with patch.dict(corpus.CAP, news=2):
            stats,calls = self.run_pull(page(KEY, [flash(7),flash(3)]), max_pages=1)
        self.assertEqual(stats["articles"],2)
        self.assertEqual(list(corpus.missing(self.c,START,STOP)), [(START,START+4*corpus.SECOND)])
        stats,calls = self.run_pull(page(KEY, [flash(3),flash(3,body="同秒另一条"),flash(0)]))
        self.assertEqual(calls[0][1],START+4*corpus.SECOND)
        self.assertEqual(stats["articles"],2)
        self.assertEqual(self.run_pull()[1],[])
        self.assertEqual(corpus.summary(self.c)["articles"],4)

    def test_internal_holes_are_not_skipped_empty_is_valid(self):
        self.save([flash(0)], hi=START+corpus.SECOND)
        self.save([flash(7)], lo=STOP-corpus.SECOND)
        stats,calls = self.run_pull(page(KEY, []))
        self.assertEqual(calls,[(START+corpus.SECOND, STOP-corpus.SECOND, 0, None)])
        self.assertEqual(stats["articles"],0)
        self.assertEqual(list(corpus.missing(self.c,START,STOP)),[])

    def test_simultaneous_pagination_requires_short_final_page(self):
        first = page(KEY,[flash(7),flash(7,body="同秒第二条")],True)
        next_page = page(KEY,[flash(7,body="同秒第三条")])
        stats,calls = self.run_pull(first,first,next_page,page(KEY, []))
        self.assertEqual([x[2] for x in calls],[0,0,2,0])
        self.assertEqual(calls[2][1]-calls[2][0],corpus.SECOND)
        self.assertEqual(stats["articles"],3)
        self.assertEqual(list(corpus.missing(self.c,START,STOP)),[])

    def test_yielded_tie_does_not_hold_a_snapshot_across_another_writer(self):
        for n in (1, 2):
            start = START+n*corpus.SECOND
            params = dict(start_date=corpus.stamp(start), end_date=corpus.stamp(start), offset=1)
            corpus.save_page(self.c, self.folder, KEY, *page(KEY, [flash(n)], params=params),
                             OBSERVED, start, start+corpus.SECOND)
        ties = corpus.tied_seconds(self.c)
        self.assertTrue(next(ties)["unresolved"])
        with corpus.connect(self.data, KEY, write=True) as other:
            corpus.save_page(other, self.folder, KEY, *page(KEY, [flash(4)]), OBSERVED, None, None)
        # An active SELECT while yielding would now fail with SQLITE_BUSY_SNAPSHOT.
        self.assertEqual(self.save([flash(3)]), 1)
        self.assertEqual(len(list(ties)), 1)
        self.assertEqual(corpus.summary(self.c)["articles"], 4)

    def test_nonadvancing_offset_does_not_complete_coverage(self):
        rows=[flash(7),flash(7,body="同秒另一条")]
        full=page(KEY,rows,True)
        with self.assertRaisesRegex(corpus.ArchiveError, "无进展"):
            self.run_pull(full,full,page(KEY,rows[::-1],True))
        self.assertEqual(list(corpus.missing(self.c,START,STOP)),[(START,STOP)])

    def test_unordered_full_page_splits_and_retains_evidence(self):
        stats,calls = self.run_pull(page(KEY,[flash(0),flash(6)],True),
                                    page(KEY,[flash(6)]), page(KEY,[flash(0)]))
        self.assertEqual(calls[1][0],START+4*corpus.SECOND)
        self.assertEqual(stats["pages"],3)
        self.assertEqual(stats["articles"],2)
        self.assertEqual(list(corpus.missing(self.c,START,STOP)),[])

    def test_out_of_range_is_quarantined_and_transient_errors_retry(self):
        with self.assertRaisesRegex(corpus.ArchiveError, "窗口以外"):
            self.run_pull(page(KEY,[flash(10)]))
        self.assertEqual(list(corpus.missing(self.c,START,STOP)),[(START,STOP)])
        self.assertEqual(corpus.summary(self.c)["pages"],1)
        self.assertEqual(corpus.summary(self.c)["articles"],0)
        self.assertEqual(corpus.summary(self.c)["rejected"],1)
        with patch.object(corpus,"request_page",side_effect=corpus.ArchiveError("网络失败")) as fn, \
             patch.object(corpus.time,"sleep"):
            with self.assertRaises(corpus.ArchiveError):
                corpus.pull(self.c,self.folder,KEY,START,STOP,attempts=2)
        self.assertEqual(fn.call_count,2)
        self.assertEqual(self.c.execute("SELECT count(*) FROM failures").fetchone()[0],2)

    def test_manifest_round_trip_and_corruption_detection(self):
        self.save([flash(3),flash(3,body="第二份"),flash(1,"","")])
        self.save([flash(3)])
        result = receipts.export(self.c,self.folder,KEY)
        manifest=self.folder/receipts.FILENAME
        self.assertEqual(result["pages"],2)
        self.assertNotIn("never-save",manifest.read_text())
        rebuild=self.data/"other"
        stats=receipts.rebuild(self.data,rebuild,KEY)
        self.assertEqual((stats["articles"],stats["duplicates"],stats["rejected"]),(2,1,1))
        with corpus.connect(rebuild,KEY) as restored:
            self.assertTrue(corpus.verify(restored,self.folder,key=KEY)["ok"])
        with self.assertRaises(corpus.ArchiveError):
            receipts.rebuild(self.data,rebuild,KEY)
        manifest.write_bytes(manifest.read_bytes().replace(b'"added":2',b'"added":9'))
        with self.assertRaises(corpus.ArchiveError):
            list(receipts.records(self.folder,KEY))
        raw = next((self.folder/"raw").glob("*/*.json.gz"))
        os.chmod(raw,0o600)
        raw.write_bytes(b"bad-gzip")
        self.assertFalse(corpus.verify(self.c,self.folder,key=KEY)["ok"])

    def test_broadcast_only_lives_in_separate_archive(self):
        key=corpus.BROADCAST
        folder=corpus.location(self.data,key)
        self.assertEqual(folder.parent.name,"isolated")
        with corpus.connect(self.data,key,True) as c:
            items=[["20260801","合成独立标题","正文"]]
            corpus.save_page(c,folder,key,*page(key,items),OBSERVED,datetime(2026,8,1),datetime(2026,8,2))
            self.assertEqual(corpus.summary(c)["articles"],1)
            with self.assertRaises(ValueError):
                corpus.pull(c,folder,key,START,STOP)
        self.assertEqual([x["key"] for x in reading.inventory(self.data)],[KEY])
        for name in (key, "../isolated/cctv_news", "news-unknown"):
            with self.assertRaises(ValueError):
                reading.browse(self.data,name,"2026-08-01")
            with self.assertRaises(ValueError):
                reading.detail(self.data,name,"a"*40)

    def test_time_visibility_search_and_body_expand(self):
        self.save([flash(1,body="测试文稿"*3500),flash(3,"其他","短文")])
        profile = dict(selection_mode="general",assets=[])
        earlier = core.dt(OBSERVED)-corpus.SECOND
        self.assertEqual(list(reading.candidates(self.data,profile,earlier,{})),[])
        stats={}
        events=list(reading.candidates(self.data,profile,core.dt(OBSERVED),stats))
        self.assertEqual((stats["scanned"],len(events)),(2,1))
        event=events[0]
        self.assertEqual(event["corpus"]["characters"],14000)
        self.assertEqual(len(event["quote"]),180)
        event["versions"]=[{}]
        reading.expand(self.data,event)
        self.assertTrue(event["corpus"]["truncated"])
        self.assertEqual(len(event["quote"]),12000)
        info=reading.browse(self.data,KEY,"2026-08-01","利率")
        self.assertEqual(info["total"],1)
        self.assertNotIn("body",info["rows"][0])
        one=reading.detail(self.data,KEY,info["rows"][0]["id"])
        self.assertEqual(len(one["content"]),14000)
        self.assertEqual(one["digest"],event["corpus"]["sha256"])
        self.assertEqual(list(reading.candidates(self.data,profile,earlier+timedelta(days=3),{})),[])

    def test_same_release_separate_archive_then_disagreement_excluded_from_model(self):
        from macro import llm, portfolio
        from macro.service import Service, markdown
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        service = Service(temp.name)
        data = service.store.path.parent
        def dispatch(key, title, observed=OBSERVED):
            with corpus.connect(data, key, True) as c:
                query = dict(start_date=corpus.stamp(START), end_date=corpus.stamp(STOP-corpus.SECOND))
                args = page(key, [flash(3, title, title)], params=query)
                corpus.save_page(c, corpus.location(data, key), key, *args, observed, START, STOP)
        dispatch(KEY, "1年期LPR为3.60%，5年期LPR为4.30%")
        dispatch("news-cls", "5年期以上和1年期LPR分别为4.3%和3.6%")
        later = core.dt(OBSERVED) + corpus.SECOND
        dispatch("news-yicai", "1年期LPR为3.65%，5年期LPR为4.30%", later.isoformat())
        profile = dict(portfolio.baseline(), selection_mode="cash")
        prior = service.build(OBSERVED, False, profile=profile)
        self.assertEqual(len(prior["events"]), 1)
        self.assertIn("同题报道", markdown(prior))
        for key in (KEY, "news-cls", "news-yicai"):
            self.assertEqual(reading.browse(data, key, "2026-08-01", "LPR")["total"], 1)
        with patch.object(llm, "generate", side_effect=AssertionError("unexpected model call")) as model:
            after = service.build(later.isoformat(), True, profile=profile)
        model.assert_not_called()
        self.assertEqual(len(after["events"]), 3)
        self.assertTrue(all(r["status"] == "conflict" and "暂停" in r["analysis"]["summary"]
                            for r in after["events"]))
        self.assertIn("冲突来源 · 第一财经", markdown(after))
        self.assertEqual(len(service.store.report(prior["id"])["events"]), 1)

    def test_conversion_table_is_searchable_but_absent_from_all_reading_modes(self):
        from macro import portfolio
        query = "2026年8月1日英镑兑换人民币汇率是多少"
        market = "离岸人民币兑美元升破7.13"
        self.save([flash(1, query), flash(2, market)])
        for mode in ("general", "cash", "all"):
            profile = portfolio.effective(dict(portfolio.baseline(), selection_mode=mode))
            rows = list(reading.candidates(self.data, profile, core.dt(OBSERVED), {}))
            self.assertEqual([e["title"] for e in rows], [market])
        found = reading.browse(self.data, KEY, "2026-08-01", "英镑")
        self.assertEqual(found["total"], 1)
        self.assertEqual(found["rows"][0]["title"], query)

    def test_sole_short_relay_can_check_both_rates_without_flash_or_future_data(self):
        from macro import housing_collect, portfolio
        from macro.service import Service
        with tempfile.TemporaryDirectory() as tmp:
            service = Service(tmp)
            data = service.store.path.parent
            key = "major_news"
            title = "8月1年期和5年期LPR均不变"
            body = "财联社8月1日讯，1年期LPR为3.6%，上月3.6%；5年期以上LPR为4.3%，上月4.3%"
            with corpus.connect(data, key, True) as c:
                query = dict(start_date=corpus.stamp(START), end_date=corpus.stamp(STOP-corpus.SECOND))
                items = [[title, body, corpus.stamp(START), "财联社", None]]
                args = page(key, items, params=query)
                corpus.save_page(c, corpus.location(data, key), key, *args, OBSERVED, START, STOP)
            later = (core.dt(OBSERVED) + corpus.SECOND).isoformat()
            raw = json.dumps({"head":{"rep_code":"200"}, "records":[
                {"showDateCN":"2026-08-01","1Y":"3.60","5Y":"4.30"}]})
            with patch.object(core, "now", return_value=later), patch.object(sources, "request",
                    side_effect=[raw, sources.SourceError("skip"), sources.SourceError("skip")]):
                self.assertEqual(housing_collect.collect_documents(service.store)["documents_accepted"], 1)
            profile = dict(portfolio.baseline(), selection_mode="cash")
            def current(at):
                rows, _ = reading.ranked(service.store, portfolio.effective(profile), core.dt(at))
                self.assertEqual(len(rows), 1)
                return rows[0]
            self.assertNotIn("lpr_check", current(OBSERVED))
            self.assertEqual(current(later)["lpr_check"]["known_at"], later)

    def test_lpr_matches_only_the_exact_official_record_known_by_cutoff(self):
        from macro import housing_collect, llm, portfolio
        from macro.service import Service, markdown
        with tempfile.TemporaryDirectory() as tmp:
            service = Service(tmp)
            data = service.store.path.parent
            title = "1年期LPR为3.60%，5年期LPR为4.30%"
            with corpus.connect(data, KEY, True) as c:
                query = dict(start_date=corpus.stamp(START), end_date=corpus.stamp(STOP-corpus.SECOND))
                args = page(KEY, [flash(3, title, title)], params=query)
                corpus.save_page(c, corpus.location(data, KEY), KEY, *args, OBSERVED, START, STOP)
            def capture(at, five):
                response = json.dumps({"head":{"rep_code":"200"}, "records":[
                    {"showDateCN":"2026-08-01","1Y":"3.60","5Y":five}]})
                with patch.object(core, "now", return_value=at), patch.object(sources, "request",
                        side_effect=[response, sources.SourceError('skip'), sources.SourceError('skip')]):
                    self.assertEqual(housing_collect.collect_documents(service.store)['documents_accepted'],1)
            profile = dict(portfolio.baseline(), selection_mode="cash")
            def build(at, llm=False):
                return service.build(at, llm, profile=profile, persist=False)
            first = (core.dt(OBSERVED)+corpus.SECOND).isoformat()
            revision = (core.dt(OBSERVED)+2*corpus.SECOND).isoformat()
            capture(first, '4.30')
            capture(revision, '4.25')
            old = build(OBSERVED)['events'][0]
            self.assertNotIn("lpr_check", old)
            checked = build(first)
            event = checked['events'][0]
            self.assertEqual(event['lpr_check']['known_at'], first)
            self.assertIn("4.30%", event['lpr_check']['quote'])
            self.assertIn("两档报价与中国货币网一致", markdown(checked))
            self.assertEqual(event['ranking']['parts']['source'], old['ranking']['parts']['source'])
            self.assertEqual(event['fact_status'], '媒体报道')
            with patch.object(llm, "generate", side_effect=AssertionError("unexpected model call")) as model:
                conflict = build(revision, True)['events'][0]
            model.assert_not_called()
            self.assertEqual((conflict['status'],conflict['score']),('conflict',0))
            self.assertEqual(len(conflict['conflicting_sources']),2)
            self.assertIn("4.25%", conflict['conflicting_sources'][0]['quote'])
            self.assertNotIn("lpr_check",conflict)
            with service.store.connect() as c:
                c.execute("UPDATE raw_objects SET gzip_body=? WHERE sha256=?",
                          (gzip.compress(b'{}'),event['lpr_check']['digest']))
            self.assertNotIn("lpr_check", build(first)['events'][0])

    def test_nonempty_days_distinguish_full_day_partial_prefix_and_interior_gaps(self):
        day = START.date().isoformat()
        midnight = corpus.local(day)
        end = midnight + corpus.DAY
        self.save([flash(1)], lo=midnight, hi=STOP)
        result = reading.browse(self.data, KEY, day)
        self.assertEqual((result["coverage"], result["through"]), ("partial", corpus.stamp(STOP)))
        self.save([], lo=STOP + corpus.SECOND, hi=end)
        result = reading.browse(self.data, KEY, day)
        self.assertEqual((result["coverage"], result["through"]), ("partial", None))
        self.save([], lo=STOP, hi=STOP + corpus.SECOND)
        result = reading.browse(self.data, KEY, day)
        self.assertEqual((result["coverage"], result["through"]), ("checked", None))
        self.assertEqual(result["total"], 1)

    def test_source_comparison_verifies_only_the_requested_body_and_preserves_tags(self):
        raw = '<p>原始资料</p><launch><node name="sample"/></launch>'
        self.save([flash(1, body=raw), flash(2, body="其他稿件")])
        item = self.c.execute("SELECT id FROM articles WHERE pos=0").fetchone()[0].hex()
        detail = reading.detail(self.data, KEY, item)
        self.assertNotIn("source_text", detail)
        self.assertNotIn("<node", detail["content"])
        source = reading.detail(self.data, KEY, item, original=True)
        self.assertEqual(source, dict(source_text=raw, truncated=False, digest=detail["digest"], position=0))
        self.assertNotIn("其他稿件", str(source))
        with self.assertRaises(ValueError):
            reading.detail(self.data, corpus.BROADCAST, item, original=True)
        with self.c:
            self.c.execute("UPDATE articles SET pos=1 WHERE pos=0")
        with self.assertRaises(corpus.ArchiveError):
            reading.detail(self.data, KEY, item, original=True)

    def test_cold_body_cache_boundary_and_independent_raw_validation(self):
        key = "major_news"
        folder = corpus.location(self.data, key)
        body = "".join(str(i) for i in range(1000))
        observed = (START+30*corpus.DAY).replace(tzinfo=core.CN).isoformat()
        pub = START-corpus.SECOND
        items = [["历史",body,corpus.stamp(pub),"测试社",""],["近期",body,corpus.stamp(START),"测试社",""]]
        args = page(key,items,params=dict(start_date=corpus.stamp(pub),end_date=corpus.stamp(START)))
        with corpus.connect(self.data,key,True) as c:
            corpus.save_page(c,folder,key,*args,observed,pub,START+corpus.SECOND)
            cold,warm = c.execute("SELECT * FROM articles ORDER BY pos").fetchall()
            self.assertEqual(cold["body"],corpus.RAW_BODY)
            self.assertNotEqual(warm["body"],corpus.RAW_BODY)
            with patch.object(corpus,"read_receipt",wraps=corpus.read_receipt) as check:
                self.assertEqual(corpus.body_text(c,folder,key,warm),body)
                check.assert_not_called()
                self.assertEqual(corpus.body_text(c,folder,key,cold),body)
                self.assertEqual(check.call_count,1)
            self.assertTrue(corpus.verify(c,folder,key=key,all_rows=True)["ok"])
            with c:
                c.execute("UPDATE articles SET lead='not original' WHERE pos=0")
            with self.assertRaises(corpus.ArchiveError):
                reading.get_article(self.data,key,cold["id"].hex())
            self.assertFalse(corpus.verify(c,folder,key=key,all_rows=True)["ok"])

    def test_disk_reserve_stops_without_network(self):
        with patch.object(corpus,"DISK_RESERVE",10**40), patch.object(corpus,"request_page") as fn:
            with self.assertRaises(corpus.Unavailable):
                corpus.pull(self.c,self.folder,KEY,START,STOP)
        fn.assert_not_called()


    def test_unstable_same_second_pages_trigger_an_overlapping_reconciliation(self):
        rows=[flash(7,body="a"),flash(7,body="b"),flash(7,body="c")]
        def fetch(key,lo,hi,offset,limit,**opts):
            query=dict(start_date=corpus.stamp(lo),end_date=corpus.stamp(hi-corpus.SECOND),offset=offset)
            if hi<=STOP-corpus.SECOND:
                return page(key,[],params=query)
            # A and B spill over the default boundary; C only occurs on overlap.
            items = {0:rows[:2], 2:rows[1:2], 1:rows[1:]}[offset]
            return page(key,items,offset==0,params=query)
        with patch.dict(corpus.CAP,news=2), patch.object(corpus,"request_page",side_effect=fetch):
            value=corpus.pull(self.c,self.folder,KEY,START,STOP)
        self.assertEqual(value["articles"],3)
        result=corpus.verify(self.c,self.folder,key=KEY)
        self.assertTrue(result["ok"])
        self.assertEqual(result["ties"],[dict(second=corpus.stamp(STOP-corpus.SECOND),
                                              expected=3,indexed=3,unresolved=False)])


    def test_quiet_months_have_separate_observation_and_publication_states(self):
        start = START.replace(hour=0)
        end = start + timedelta(days=90)
        self.save([flash(0),flash(45*86400)], lo=start, hi=end)
        self.assertEqual(list(corpus.quiet_periods(self.c)), [(start+corpus.DAY,start+45*corpus.DAY)])
        day=reading.browse(self.data,KEY,"2026-09-01")
        self.assertEqual(day["empty"],dict(coverage="checked",previous="2026-08-01",following="2026-09-15"))
        self.assertEqual(reading.browse(self.data,KEY,"2022-06-20")["empty"]["coverage"],"unseen")
        partial=end+timedelta(hours=2)
        self.save([],lo=end,hi=partial)
        self.assertEqual(reading.browse(self.data,KEY,end.date().isoformat())["empty"]["coverage"],"partial")
        self.assertIsNone(reading.browse(self.data,KEY,"2026-08-01")["empty"])
        self.assertEqual(corpus.verify(self.c,self.folder,key=KEY)["quiet_periods"][0]["days"],44)

    def test_same_second_small_page_is_rechecked_when_full_cap_is_available(self):
        lo=STOP-corpus.SECOND
        t=corpus.stamp(lo)
        rows=[flash(7,body=str(i)) for i in range(3)]
        def place(items, offset):
            p=page(KEY,items,params=dict(start_date=t,end_date=t,offset=offset,limit=2))
            corpus.save_page(self.c,self.folder,KEY,*p,OBSERVED,lo if offset else None,STOP if offset else None)
        place(rows[:2],0)
        place(rows[1:2],2)
        self.assertTrue(list(corpus.tied_seconds(self.c))[0]["unresolved"])
        exact = page(KEY, rows, params=dict(start_date=t, end_date=t, limit=3))
        with patch.object(corpus,"request_page",return_value=exact) as request:
            corpus.pull(self.c,self.folder,KEY,lo,STOP)
        self.assertEqual(request.call_args.args[3:],(0,3))
        self.assertTrue(corpus.verify(self.c,self.folder,key=KEY)["ok"])

    def test_force_check_can_bound_an_empty_month(self):
        end=START+28*corpus.DAY
        with patch.object(corpus,"request_page",return_value=page(KEY,[])) as req:
            corpus.pull(self.c,self.folder,KEY,START,end,force=True,initial_span=28*corpus.DAY)
            req.assert_called_once()
            self.assertEqual(req.call_args.args[1:3],(START,end))
        self.assertEqual(list(corpus.missing(self.c,START,end)),[])


    def test_request_proof_rejects_a_wider_window_and_swapped_channel(self):
        self.save([flash(1)])
        self.assertTrue(corpus.verify(self.c, self.folder, key=KEY)["ok"])
        wrong = corpus.verify(self.c, self.folder, key="news-yicai")
        self.assertEqual(wrong["bad_requests"], [1])
        self.assertFalse(wrong["ok"])
        with self.c:
            self.c.execute("UPDATE pages SET covered_from=?", (corpus.stamp(START-corpus.DAY),))
        audit = corpus.verify(self.c, self.folder, key=KEY, all_rows=True)
        self.assertFalse(audit["ok"])
        self.assertEqual(audit["bad_requests"], [1])
        self.assertEqual(audit["broken"], [])
        receipts.export(self.c, self.folder, KEY)
        with self.assertRaises(corpus.ArchiveError):
            receipts.rebuild(self.data, self.data/"new", KEY)

    def test_full_audit_rechecks_every_index_row_and_first_page_position(self):
        self.save([flash(i,body=str(i)) for i in range(7)] + [flash(0,body="0"),flash(2,"","")])
        self.save([flash(0,body="0")])
        result=corpus.verify(self.c,self.folder,key=KEY,all_rows=True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["rows_verified"],10)
        self.assertEqual(result["bad_index_pages"],[])
        sha=self.c.execute("SELECT sha256 FROM pages WHERE id=1").fetchone()[0]
        position=1 if int(sha[:8],16)%9!=1 else 2
        with self.c:
            self.c.execute("UPDATE articles SET title='变更' WHERE pos=?",(position,))
        self.assertTrue(corpus.verify(self.c,self.folder,key=KEY)["ok"])
        full=corpus.verify(self.c,self.folder,key=KEY,all_rows=True)
        self.assertFalse(full["ok"])
        self.assertEqual(full["bad_index_pages"],[1])

    def test_full_field_multiplicity_ignores_cross_page_overlap_and_checks_index(self):
        t = corpus.stamp(START)
        a, b = flash(0, body="甲"), flash(0, body="乙")
        def add(items, offset=0, final=False):
            params = dict(start_date=t, end_date=t, offset=offset)
            corpus.save_page(self.c, self.folder, KEY, *page(KEY, items, params=params), OBSERVED,
                             START if final else None, START+corpus.SECOND if final else None)
        add([a,a,b])
        add([b], 3, True)  # Four apparent rows. Repeated B cannot be counted twice across pages.
        add([b,a])
        audit = corpus.verify(self.c, self.folder, key=KEY, all_rows=True)
        self.assertFalse(audit["ok"])
        self.assertEqual(audit["ties"], [dict(second=t, indexed=2, expected=4, raw_covered=3,
                                              confirmed_duplicates=1, raw_distinct=2, unresolved=True)])
        add([b,b])
        proof = list(corpus.tied_seconds(self.c, self.folder, KEY))[0]
        self.assertEqual(proof["confirmed_duplicates"], 2)
        self.assertFalse(proof["unresolved"])
        with patch.object(corpus, "request_page") as fetch:
            corpus.pull(self.c, self.folder, KEY, START, START+corpus.SECOND)
            fetch.assert_not_called()
        receipts.export(self.c, self.folder, KEY)
        rebuilt = receipts.rebuild(self.data, self.data/"restored", KEY)
        self.assertEqual(rebuilt["audit"]["ties"], [proof])
        with self.c:
            self.c.execute("UPDATE articles SET title='改过' WHERE pos=0")
        self.assertTrue(list(corpus.tied_seconds(self.c, self.folder, KEY))[0]["unresolved"])
        self.assertFalse(corpus.verify(self.c, self.folder, key=KEY, all_rows=True)["ok"])

    def test_same_second_raw_variants_and_surplus_remain_distinguishable(self):
        t = corpus.stamp(START)
        a, b = flash(0, body="甲"), flash(0, body="乙")
        # Two rows with different raw metadata clean to the same article.
        other = [*a[:3], "其他分类"]
        def add(rows, end=False):
            query = dict(start_date=t, end_date=t, offset=2 if end else 0)
            corpus.save_page(self.c, self.folder, KEY, *page(KEY, rows, params=query), OBSERVED,
                             START if end else None, START+corpus.SECOND if end else None)
        add([a,other])
        add([b], True)
        proof = corpus.verify(self.c, self.folder, key=KEY, all_rows=True)["ties"][0]
        self.assertEqual((proof["raw_distinct"],proof["indexed"],proof["confirmed_duplicates"]), (3,2,0))
        self.assertFalse(proof["unresolved"])
        add([b,b])
        audit = corpus.verify(self.c, self.folder, key=KEY)
        self.assertFalse(audit["ok"])
        self.assertEqual(audit["ties"][0]["raw_covered"], 4)
        add([b,b], True)
        self.assertIn("末页", list(corpus.tied_seconds(self.c, self.folder, KEY))[0]["issue"])

    def test_publisher_filter_is_exact_and_never_grants_full_coverage(self):
        key = "major_news"
        t = corpus.stamp(START)
        until = START+corpus.SECOND
        entry = ["合成标题","正文",t,"甲社",""]
        raw = page(key,[entry])[1]
        folder = corpus.location(self.data,key)
        with patch.object(sources,"secret",return_value="example"), \
                patch.object(sources,"request",return_value=raw) as post, \
                corpus.connect(self.data,key,True) as c:
            for kind, end, src in [(KEY,until,"甲社"), (key,START+29*corpus.DAY,"甲社"), (key,until," ")]:
                with self.assertRaises(ValueError):
                    corpus.request_page(kind,START,end,publisher=src)
            with self.assertRaises(ValueError):
                corpus.request_page(key,START,START+corpus.DAY,offset=1,publisher="甲社")
            post.assert_not_called()
            args = corpus.request_page(key,START,until,publisher="甲社")
            self.assertEqual(post.call_args.args[1]["params"]["src"],"甲社")
            with self.assertRaisesRegex(corpus.ArchiveError, "覆盖"):
                corpus.save_page(c,folder,key,*args,OBSERVED,START,until)
            wrong = corpus.request_page(key,START,until,publisher="乙社")
            with self.assertRaisesRegex(corpus.ArchiveError, "来源"):
                corpus.save_page(c,folder,key,*wrong,OBSERVED,None,None)
            corpus.save_page(c,folder,key,*args,OBSERVED,None,None)
            self.assertEqual(list(corpus.missing(c,START,until)), [(START,until)])
            self.assertTrue(corpus.verify(c,folder,key=key,all_rows=True)["ok"])
            with c:
                c.execute("UPDATE pages SET covered_from=?,covered_until=?", (t, corpus.stamp(until)))
            self.assertFalse(corpus.verify(c,folder,key=key,all_rows=True)["ok"])

    def test_recent_update_avoids_reopening_historical_same_second_pages(self):
        t = corpus.stamp(START)
        params = dict(start_date=t, end_date=t, offset=2)
        corpus.save_page(self.c, self.folder, KEY, *page(KEY, [flash(0)],params=params),
                         OBSERVED, START, START+corpus.SECOND)
        self.save([flash(2)],lo=START+corpus.SECOND)
        with patch.object(corpus,"request_page") as req, patch.object(corpus,"read_receipt") as read:
            corpus.pull(self.c,self.folder,KEY,START,STOP,reconcile_from=START+corpus.SECOND)
            req.assert_not_called()
            read.assert_not_called()
        self.assertTrue(list(corpus.tied_seconds(self.c))[0]["unresolved"])
