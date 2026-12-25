"""One-off corpus commands use temporary indexes and synthetic responses only."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from macro import corpus, receipts, reading
from scripts import archive_corpus as cli

SOURCE = "news-cls"
START = datetime(2026, 1, 1)
END = START + timedelta(days=91)


def reply(key, lo, hi, rows=(), more=False):
    api = corpus.api_for(key)
    params = {"start_date": corpus.stamp(lo), "end_date": corpus.stamp(hi-corpus.SECOND)}
    if api == "news":
        params["src"] = key.split("-")[1]
    if api == corpus.BROADCAST:
        params = {"date": lo.strftime("%Y%m%d")}
    fields = corpus.FIELDS[api]
    data = dict(fields=fields.split(","), items=list(rows), has_more=more)
    return (dict(api_name=api, fields=fields, params=params),
            json.dumps(dict(code=0, data=data)).encode(), data)


def publisher_page(proof, src, offset, indices, *, more=False, width=None):
    """Feed the same receipt shape as a resumed publisher pull, including real overlaps."""
    params = dict(src=src, start_date=proof.ts, end_date=proof.ts, offset=offset)
    if width:
        params["limit"] = width
    rows = [[str(i), "合成", proof.ts, src, ""] for i in indices]
    proof.merge("major_news", params, reply("major_news", START, START+corpus.SECOND, rows, more)[2])


class ArchiveCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.folder = corpus.location(self.data, SOURCE)
        for target, field, value in ((cli, "DATA", self.data), (cli, "ROOT", self.data.parent),
                                     (corpus, "DISK_RESERVE", 0)):
            mock = patch.object(target, field, value)
            mock.start()
            self.addCleanup(mock.stop)
        pace = patch.object(cli.Pacer, "wait")
        pace.start()
        self.addCleanup(pace.stop)
        self.network = patch.object(corpus, "request_page")
        self.fetch = self.network.start()
        self.addCleanup(self.network.stop)
        self.fetch.side_effect = lambda key, lo, hi, *a, **kw: reply(key, lo, hi)

    def command(self, *args):
        out = io.StringIO()
        before = os.umask(0o077)
        try:
            with patch.object(sys, "argv", ["archive_corpus.py", *args]), \
                    redirect_stdout(out), redirect_stderr(io.StringIO()):
                status = cli.main()
        finally:
            os.umask(before)
        return status, [json.loads(line) for line in out.getvalue().splitlines()]

    def populate(self):
        rows = [[corpus.stamp(dt), "模拟公告", "仅供测试", None] for dt in (START, END-corpus.DAY)]
        with corpus.connect(self.data, SOURCE, True) as c:
            corpus.save_page(c, self.folder, SOURCE, *reply(SOURCE, START, END, rows),
                             "2026-04-02T06:00:00+00:00", START, END)

    def test_scope_and_broadcast_explicit_consent(self):
        for args in [("--news", "--source", "npr"), ("--source", corpus.BROADCAST),
                     ("--run", "--refresh"), ("--all-rows",), ("--run", "--rebuild"),
                     ("--audit-processes", "2"), ("--verify", "--all-rows", "--audit-processes", "7"),
                     ("--run", "--recheck-quiet", "--pages", "1")]:
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.command(*args)
        code, result = self.command("--news")
        self.assertEqual(code, 0)
        self.assertEqual({x["key"] for x in result}, set(corpus.ACTIVE)-{"npr"})
        self.fetch.assert_not_called()
        code, result = self.command("--news", "--run", "--include-isolated", "--since", "2026-01-01",
                                    "--until", "2026-01-02 00:00:59", "--rpm", "180")
        self.assertEqual(code, 0)
        self.assertEqual({x["key"] for x in result}, (set(corpus.ACTIVE)-{"npr"}) | {corpus.BROADCAST})
        self.assertEqual([x["until"] for x in result if "until" in x and x["key"] == corpus.BROADCAST],
                         ["2026-01-02 00:00:00"])
        self.assertFalse(corpus.location(self.data, "npr").exists())

    def test_default_ten_year_scope_and_broadcast_floor(self):
        self.assertEqual(corpus.research_start("2024-02-29 17:30:35"), datetime(2014,2,28))
        self.assertEqual(corpus.research_start("2026-12-16 23:59:59"), datetime(2016,12,16))
        with patch.object(cli.core, "now", return_value="2026-12-16T08:55:00+00:00"):
            code, rows = self.command("--run","--source",SOURCE,"--pages","1","--include-isolated")
        self.assertEqual(code,0)
        dates={row["key"]:row["since"] for row in rows if "since" in row}
        self.assertEqual(dates,{SOURCE:"2016-12-16 00:00:00",corpus.BROADCAST:"2017-01-01 00:00:00"})
        with patch.object(cli.core, "now", return_value="2026-12-17T08:55:00+00:00"):
            back=self.command("--verify", "--source", SOURCE)[1][-1]
        self.assertEqual(back["since"], dates[SOURCE])

    def test_year_end_cannot_be_run_early_or_mix_ambiguous_windows(self):
        args=("--run","--source",SOURCE,"--close-year","2026")
        with patch.object(cli.core,"now",return_value="2026-12-31T15:59:59+00:00"), self.assertRaises(SystemExit):
            self.command(*args)
        with patch.object(cli.core,"now",return_value="2026-12-31T16:00:00+00:00"):
            for extra in (("--pages","1"),("--until","2027-01-01"),("--refresh",),("--rebuild",),
                          ("--today-broadcast",),("--recheck-quiet",),("--since","2025-11-02")):
                with self.subTest(extra=extra), self.assertRaises(SystemExit):
                    self.command(*args,*extra)
        self.fetch.assert_not_called()

    def test_year_close_revisits_a_live_checkpoint_only_once(self):
        """Time coverage alone cannot tell if a late release was available."""
        end = datetime(2027, 1, 1)
        boundary = datetime(2026, 12, 16, 16, 0)
        stamp = corpus.stamp(boundary - timedelta(minutes=7))
        args = ("--run", "--close-year", "2026", "--source", SOURCE)
        with corpus.connect(self.data, SOURCE, True) as c:
            for a, b, checked in ((START, boundary, "2026-12-16T08:00:00Z"),
                                  (boundary, end, "2027-01-01T08:00:00Z")):
                corpus.save_page(c, self.folder, SOURCE, *reply(SOURCE, a, b), checked, a, b)
            self.assertFalse(list(corpus.missing(c, START, end)))
        def fetch(key, lo, hi, *a, **kw):
            rows = []
            if hi == boundary:
                self.assertEqual(lo, boundary-timedelta(hours=2))
                rows.append([stamp, "较晚收录", "本地测试", None])
            else:
                self.assertGreaterEqual(lo, end-3*corpus.DAY)
            return reply(key, lo, hi, rows)
        self.fetch.side_effect = fetch
        with patch.object(cli.core, "now", return_value="2027-01-02T00:00:00Z"):
            status, result = self.command(*args)
            self.assertEqual((status, result[-1]["pending_rechecks"], result[-1]["year_articles"]), (0, 0, 1))
            self.assertTrue(result[-1]["audit"]["ok"])
            self.fetch.reset_mock()
            self.assertEqual(self.command(*args)[0], 0)
            self.assertFalse(any(call.args[2] == boundary for call in self.fetch.call_args_list))

    def test_recheck_only_elapsed_intervals_inside_scope_and_respects_rechecks(self):
        end = datetime(2026, 12, 16, 16, 0)
        start = end - 5*corpus.DAY
        late = end + 5*corpus.DAY
        for key, hours in ((SOURCE, 2), ("major_news", 24), ("npr", 48)):
            limit = end-timedelta(hours=hours)
            with corpus.connect(self.data, key, True) as c:
                def save(a,b,observed):
                    corpus.save_page(c,corpus.location(self.data,key),key,*reply(key,a,b),observed,a,b)
                save(start, end, "2026-12-16T08:00:00Z")
                self.assertEqual(corpus.collection_windows(c,key,start,end,late), [(limit,end)])
                self.assertEqual(corpus.collection_windows(c,key,end-corpus.SECOND,end,late),
                                 [(end-corpus.SECOND,end)])
                self.assertEqual(corpus.collection_windows(c,key,start,end,end), [])
                self.assertEqual(corpus.collection_windows(c,key,start,late,late), [(limit,late)])
                save(limit+corpus.SECOND, end, "2026-12-20T08:00:00Z")
                self.assertEqual(corpus.collection_windows(c,key,start,end,late), [(limit,limit+corpus.SECOND)])
                save(start, limit+corpus.SECOND, "2026-12-20T08:01:00Z")
                self.assertFalse(corpus.collection_windows(c,key,start,end,late))

    def test_year_close_catches_internal_gap_and_only_rechecks_late_days(self):
        end=datetime(2027,1,1)
        last = end-corpus.SECOND
        gap = START+corpus.DAY
        channels = [SOURCE, "npr", corpus.BROADCAST]
        for key in channels:
            with corpus.connect(self.data,key,True) as c:
                for a,b in ((START,gap),(gap+corpus.DAY,end)):
                    if key == corpus.BROADCAST:
                        while a<b:
                            corpus.save_page(c,corpus.location(self.data,key),key,
                                *reply(key,a,a+corpus.DAY),"2026-12-31T16:00:01+00:00",a,a+corpus.DAY)
                            a+=corpus.DAY
                    else:
                        corpus.save_page(c,corpus.location(self.data,key),key,*reply(key,a,b),
                                         "2026-12-31T16:00:01+00:00",a,b)
        def fetch(key,lo,hi,*args,**kwargs):
            self.assertTrue(START<=lo<hi<=end)
            span=(7 if key=="npr" else 3)*corpus.DAY
            self.assertTrue((lo==gap and hi==gap+corpus.DAY) or lo>=end-span)
            rows=[]
            if hi==end and key==SOURCE:
                rows=[[corpus.stamp(last),"迟发","例文",None]]
            if hi==end and key==corpus.BROADCAST:
                rows=[["20261231","独立归档测试","正文"]]
            return reply(key,lo,hi,rows)
        self.fetch.side_effect=fetch
        args=("--run","--close-year","2026","--source",SOURCE,"--source","npr","--include-isolated")
        with patch.object(cli.core,"now",return_value="2027-01-02T08:00:00+00:00"):
            code, result=self.command(*args)
            self.assertEqual(code,0)
            rows={r["key"]:r for r in result if "year" in r}
            self.assertEqual(set(rows),set(channels))
            self.assertEqual(rows["npr"]["rechecked_from"],"2026-12-25 00:00:00")
            self.assertEqual(rows[SOURCE]["rechecked_from"],"2026-12-29 00:00:00")
            for key,row in rows.items():
                self.assertTrue(row["complete_windows"] and row["audit"]["ok"] and row.get("manifest"))
                self.assertEqual(row["year_articles"],int(key!="npr"))
                self.assertEqual(row["until"],"2027-01-01 00:00:00")
            self.fetch.reset_mock()
            code, repeated=self.command(*args)
            self.assertEqual(code,0)
            self.assertTrue(all(call.args[1]!=gap for call in self.fetch.call_args_list))
            self.assertEqual(sum(row["year_articles"] for row in repeated if "year" in row),2)

    def test_compaction_verified_cache_only_original_can_be_reopened_and_rebuilt(self):
        key="major_news"
        folder=corpus.location(self.data,key)
        cutoff=START+corpus.DAY*40
        body="".join(str(i) for i in range(2400))
        rows=[["测试"+str(n),body,corpus.stamp(START),"甲社",""] for n in range(40)]
        rows.append(["本周通讯",body,corpus.stamp(cutoff-corpus.DAY),"甲社",""])
        with corpus.connect(self.data,key,True) as c:
            corpus.save_page(c,folder,key,*reply(key,START,cutoff,rows),
                             "2026-01-01T16:10:00+00:00",START,cutoff)
            front=c.execute("SELECT id,page,pos FROM articles WHERE pos=0").fetchone()
        originals={p:p.read_bytes() for p in (folder/"raw").glob("*/*.json.gz")}
        args=("--compact","--source",key,"--since","2026-01-01")
        with patch.object(cli.core,"now",return_value="2026-02-10T08:00:00+00:00"):
            code,result=self.command(*args)
            self.assertEqual(code,0)
            self.assertEqual(result[-1]["compaction"]["references_added"],40)
            self.assertGreater(result[-1]["compaction"]["saved_bytes"],0)
            self.assertEqual(self.command(*args)[1][-1]["compaction"]["references_added"],0)
        with corpus.connect(self.data,key) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM articles WHERE body=?",(corpus.RAW_BODY,)).fetchone()[0],40)
            self.assertEqual(c.execute("SELECT id,page,pos FROM articles WHERE pos=0").fetchone(),front)
            self.assertTrue(corpus.verify(c,folder,key=key,all_rows=True)["ok"])
        self.assertEqual({p:p.read_bytes() for p in (folder/"raw").glob("*/*.json.gz")},originals)
        self.assertEqual(reading.detail(self.data,key,front[0].hex())["content"],body)
        self.assertEqual(reading.browse(self.data,key,"2026-01-01","123")["total"],40)
        backup=self.data/"full"
        self.assertTrue(receipts.rebuild(self.data,backup,key)["audit"]["ok"])
        self.assertEqual(reading.detail(backup,key,front[0].hex())["content"],body)
        self.fetch.assert_not_called()

    def test_compaction_never_drops_cache_on_bad_raw_or_page_gaps(self):
        key="major_news"
        folder=corpus.location(self.data,key)
        args=("--compact","--source",key,"--since","2026-01-01")
        for extra in (("--run",),("--rebuild",),("--include-isolated",),("--source",SOURCE)):
            with self.subTest(extra=extra), self.assertRaises(SystemExit):
                self.command(*args,*extra)
        rows=[["通讯","".join(str(i) for i in range(900)),corpus.stamp(START),"甲社",""]]
        with corpus.connect(self.data,key,True) as c:
            corpus.save_page(c,folder,key,*reply(key,START,END,rows),"2026-01-01T00:00:01Z",START,END)
            reference=c.execute("select body from articles").fetchone()[0]
        with patch.object(cli.core,"now",return_value="2026-07-01T00:00:01Z"):
            self.assertEqual(self.command(*args,"--until","2026-04-03")[0],1)
            with patch.object(corpus,"DISK_RESERVE",10**20):
                self.assertEqual(self.command(*args)[0],1)
            raw=next((folder/"raw").glob("*/*.json.gz"))
            raw.chmod(0o600)
            raw.write_bytes(b"invalid")
            self.assertEqual(self.command(*args)[0],1)
        with corpus.connect(self.data,key) as c:
            self.assertEqual(c.execute("select body from articles").fetchone()[0],reference)
        self.fetch.assert_not_called()

    def test_verify_checkpoint_manifest_and_no_overwrite_on_error(self):
        self.populate()
        args = ("--source", SOURCE, "--since", "2026-01-01", "--verify", "--all-rows", "--manifest")
        code, result = self.command(*args)
        self.assertEqual(code, 0)
        self.assertEqual(result[0]["until"], corpus.stamp(END))
        self.assertEqual(result[0]["audit"]["rows_verified"], 2)
        self.assertTrue(result[0]["complete_windows"])
        file = self.folder/receipts.FILENAME
        original = file.read_bytes()
        code, result = self.command(*args, "--until", "2026-04-03")
        self.assertEqual(code, 1)
        self.assertTrue(result[0]["manifest_skipped"])
        self.assertEqual(file.read_bytes(), original)
        with corpus.connect(self.data, SOURCE, True) as c, c:
            c.execute("UPDATE articles SET lead='changed' WHERE pos=0")
        code, result = self.command(*args)
        self.assertEqual(code, 1)
        self.assertFalse(result[0]["audit"]["ok"])
        self.assertEqual(file.read_bytes(), original)
        self.fetch.assert_not_called()

    def test_manifest_alone_never_promotes_a_broken_raw_page(self):
        self.populate()
        args = ("--source", SOURCE, "--since", "2026-01-01", "--manifest")
        code, result = self.command(*args)
        self.assertEqual(code, 0)
        self.assertTrue(result[-1]["audit"]["ok"])
        file = self.folder/receipts.FILENAME
        last = file.read_bytes()
        raw = next((self.folder/"raw").glob("*/*.json.gz"))
        raw.chmod(0o600)
        raw.write_bytes(b"damaged")
        code, result = self.command(*args)
        self.assertEqual(code, 1)
        self.assertTrue(result[-1]["manifest_skipped"])
        self.assertEqual(file.read_bytes(), last)
        self.fetch.assert_not_called()

    def test_parallel_verification_matches_serial_and_detects_corruption(self):
        self.populate()
        args = ("--source", SOURCE, "--since", "2026-01-01", "--verify", "--all-rows")
        before = self.command(*args)
        self.assertEqual(before[0], 0)
        parallel = (*args, "--audit-processes", "2")
        self.assertEqual(self.command(*parallel), before)
        path = next((self.folder/"raw").glob("*/*.json.gz"))
        path.chmod(0o600)
        path.write_bytes(b"broken")
        code, result = self.command(*parallel)
        self.assertEqual(code, 1)
        self.assertEqual(result[0]["audit"]["broken"], [1])
        self.fetch.assert_not_called()

    def test_recheck_uses_only_observed_quiet_days_in_bounded_chunks(self):
        self.populate()
        code, result = self.command("--source", SOURCE, "--since", "2026-01-01", "--run", "--recheck-quiet")
        self.assertEqual(code, 0)
        self.assertEqual(result[-1]["until"], corpus.stamp(END))
        windows = [call.args[1:3] for call in self.fetch.call_args_list]
        self.assertEqual(len(windows), 4)
        self.assertEqual(windows[0][0], START+corpus.DAY)
        self.assertEqual(windows[-1][-1], END-corpus.DAY)
        self.assertTrue(all(hi-lo <= 28*corpus.DAY for lo, hi in windows))
        self.assertTrue(all(x[1] == y[0] for x, y in zip(windows, windows[1:])))
        self.assertEqual(len(result), 2)
        self.fetch.reset_mock()
        code, _ = self.command("--run", "--source", SOURCE, "--recheck-quiet", "--since", "2025-12-29")
        self.assertEqual(code, 1)
        self.fetch.assert_not_called()

    def test_late_issue_is_separate_and_day_is_still_pending(self):
        key = corpus.BROADCAST
        args = ("--run", "--source", key, "--include-isolated", "--today-broadcast", "--since", "2026-01-01")
        now = "2026-01-01T14:35:00+00:00"
        with patch.object(cli.core, "now", return_value="2026-01-01T14:34:59+00:00"), self.assertRaises(SystemExit):
            self.command(*args)
        self.fetch.assert_not_called()
        with patch.object(cli.core, "now", return_value=now):
            code, result = self.command(*args)
            self.assertEqual(code, 1)
            self.assertIn("未计为完整日", result[-1]["reason"])
            self.fetch.side_effect = lambda k, a, b, *rest, **kw: reply(
                k, a, b, [["20260101", "独立测试", "合成内容"]])
            code, result = self.command(*args)
        self.assertEqual(code, 0)
        self.assertEqual(result[-1]["provisional_issue"], "2026-01-01")
        with corpus.connect(self.data, key) as c:
            self.assertEqual(list(corpus.missing(c, START, START+corpus.DAY)), [(START, START+corpus.DAY)])
        code, result = self.command(*[a for a in args if a != "--today-broadcast"], "--until",
                                    "2026-01-02", "--verify", "--all-rows")
        self.assertEqual(code, 0)
        self.assertTrue(result[-1]["complete_windows"])
        self.assertEqual(result[-1]["articles"], 1)
        self.assertEqual(result[-1]["duplicates"], 1)
        self.assertTrue(result[-1]["audit"]["ok"])
        self.assertFalse((self.data/"corpus").exists())

    def test_throttling_never_speeds_up_a_low_requested_rate(self):
        for rpm in (1, 10, 80, 180):
            pace = cli.Pacer(rpm)
            for _ in range(3):
                before = pace.interval
                pace.backoff()
                self.assertGreaterEqual(pace.interval, before)

    def test_throttle_resumes_forced_overlap_at_saved_boundary(self):
        stop = START + timedelta(seconds=30)
        cursor = START + timedelta(seconds=11)
        rows = [[corpus.stamp(cursor-corpus.SECOND), "测试", "见模拟数据", None]]
        self.fetch.side_effect = [
            reply(SOURCE, START, stop, rows, True), corpus.Throttled("限频"),
            reply(SOURCE, START, cursor)]
        with patch.object(cli.Pacer, "backoff") as pause:
            code, result = self.command("--run", "--source", SOURCE, "--refresh", "--since",
                                        corpus.stamp(START), "--until", corpus.stamp(stop))
        self.assertEqual(code, 0)
        pause.assert_called_once()
        self.assertEqual([x.args[2] for x in self.fetch.call_args_list], [stop, cursor, cursor])
        self.assertEqual(result[-1]["pages"], 2)
        self.assertEqual(result[-1]["gaps"], 0)
        self.assertTrue(any(r.get("status") == "cooldown" for r in result))

    def test_publisher_checks_are_explicit_and_resumable_without_false_coverage(self):
        key = "major_news"
        until = START+corpus.SECOND
        folder = corpus.location(self.data,key)
        t = corpus.stamp(START)
        rows = [[s,"合成正文",t,p,""] for s,p in [("A","甲社"),("B","乙社"),("C","乙社")]]
        args = ("--source",key,"--since",t,"--until",corpus.stamp(until))
        for other in [("--run","--source",SOURCE), ("--run",), ("--source",key),
                      ("--run",*args,"--refresh"), ("--run",*args,"--include-isolated")]:
            with self.subTest(other=other), self.assertRaises(SystemExit):
                self.command(*other,"--reconcile-publishers")
        with corpus.connect(self.data,key,True) as c:
            for offset,items in [(0,rows[:2]),(2,rows[:1])]:
                payload,raw,data=reply(key,START,until,items,not offset)
                payload["params"]["offset"]=offset
                corpus.save_page(c,folder,key,payload,raw,data,"2026-04-02T06:00:00+00:00",
                                 START if offset else None,until if offset else None)
        target = folder/receipts.FILENAME
        target.write_text("previous manifest")
        def fetch(key,lo,hi,offset,limit,*,publisher,timeout):
            result=reply(key,lo,hi,[r for r in rows if r[3]==publisher])
            result[0]["params"]["src"]=publisher
            return result
        self.fetch.side_effect=fetch
        cmd=(*args,"--run","--reconcile-publishers","--manifest","--verify","--all-rows")
        code, result = self.command(*cmd,"--pages","1")
        self.assertEqual(code,1)
        self.assertEqual(result[-1]["unresolved_ties"],1)
        self.assertEqual(result[-1]["tie_examples"][0]["second"],t)
        self.assertEqual(result[-1]["tie_examples"][0]["raw_covered"],2)
        self.assertTrue(result[-1]["manifest_skipped"])
        self.assertEqual(target.read_text(),"previous manifest")
        code,result=self.command(*cmd)
        self.assertEqual(code,0)
        self.assertEqual(result[-1]["publisher_probes"]["articles"],1)
        self.assertEqual(result[-1]["audit"]["rows_verified"],6)
        self.assertEqual([call.kwargs["publisher"] for call in self.fetch.call_args_list],["甲社","乙社"])
        self.assertEqual(self.command(*cmd)[0],0)
        self.assertEqual(self.fetch.call_count,2)
        records=list(receipts.records(folder,key))
        self.assertEqual(sum(r["covered_from"] is not None for r in records),1)
        rebuilt=receipts.rebuild(self.data,self.data/"recovered",key)
        self.assertEqual((rebuilt["articles"],rebuilt["raw_rows"]),(3,6))
        self.assertTrue(rebuilt["audit"]["ok"])

    def test_publisher_wrong_response_does_not_advance_the_checkpoint(self):
        key = "major_news"
        until = START+corpus.SECOND
        folder = corpus.location(self.data,key)
        t = corpus.stamp(START)
        rows = [["A","人工合成",t,"甲社",""]]
        with corpus.connect(self.data,key,True) as c:
            p,raw,data = reply(key,START,until,rows)
            p["params"]["offset"]=2
            corpus.save_page(c,folder,key,p,raw,data,"2026-04-02T06:00:00+00:00",START,until)
        bad=reply(key,START,until,[["B","合成错源",t,"乙社",""]])
        bad[0]["params"]["src"]="甲社"
        self.fetch.side_effect=[bad]
        code, values=self.command("--run","--source",key,"--since",t,"--until",corpus.stamp(until),
                                 "--reconcile-publishers")
        self.assertEqual(code,1)
        self.assertIn("其他来源",values[-1]["reason"])
        with corpus.connect(self.data,key) as c:
            self.assertEqual(corpus.summary(c)["pages"],1)
            self.assertEqual(c.execute("SELECT count(*) FROM failures").fetchone()[0],1)

    def test_publisher_pagination_resumes_from_the_last_full_page(self):
        key = "major_news"
        t = corpus.stamp(START)
        until = START+corpus.SECOND
        folder = corpus.location(self.data,key)
        rows = [[s,"合成",t,"甲社",""] for s in "ABC"]
        with corpus.connect(self.data,key,True) as c:
            p,raw,data = reply(key,START,until,rows[:1])
            p["params"]["offset"]=2
            corpus.save_page(c,folder,key,p,raw,data,"2026-04-02T06:00:00+00:00",START,until)
        def fetch(key,lo,hi,offset,limit,*,publisher,timeout):
            result=reply(key,lo,hi,rows[offset:offset+2],offset==0)
            result[0]["params"].update(src=publisher,offset=offset)
            return result
        self.fetch.side_effect=fetch
        args=("--run","--source",key,"--since",t,"--until",corpus.stamp(until),
              "--reconcile-publishers","--pages","1")
        self.assertEqual(self.command(*args)[0],1)
        self.assertEqual(self.command(*args)[0],0)
        self.assertEqual([call.args[3] for call in self.fetch.call_args_list],[0,2])


    def test_low_volume_publisher_group_has_no_coverage_and_rebuilds_offline(self):
        key = "major_news"
        until = START+2*corpus.DAY
        folder = corpus.location(self.data,key)
        times = [START,START+corpus.DAY]
        rows = [[s,"合成例文",corpus.stamp(lo),"甲社",""] for lo in times for s in "ABC"]
        with corpus.connect(self.data,key,True) as c:
            for i, lo in enumerate(times):
                p,raw,page=reply(key,lo,lo+corpus.SECOND,rows[i*3:i*3+1])
                p["params"]["offset"]=2
                corpus.save_page(c,folder,key,p,raw,page,"2026-04-02T06:00:00+00:00",lo,lo+corpus.SECOND)
                corpus.save_page(c,folder,key,*reply(key,lo+corpus.SECOND,lo+corpus.DAY),
                                 "2026-04-02T06:00:00+00:00",lo+corpus.SECOND,lo+corpus.DAY)
        result=reply(key,START,times[1]+corpus.SECOND,rows)
        result[0]["params"]["src"]="甲社"
        self.fetch.side_effect=[result]
        args=("--run","--source",key,"--since",corpus.stamp(START),"--until",corpus.stamp(until),
              "--reconcile-publishers","--verify","--all-rows","--manifest")
        status, log = self.command(*args)
        self.assertEqual(status,0)
        self.assertEqual(log[-1]["articles"],6)
        self.assertEqual(log[-1]["publisher_probes"]["pages"],1)
        self.assertEqual(log[0]["checked_seconds"],2)
        self.assertEqual(self.fetch.call_args.args[1:3],(START,times[1]+corpus.SECOND))
        self.assertIsNone(list(receipts.records(folder,key))[-1]["covered_from"])
        self.assertEqual(self.command(*args)[0],0)
        self.fetch.assert_called_once()
        check=receipts.rebuild(self.data,self.data/"new",key)
        self.assertTrue(check["audit"]["ok"])
        self.assertEqual(check["audit"]["ties"],log[-1]["audit"]["ties"])

    def test_supplementary_pages_cannot_move_an_open_or_completed_cursor(self):
        key, src, ts = "major_news", "甲社", corpus.stamp(START)
        rows = [[s, "合成", ts, src, ""] for s in "ABCD"]
        for extra in ({"limit": 400}, {"end_date": corpus.stamp(START+corpus.DAY)}, {}, {"offset": 4}):
            with self.subTest(extra=extra):
                proof = corpus.SecondProof(ts)
                def observe(items, more=False, **fields):
                    params = dict(dict(start_date=ts, end_date=ts, src=src), **fields)
                    proof.merge(key, params, reply(key, START, START+corpus.SECOND, items, more)[2])
                observe(rows[:2], True)
                observe(rows[:1], **extra)
                self.assertEqual(proof.next_offset(src), 2, "补查页不能提前结束正常翻页")
                observe(rows[1:3], True, offset=2)
                self.assertEqual(proof.next_offset(src), 4, "提前查过的补查页不能替代正常末页")
                observe(rows[2:], offset=4)
                self.assertIsNone(proof.next_offset(src))
                observe(rows[:3], True, **extra)
                self.assertIsNone(proof.next_offset(src), "结束后不能因重放或交叉页重新开始")
                self.assertEqual(proof.covered, 4)

    def test_equal_global_total_cannot_hide_a_publisher_shortfall(self):
        key, src, ts = "major_news", "甲社", corpus.stamp(START)
        folder = corpus.location(self.data, key)
        until = START + corpus.SECOND
        rows = [[s, "合成", ts, src, ""] for s in "ABC"]
        with corpus.connect(self.data, key, True) as c:
            def save(items, offset, more, filtered):
                query, raw, data = reply(key, START, until, items, more)
                query["params"]["offset"] = offset
                if filtered:
                    query["params"]["src"] = src
                final = not filtered and not more
                corpus.save_page(c, folder, key, query, raw, data, "2026-04-02T06:00:00+00:00",
                                 START if final else None, until if final else None)
            save(rows[:2], 0, True, False)
            save(rows[2:], 2, False, False)
            save(rows[:2], 0, True, True)
            save(rows[1:], 2, False, True)  # A B / B C. The filtered tail says four, not three.
        manifest = folder / receipts.FILENAME
        manifest.write_bytes(b"previous")
        code, logs = self.command("--source", key, "--since", ts, "--until", corpus.stamp(until),
                                  "--manifest", "--verify", "--all-rows")
        self.assertEqual(code, 1, "出版方回执冲突时不得签发完整清单")
        self.assertEqual(logs[-1]["unresolved_ties"], 1)
        self.assertIn("出版方", logs[-1]["tie_examples"][0]["issue"])
        self.assertEqual(manifest.read_bytes(), b"previous")
        self.fetch.assert_not_called()

    def test_full_grouped_page_still_requires_single_second_confirmation(self):
        src = "测试源"
        ts = corpus.stamp(START)
        last = corpus.stamp(START+corpus.DAY)
        proof = corpus.SecondProof(ts)
        params = dict(src=src, start_date=ts, end_date=last)
        full = reply("major_news", START, START+corpus.DAY+corpus.SECOND,
                     [["甲","合成",ts,src,""]], True)[-1]
        proof.merge("major_news",params,full)
        self.assertEqual(proof.next_offset(src),0)
        self.assertIn((src,ts,last),proof.batches)
        proof.merge("major_news",dict(params,end_date=ts),full)
        self.assertEqual(proof.next_offset(src),1)

    def test_an_unseen_publisher_can_be_recovered_by_a_different_page_size(self):
        key="major_news"
        folder=corpus.location(self.data,key)
        t=corpus.stamp(START)
        until=START+corpus.SECOND
        rows=[[s,"合成内容",t,p,""] for s,p in [("A","甲社"),("B","甲社"),("C","乙社")]]
        with corpus.connect(self.data,key,True) as c:
            for offset,items in [(0,rows[:2]),(2,rows[:1])]:
                p,raw,data=reply(key,START,until,items,not offset)
                p["params"]["offset"]=offset
                corpus.save_page(c,folder,key,p,raw,data,"2026-04-02T06:00:00+00:00",
                                 START if offset else None, until if offset else None)
        def fetch(key,lo,hi,offset,limit,*,publisher,timeout):
            result=reply(key,lo,hi,rows[:2] if publisher else rows)
            if publisher:
                result[0]["params"]["src"]=publisher
            else:
                result[0]["params"]["limit"]=limit
            return result
        self.fetch.side_effect=fetch
        args=("--run","--source",key,"--since",t,"--until",corpus.stamp(until),
              "--reconcile-publishers","--verify","--all-rows")
        status, log=self.command(*args)
        self.assertEqual(status,0)
        self.assertEqual(log[-1]["articles"],3)
        self.assertEqual([call.kwargs["publisher"] for call in self.fetch.call_args_list],["甲社",None])
        self.assertEqual(self.fetch.call_args.args[4],corpus.CAP[key])
        with corpus.connect(self.data,key) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM pages WHERE covered_from IS NOT NULL").fetchone()[0],1)

    def shifted_publisher_case(self, names, reveal_at=400):
        key = "major_news"
        folder = corpus.location(self.data, key)
        t = corpus.stamp(START)
        until = START + corpus.SECOND
        rows = [[src, "合成稿件", t, src, ""] for src in ["A", *names]]
        with corpus.connect(self.data, key, True) as c:
            p, raw, data = reply(key, START, until, rows[:1])
            # The short last page suggests one more row than distinct articles.
            p["params"]["offset"] = len(rows)
            corpus.save_page(c, folder, key, p, raw, data, "2026-04-02T06:00:00+00:00", START, until)

        def fetch(k, lo, hi, offset, limit, *, publisher, timeout):
            if publisher:
                items = [r for r in rows if r[3] == publisher]
                if publisher == names[-1]:
                    items *= 2
            else:
                items = rows if limit == reveal_at else rows[:1]
            payload, raw, data = reply(k, lo, hi, items)
            payload["params"].update({"src": publisher} if publisher else {"limit": limit})
            return payload, raw, data

        self.fetch.side_effect = fetch
        return ("--run", "--source", key, "--since", t, "--until", corpus.stamp(until),
                "--reconcile-publishers", "--verify", "--all-rows")

    def test_shifted_page_finds_publisher_with_two_identical_rows_in_one_run(self):
        cmd = self.shifted_publisher_case(["B"])
        status, log = self.command(*cmd)
        self.assertEqual(status, 0)
        self.assertEqual([x.kwargs["publisher"] for x in self.fetch.call_args_list], ["A", None, "B"])
        proof = log[-1]["audit"]["ties"][0]
        self.assertEqual((proof["expected"], proof["raw_covered"], proof["indexed"],
                          proof["confirmed_duplicates"]), (3, 3, 2, 1))
        self.assertEqual(log[-1]["publisher_probes"]["articles"], 1)
        self.fetch.reset_mock()
        self.assertEqual(self.command(*cmd)[0], 0)
        self.fetch.assert_not_called()

    def test_new_publisher_stops_at_global_budget_and_resumes(self):
        cmd = self.shifted_publisher_case(["B"])
        status, log = self.command(*cmd, "--pages", "2")
        self.assertEqual((status, log[-1]["unresolved_ties"]), (1, 1))
        self.assertEqual(self.fetch.call_count, 2)
        self.assertEqual(self.command(*cmd)[0], 0)
        self.assertEqual([x.kwargs["publisher"] for x in self.fetch.call_args_list], ["A", None, "B"])

    def test_residual_page_can_also_reveal_a_publisher_with_a_duplicate(self):
        cmd = self.shifted_publisher_case(["B"], reveal_at=375)
        self.assertEqual(self.command(*cmd)[0], 0)
        self.assertEqual([x.args[4] for x in self.fetch.call_args_list], [None, 400, 350, 375, None])
        self.assertEqual(self.fetch.call_args.kwargs["publisher"], "B")

    def test_shifted_pages_probe_new_publishers_with_a_bounded_allowance(self):
        names = [f"社{i:02d}" for i in range(17)]
        cmd = self.shifted_publisher_case(names, reveal_at=350)
        status, log = self.command(*cmd)
        self.assertEqual((status, log[-1]["unresolved_ties"]), (1, 1))
        pubs = [x.kwargs["publisher"] for x in self.fetch.call_args_list if x.kwargs["publisher"]]
        self.assertEqual(pubs, ["A", *names[:16]])
        self.fetch.reset_mock()
        self.assertEqual(self.command(*cmd)[0], 0)
        self.fetch.assert_called_once()
        self.assertEqual(self.fetch.call_args.kwargs["publisher"], names[-1])

    def test_filtered_pages_can_overlap_too_and_resume_without_advancing_coverage(self):
        key = "major_news"
        t = corpus.stamp(START)
        until = START + corpus.SECOND
        folder = corpus.location(self.data, key)
        rows = [[name, "合成", t, "甲社", ""] for name in "ABCD"]
        with corpus.connect(self.data, key, True) as c:
            p, raw, data = reply(key, START, until, rows[:1])
            p["params"]["offset"] = 3
            corpus.save_page(c, folder, key, p, raw, data, "2026-04-02T06:00:00+00:00", START, until)

        def fetch(k, lo, hi, offset, limit, *, publisher, timeout):
            self.assertEqual(publisher, "甲社")
            # Ordinary pages repeat B and miss D. The first shifted page cannot
            # prove D either. A second page size exposes the final missing row.
            items = rows if limit == 350 else rows[1:3] if offset else rows[:2]
            p, raw, data = reply(k, lo, hi, items, not offset and not limit)
            p["params"].update(src=publisher, offset=offset)
            if limit:
                p["params"]["limit"] = limit
            return p, raw, data

        self.fetch.side_effect = fetch
        cmd = ("--run", "--source", key, "--since", t, "--until", corpus.stamp(until),
               "--reconcile-publishers", "--verify", "--all-rows", "--manifest")
        status, logs = self.command(*cmd, "--pages", "3")
        self.assertEqual((status, logs[-1]["unresolved_ties"]), (1, 1))
        self.assertTrue(logs[-1]["manifest_skipped"])
        with corpus.connect(self.data, key) as c:
            proof = corpus.second_proof(c, folder, key, t)
            self.assertIsNone(proof.next_offset("甲社"))
            self.assertEqual(proof.publisher_rows["甲社"], 3)
            self.assertEqual(next(cli.archive_publishers.publisher_overlaps(proof, "甲社", 4)), (0, 350))
        status, logs = self.command(*cmd)
        self.assertEqual((status, logs[-1]["articles"]), (0, 4))
        self.assertEqual([(x.args[3],x.args[4]) for x in self.fetch.call_args_list],
                         [(0, None), (2, None), (0, 400), (0, 350)])
        self.assertEqual(sum(p["covered_from"] is not None for p in receipts.records(folder, key)), 1)
        self.assertTrue(receipts.rebuild(self.data, self.data/"recovered", key)["audit"]["ok"])
        self.fetch.reset_mock()
        self.assertEqual(self.command(*cmd)[0], 0)
        self.fetch.assert_not_called()

    def test_publisher_proof_counts_only_page_multiplicity_and_skips_uncertain_tails(self):
        ts = corpus.stamp(START)
        src = "甲社"
        p = corpus.SecondProof(ts)
        params = dict(start_date=ts, end_date=ts, src=src)
        row = ["甲", "合成", ts, src, ""]
        for n in (1, 2, 1):
            p.merge("major_news", params, reply("major_news", START, START+corpus.SECOND, [row]*n)[2])
        self.assertEqual((p.publishers[src],p.publisher_rows[src],p.covered), (1,2,2))
        p = corpus.SecondProof(ts)
        publisher_page(p, src, 0, range(800), more=True)
        publisher_page(p, src, 800, range(790,957))
        overlaps = cli.archive_publishers.publisher_overlaps
        self.assertEqual(next(overlaps(p,src,1000)), (600,400))
        self.assertEqual(list(overlaps(p,src,900)), [])
        publisher_page(p, src, 800, range(790,955))
        self.assertEqual(list(overlaps(p,src,1000)), [])

    def test_large_publisher_resumes_on_unused_boundaries_in_bounded_batches(self):
        src = "甲社"
        proof = corpus.SecondProof(corpus.stamp(START))
        for start in range(0,4800,800):
            publisher_page(proof, src, start, range(start, start+800), more=True)
        publisher_page(proof, src, 4800, range(4786,4882))
        attempts = []

        def fetch(c, directory, key, proofs, offset, size, before, progress, stats, timeout, publisher=None):
            if publisher != src:
                return
            attempts.append((offset,size))
            publisher_page(proof, src, offset, range(4882,4896) if size == 375 else [], width=size)
            stats["pages"] += 1

        check = dict(second=proof.ts,expected=4896,unresolved=True)
        with patch.object(corpus,"tied_seconds",return_value=[check]), \
                patch.object(corpus,"second_proof",return_value=proof), \
                patch.object(corpus,"auxiliary_page",side_effect=fetch), \
                patch.object(cli.archive_publishers,"nearby_publishers",return_value=[]):
            for _ in range(2):
                cli.archive_publishers.reconcile(None,None,None,None,dict(pages=0),START,START+corpus.SECOND)
                if proof.covered < 4896:
                    self.assertEqual(len(attempts),48)
        self.assertEqual(proof.covered,4896)
        self.assertTrue(48 < len(attempts) <= 96)
        self.assertEqual(len(set(attempts)),len(attempts))
        self.assertEqual(attempts[-1],(0,375))

    def test_default_width_probes_cannot_change_ordinary_pagination(self):
        src = "甲社"
        proof = corpus.SecondProof(corpus.stamp(START))
        publisher_page(proof, src, 0, range(800), more=True)
        publisher_page(proof, src, 800, range(798,914))
        probes = cli.archive_publishers.publisher_overlaps
        pages = list(probes(proof, src, 916))
        self.assertEqual([offset for offset, width in pages if width is None], [400,116])
        for offset, width in pages:
            if width:
                publisher_page(proof, src, offset, [0], width=width)
        publisher_page(proof, src, 400, [0])
        self.assertEqual(list(probes(proof,src,916)),[(116,None)])
        self.assertIsNone(proof.next_offset(src))
        publisher_page(proof, src, 116, [914, 915])
        self.assertEqual(list(probes(proof,src,916)),[])

    def test_sparse_group_can_include_a_missing_adjacent_publisher(self):
        key="major_news"
        source="样本社"
        t=corpus.stamp(START)
        t2=corpus.stamp(START+corpus.DAY)
        p1,p2=corpus.SecondProof(t),corpus.SecondProof(t2)
        p1.publishers[source]=1
        p2.publishers["其他社"]=1
        with corpus.connect(self.data,key,True) as c:
            groups=list(cli.archive_publishers.grouped_requests(c,[p1,p2]))
            self.assertEqual(groups,[(source,[p1,p2]),("其他社",[p1,p2])])
            publisher_page(p1, source, 0, [0])
            self.assertNotIn(source,[s for s,_ in cli.archive_publishers.grouped_requests(c,[p1,p2])])

    def test_cross_offset_starts_are_distinct_in_bounds_and_budgeted(self):
        pages=list(cli.archive_publishers.cross_pages(1720,400))
        self.assertIn((1300,400),pages)
        self.assertIn((1750,350),list(cli.archive_publishers.cross_pages(2001,400)))
        self.assertTrue(all(0<=i<1720 and 1<=size<=400 for i,size in pages))
        self.assertEqual(len(set(pages)),len(pages))
        self.assertEqual(len(list(cli.archive_publishers.cross_pages(80000,400))),16)

    def test_remaining_pages_skip_prior_offsets_and_cover_long_seconds(self):
        more = cli.archive_publishers.remaining_pages
        seen = set(cli.archive_publishers.cross_pages(3565,400))
        remaining = list(more(3565,3564,seen))
        self.assertIn((1125,375),remaining)
        self.assertIn((350,350),list(more(3360,3359,set(cli.archive_publishers.cross_pages(3360,400)))))
        self.assertFalse(set(remaining) & seen)
        self.assertEqual(len(remaining),len(set(remaining)))
        self.assertLessEqual(len(list(more(100000,99999,set()))),48)
        for gap in (-1,0,11):
            self.assertEqual(list(more(20,20-gap,set())),[])
        self.assertEqual(list(more(3565,3564,seen|set(remaining))),[])

    def test_remaining_probes_stop_immediately_after_missing_row_is_found(self):
        key="major_news"
        folder=corpus.location(self.data,key)
        t=corpus.stamp(START)
        until=START+corpus.SECOND
        rows=[[s,"合成短文",t,p,""] for s,p in [("甲","A"),("乙","B")]]
        args=("--run","--source",key,"--since",t,"--until",corpus.stamp(until),"--reconcile-publishers")
        with corpus.connect(self.data,key,True) as c:
            p,raw,data=reply(key,START,until,rows[:1])
            p["params"]["offset"]=1
            corpus.save_page(c,folder,key,p,raw,data,"2026-04-02T06:00:00+00:00",START,until)
        def fetch(k,lo,hi,offset,limit,*,publisher,timeout):
            payload,raw,data=reply(k,lo,hi,rows if limit==375 else rows[:1])
            if publisher:
                payload["params"]["src"]=publisher
            else:
                payload["params"]["limit"]=limit
            return payload,raw,data
        self.fetch.side_effect=fetch
        status,log=self.command(*args)
        self.assertEqual(status,0)
        self.assertEqual(log[-1]["articles"],2)
        self.assertEqual([call.args[4] for call in self.fetch.call_args_list],[None,400,350,375])
        self.fetch.reset_mock()
        self.assertEqual(self.command(*args)[0],0)
        self.fetch.assert_not_called()

    def test_nearby_publisher_names_are_local_bounded_and_not_repeated(self):
        key="major_news"
        folder=corpus.location(self.data,key)
        t=corpus.stamp(START)
        proof=corpus.SecondProof(t)
        proof.publishers["已见"]=1
        publisher_page(proof, "已查", 0, [])
        with corpus.connect(self.data,key,True) as c:
            for n,src in [(1,"已见"),(1,"已查"),(2,"更近"),(-10,"更远"),(15,"太远")]:
                lo=START+n*corpus.DAY
                rows=[["测试","合成内容",corpus.stamp(lo),src,""]]
                corpus.save_page(c,folder,key,*reply(key,lo,lo+corpus.SECOND,rows),
                                 "2026-04-02T06:00:00+00:00",lo,lo+corpus.SECOND)
            self.assertEqual(cli.archive_publishers.nearby_publishers(c,proof),["更近","更远"])
            self.fetch.assert_not_called()
