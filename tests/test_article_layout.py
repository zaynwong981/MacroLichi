import tempfile
import unittest
from unittest.mock import patch
from macro import article_layout as layout, core, demo, governance, reading
from macro.service import Service

TEXT = "说明\n隔夜逆回购操作情况\n期限\n操作利率\n投标量\n中标量\n隔夜\n1.40%\n980亿元\n960亿元\n模拟发布"
TABLE = """<p>说明</p><p>隔夜逆回购操作情况</p><table><tbody>
<tr><td><p>期限</p></td><td><p>操作利率</p></td><td><p>投标量</p></td><td><p>中标量</p></td></tr>
<tr><td><p>隔夜</p></td><td><p><span>1.</span><span>40</span>%</p></td>
<td><p>980亿元</p></td><td><p>960亿元</p></td></tr></tbody></table><p>模拟发布</p>"""


class Formats(unittest.TestCase):
    def test_exact_text_reflow_does_not_guess_missing_columns_or_units(self):
        parts = layout.format_evidence(TEXT)["parts"]
        self.assertEqual([p["kind"] for p in parts], ["text","table","text"])
        self.assertEqual([v["text"] for v in parts[1]["rows"][1]], ["隔夜","1.40%","980亿元","960亿元"])
        self.assertEqual(parts[-1]["text"], "模拟发布")
        for bad in (TEXT.replace("960亿元", ""), TEXT.replace("980亿元", "980万元"),
                    TEXT.replace("1.40%", "1.40"), TEXT.replace("中标量", "未知"),
                    TEXT.replace("模拟发布", "7天 1.4% 80亿元"), "利率 1.1% 投放量 20亿元"):
            self.assertEqual(layout.format_evidence(bad), {})
        old = "逆回购操作情况\n期限 中标量 中标利率\n7天 120亿元 1.2%\n14天 100亿元 1.30%"
        self.assertEqual(len(layout.format_evidence(old)["parts"][1]["rows"]), 3)

    def test_official_split_cells_keep_decimal_and_never_supply_a_rate(self):
        broken = "逆回购操作情况\n期限\n操作\n利率\n投标量\n中标量\n7\n天\n1.\n40\n%\n555\n亿元\n540\n亿元\n尾注"
        zero = "当日 7天期逆回购操作情况 期限 投标量 中标量 7 天 0 亿元 0 亿元 同时有其他操作。"
        for source,expected in [(broken,["7天","1.40%","555亿元","540亿元"]),
                                (zero,["7天","0亿元","0亿元"])]:
            layout_data = layout.format_evidence(source)
            self.assertFalse(layout_data["verified"])
            self.assertEqual([c["text"] for c in layout_data["parts"][1]["rows"][1]],expected)
        for bad in [broken.replace("1.","1"),broken.replace("555","55 5"),zero.replace("0 亿元","0%")]:
            self.assertFalse(layout.format_evidence(bad))

    def test_structure_spans_multiple_tables_and_inert_copy(self):
        raw = ('<article><table><tr><th rowspan="2">地区</th><th colspan="2">价格</th></tr>'
               '<tr><th>本月</th><th>上月</th></tr><tr><td>甲</td><td>8</td><td></td></tr></table>'
               '<img src="https://example.org/no"><script>not_allowed()</script>' + TABLE + '</article>')
        result = layout.format_evidence("测试", raw)
        self.assertNotIn("example.org", str(result))
        self.assertNotIn("not_allowed", str(result))
        self.assertIn("图片", result["notice"])
        first, second = [p for p in result["parts"] if p["kind"] == "table"]
        self.assertEqual(first["rows"][0][0]["rowspan"], 2)
        self.assertEqual(first["rows"][0][1]["colspan"], 2)
        self.assertEqual(first["headings"], 2)
        self.assertEqual(first["rows"][-1][-1]["text"], "")
        self.assertEqual(second["rows"][1][1]["text"], "1.40%")
        self.assertEqual(layout.format_evidence("测试", raw.replace('rowspan="2"', 'rowspan="10000"'))["parts"], [])

    def test_chart_requires_unambiguous_time_unit_and_series(self):
        monthly = "月份\t增长率（%）\n2026-07\t-0.3\n2026-06\t0.1\n2026-05\t1.7"
        plot = layout.format_evidence(monthly)["parts"][0]["chart"]
        self.assertEqual([item["value"] for item in plot["points"]], [1.7,0.1,-0.3])
        for bad in (monthly.replace("（%）", ""), monthly.replace("06","07"),
                    monthly.replace("0.1", "未披露"), monthly.replace("0.1", "1元"),
                    monthly.replace("05","04"), monthly.replace("月份","分类")):
            self.assertNotIn("chart", layout.format_evidence(bad)["parts"][0])
        table = layout.format_evidence("| 类别 | 数量 |\n| --- | --- |\n| A | 0 |")
        self.assertEqual(table["parts"][0]["rows"][1][1]["text"], "0")

    def test_saved_report_and_boundaries(self):
        with tempfile.TemporaryDirectory() as root:
            demo.prepare(root)
            svc = Service(root)
            report = svc.store.report()
            query = dict(report_id=[report["id"]],event_id=["synthetic-index"])
            result = layout.for_report(svc, query)
            self.assertEqual(len(result["parts"][1]["chart"]["points"]), 4)
            self.assertEqual(layout.for_report(svc, dict(query, version=["unknown"])), {})
            for invalid in (dict(query, url=["https://example.org"]), dict(query, report_id=[""]),
                            dict(query, event_id=["missing"])):
                with self.assertRaises(ValueError):
                    layout.for_report(svc, invalid)
            for kv in ({"status":"conflict"}, {"source_name":"新闻联播"}, {"known_at":"2030-01-01T00:00:00Z"}):
                event = dict(report["events"][0], quote=TEXT, **kv)
                self.assertFalse(layout.layout(svc.store, event, core.dt(demo.CUTOFF)))

    def test_source_must_match_entity_hash_document_and_time(self):
        with tempfile.TemporaryDirectory() as root:
            demo.prepare(root)
            svc = Service(root)
            e = dict(id="pboc-omo-2026-09-09", source_url="https://www.pbc.gov.cn/synthetic/",
                     source_name="中国人民银行", known_at=demo.CUTOFF, quote=TEXT)
            raw = '<html><div id="zoom">' + TABLE + '</div></html>'
            self.assertEqual(governance.clean_content(raw), TEXT)
            cap = governance.Capture(svc.store)
            with patch("macro.core.now",return_value="2026-09-09T10:00:00+08:00"):
                rid = cap.raw("央行公告", e["source_url"], None, raw)
                cap.row(rid,"央行公告",e["id"],core.digest(dict(url=e["source_url"],quote=TEXT)),"event",e["id"],0)
            def read(**kw):
                return layout.layout(svc.store,dict(e,**kw),core.dt(demo.CUTOFF))
            self.assertTrue(read()["verified"])
            for kwargs in (dict(imported=True),dict(id="pboc-omo-other"),dict(quote=TEXT.replace("960","950")),
                           dict(known_at="2026-09-09T09:00:00+08:00")):
                self.assertFalse(read(**kwargs)["verified"])
            with svc.store.connect() as db:
                db.execute("UPDATE raw_objects SET gzip_body=x'00'")
            self.assertFalse(read()["verified"])

    def test_corpus_reuses_only_the_saved_receipt(self):
        row = dict(sha256="sum",pos=0,page=1,fetched=demo.CUTOFF,publisher="样例")
        info = dict(sha256="sum",pos=0,page=1,key="npr",id="a"*40)
        at = core.dt(demo.CUTOFF)
        with patch.object(reading,"get_article", return_value=(row,TABLE)):
            self.assertTrue(layout._article(None,info,TEXT,at,demo.CUTOFF)["verified"])
            for change in (dict(pos=1),dict(page=2),dict(sha256="changed"),dict(key="cctv_news")):
                self.assertFalse(layout._article(None,dict(info,**change),TEXT,at,demo.CUTOFF))
