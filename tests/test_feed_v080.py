"""A small set of synthetic regression pairs for ranking and fact separation."""
import copy
import unittest
from datetime import timedelta

from macro import core, feed, portfolio, release_facts, signals

AT = core.dt("2026-12-02T11:00:00+08:00")
ASSETS = {a["id"]:a for a in portfolio.baseline()["assets"]}


def post(headline, body=None, age=1, **fields):
    when = AT-timedelta(hours=age)
    obj = dict(id=core.digest([headline,body,age]),title=headline,
               date=when.date().isoformat(),released_at=when.isoformat(),
               kind="news",quote=body or headline,country="CN",source_url="https://tushare.pro/document/2",
               source_name="甲媒体",factors=signals.classify(headline),fact_status="媒体报道",
               corpus=dict(key="news-sina"))
    obj.update(fields)
    return obj


def scored(event,*ids,assets=None,topic="",mode="custom"):
    data = dict(assets=[ASSETS[i] for i in ids] if assets is None else assets,
                selection_mode=mode,topic=topic)
    e=copy.deepcopy(event)
    matches=feed.associations(e,data["assets"])
    r=feed.rank(e,data,matches,AT)
    return dict(e,matches=matches,score=r["total"],ranking=r)


class FeedCases(unittest.TestCase):
    def test_issuer_alias_boundaries_and_industry(self):
        for ident, good, bad in (
            ("AAPL","iPhone 季度出货量公布","苹果期货主力涨停"),
            ("NVDA","NVIDIA 正式发布新处理器","某公司董事长被指违反芯片出口管制"),
            ("META","Instagram 月活跃用户突破新高","网友转发商场广告"),
            ("MSFT","微软发布软件订阅计划","软件公司拟投资新项目"),
            ("300750.SZ","CATL 宣布建设工厂","CATLAND 发布报告"),
            ("00700.HK","腾讯发布财报","某游戏公司获批网络游戏产品"),
        ):
            with self.subTest(ident=ident):
                self.assertEqual(signals.mention(post(good),ASSETS[ident]),"企业点名")
                self.assertFalse(feed.associations(post(bad),[ASSETS[ident]]))
        self.assertEqual(signals.mention(post("动力电池行业销量增长"),ASSETS["300750.SZ"]),"行业点名")

    def test_context_matters_more_than_one_word(self):
        for headline in ("斯里兰卡国内生产总值增长","美联储将重新审议货币政策",
                         "日本央行宣布降息","波兰货币政策委员会讨论降息","人民银行报告数字支付规模"):
            self.assertFalse({"中国利率","中国需求"}.intersection(signals.classify(headline)))
        self.assertNotIn("美元利率",signals.classify("美联储官员谈银行监管与货币政策工作的分工"))
        self.assertIn("美元利率",signals.classify("美联储官员讨论下一次议息会议"))
        self.assertIn("美元利率",signals.classify("美国非农就业数据修订"))
        self.assertIn("中国利率",signals.classify("中国央行宣布降准"))
        self.assertFalse(feed.associations(post("多家银行下调存款利率"),[ASSETS["300750.SZ"]]))
        self.assertFalse(feed.associations(post("某某有限公司移出出口管制名单"),[ASSETS["NVDA"]]))
        self.assertEqual(signals.kind_of_story("全国居民消费价格同比上涨1%","",["中国需求"]),"数据与政策")
        self.assertEqual(signals.kind_of_story("券商下调目标点位","",["风险偏好"]),"预期或观点")

    def test_trade_scope_fund_promotions_and_rate_outlook(self):
        broad = "风险偏好"
        self.assertNotIn(broad, signals.classify("美国下调对印尼的进口关税"))
        self.assertNotIn(broad, signals.classify("韩国与欧盟商议关税调整"))
        for title in ("美国调整对华关税", "欧盟下调对中国电动车关税", "全球多国宣布关税豁免"):
            self.assertIn(broad, signals.classify(title))
        title = "越南调整关税，宁德时代披露当地项目影响"
        self.assertEqual(signals.mention(post(title), ASSETS["300750.SZ"]), "企业点名")
        promotion = post("半导体设备景气上行，甲基金旗下半导体ETF（512345）上涨")
        self.assertFalse(feed.associations(promotion, [ASSETS["688981.SH"]]))
        fund = dict(ASSETS["688981.SH"], id="512345.SH", name="甲基金旗下半导体ETF")
        self.assertEqual(signals.mention(promotion, fund), "企业点名")
        for title in ("机构年度展望，美联储或加息两次", "美联储或下调政策利率"):
            event = scored(post(title), mode="general")
            self.assertEqual(event["ranking"]["story"], "预期或观点")
            self.assertIn("正式声明", event["ranking"]["path"])
        confirmed = scored(post("美联储宣布下调联邦基金利率"), mode="general")
        self.assertGreater(confirmed["score"], event["score"])

    def test_cash_preserves_relevant_only(self):
        for title in ("国库现金定期存款利率公布","美国 CPI 同比上涨","同业存单发行规模",
                      "英国央行降息","行业周报小结居民消费","股价上涨"):
            self.assertIsNone(signals.cash_theme(post(title)))
        for title,theme in (("储蓄国债新一期发行公告","中国利率"),("存款保险政策调整","中国利率"),
                            ("银行下调大额存单利率","中国利率"),("全国居民消费价格同比上涨","中国需求"),
                            ("在岸人民币兑美元升值","人民币汇率")):
            self.assertEqual(signals.cash_theme(post(title)),theme)
            e=scored(post(title),mode="cash")
            self.assertIn("现金观察",e["ranking"]["why"])
            self.assertTrue(feed.observation(e)["counter"])

    def test_cash_rejects_unrelated_calendar_and_news_roundups(self):
        for item in (post("国民经济运行情况", kind="calendar", factors=["中国利率", "中国需求"]),
                     post("某券商获结售汇业务资格"), post("大事提醒：下周公布LPR")):
            self.assertIsNone(signals.cash_theme(item))
        self.assertEqual(signals.cash_theme(post("贷款市场报价利率公布", kind="calendar")), "中国利率")
        self.assertFalse(feed.associations(post("动力电池公司拟赴港IPO募资"), [ASSETS["300750.SZ"]]))
        self.assertTrue(feed.associations(post("宁德时代拟赴港IPO募资"), [ASSETS["300750.SZ"]]))
        self.assertEqual(signals.kind_of_story("甲公司上涨逾 2%", "", []), "行情变化")
        self.assertEqual(signals.kind_of_story("甲公司销量上涨逾 2%", "", []), "业务进展")
        for title in ("利率何时下调？", "基准情形下我国GDP增速为4%"):
            self.assertEqual(signals.kind_of_story(title, "", ["中国需求"]), "预期或观点")

    def test_lpr_rollup_respects_tenor_and_source(self):
        one = post("一年期、五年期LPR均维持不变",
                   "中国央行将一年期和五年期贷款市场报价利率（LPR）分别维持在3.70%和4.2%不变。")
        two = post("12月LPR报价出炉：5年期和1年期利率均维持不变",
                   "财联社12月2日电，12月LPR报价出炉：5年期以上LPR为4.20%，上月为4.2%。1年期LPR为3.7%，前值3.70%。",
                   source_name="乙媒体")
        brief = post("1年期与5年期以上LPR均不变", age=.1, source_name="丙媒体")
        self.assertEqual(release_facts.lpr(one), release_facts.lpr(two))
        for group in ([one, two, brief], [brief, two, one]):
            rows = feed.shortlist([scored(e, mode="cash") for e in group])
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertIn(row["quote"], [one["quote"], two["quote"]])
            self.assertEqual({row["source_name"], *row["also_reported_by"]}, {"甲媒体", "乙媒体", "丙媒体"})
            self.assertIn("存款利率", row["ranking"]["path"])
        self.assertIn("净息差", scored(two, "600036.SH")["ranking"]["path"])
        self.assertIn("重定价日", scored(two, mode="general")["ranking"]["path"])
        self.assertIn("企业借款", scored(two, "300750.SZ")["ranking"]["path"])

    def test_wire_relay_preserves_the_explicit_headline_and_counts_publishers_once(self):
        title = "1年期和5年期LPR均不变"
        levels = "5年期以上LPR为4.4%，前值4.4%。1年期LPR为3.6%，前值3.6%"
        text = "财联社12月2日讯，" + levels
        relay = post(title, text, age=.1, corpus=dict(key="major_news", characters=len(text)),
                     source_name="财联社", source_url="https://example.com/brief")
        wire = post(title, levels, source_name="财联社")
        explicit = post("1年期和5年期LPR分别为3.60%和4.40%", age=3)
        opinion = post("下月LPR可能下降", "市场判断", corpus=dict(key="major_news", characters=4))
        self.assertEqual(release_facts.lpr(relay), release_facts.lpr(wire))
        for group in ([relay, explicit, opinion, wire], [opinion, wire, explicit, relay]):
            rows = feed.shortlist([scored(x, mode="cash") for x in group])
            self.assertEqual(len(rows), 2)
            main = next(e for e in rows if e["id"] == explicit["id"])
            self.assertEqual(main["quote"], explicit["quote"])
            self.assertEqual(main["also_reported_by"], ["财联社"])
            self.assertEqual(main["ranking"]["parts"], scored(explicit, mode="cash")["ranking"]["parts"])
            other = next(e for e in rows if e["id"] == opinion["id"])
            self.assertEqual(other["ranking"]["story"], "预期或观点")
            self.assertIn("实际挂牌利率", other["ranking"]["path"])
        wrong = post("1年期和5年期LPR分别为3.65%和4.40%")
        rows = feed.shortlist([scored(e) for e in [wrong, relay]])
        self.assertTrue(all(e["status"] == "conflict" and e["score"] == 0 for e in rows))

    def test_relay_requires_full_body_named_dateline_and_both_current_rates(self):
        title = "1年期和5年期LPR均不变"
        detail = "财联社12月2日讯，1年期LPR报3.6%，上月3.6%；5年期LPR报4.4%，上月4.4%"
        def relay(text, **changes):
            base = dict(corpus=dict(key="major_news", characters=len(text)), source_name="财联社")
            base.update(changes)
            return post(title, text, **base)
        self.assertTrue(release_facts.lpr(relay(detail)))
        for text in (detail.split("，", 1)[1], detail.replace("财联社", ""),
                     detail.replace("2日", "1日"), detail.replace("2日", "12日"),
                     detail.replace("12月", "2025年12月"), detail.replace("12月", "11月"),
                     detail.replace("财联社", "新华社"), detail.replace("讯，", "讯，\n"),
                     detail.replace("上月3.6", "上月3.7"), detail.split("；")[0],
                     "财联社12月2日讯，" + title, detail + "。同时公布新政策", detail + "。预计下月调整"):
            self.assertIsNone(release_facts.lpr(relay(text)), text)
        for meta in ({}, {"characters": len(detail)+1}, {"characters": len(detail), "truncated": True}):
            self.assertIsNone(release_facts.lpr(relay(detail, corpus=dict(meta, key="major_news"))))
        self.assertIsNone(release_facts.fixing(relay("财联社12月2日讯，人民币兑美元中间价报7.1300",
            title="人民币兑美元中间价报7.1300")))

    def test_lpr_incomplete_ambiguous_and_mixed_reports_stay_separate(self):
        text = "1年期LPR为3.8%，5年期以上LPR为4.1%"
        price = post(text)
        for item in (post("更正：" + text), post("预计" + text), post("11月" + text), post("12月1日" + text),
                     post("1年期LPR为3.8%"), post("1年期LPR下调5基点，5年期LPR不变"),
                     post("1年期和5年期LPR均不变", text + "，房贷利率也变动"),
                     post(text, body=text.replace("4.1", "4.2")), post(text, body="分析" + text),
                     post(text, body="央行同步公布MLF利率"), post(text, id="long", corpus={"key":"major_news"}),
                     post(text, id="truncated", corpus={"key":"news-sina", "characters":181})):
            with self.subTest(item=item["id"]):
                self.assertIsNone(release_facts.lpr(item))
                pair = feed.shortlist([scored(price, mode="cash"), scored(item, mode="cash")])
                self.assertEqual(len(pair), 2)
                self.assertTrue(all(row.get("status") != "conflict" for row in pair))
        # Full levels alone cannot confirm a direction.
        self.assertEqual(len(feed.shortlist([scored(price), scored(post("1年期和5年期LPR均不变"))])), 2)

    def test_lpr_separate_movements_and_conflicts(self):
        release = post("1年期LPR为3.8%，上月3.9%；5年期以上LPR为4.1%，上月4.1%")
        self.assertEqual(release_facts.lpr(release).changes, (-10, 0))
        for other in ("1年期和5年期LPR均下调10个基点", "5年期和1年期LPR分别为4.2%和3.8%"):
            rows = feed.shortlist([scored(release, mode="cash"), scored(post(other), mode="cash")])
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertEqual((row["status"], row["score"], row["ranking"]["total"]), ("conflict", 0, 0))
                self.assertIn("暂停", row["ranking"]["path"])
                self.assertEqual(len(row["conflicting_sources"]), 2)
        uniform = post("1年期LPR为3.8%，上月3.9%；5年期LPR为4.1%，上月4.2%")
        alert = post("5年期和1年期LPR均下调0.1个百分点")
        self.assertEqual(len(feed.shortlist([scored(uniform), scored(alert)])), 1)

    def test_lpr_one_tenor_headline_requires_both_terms_in_same_body(self):
        title = "12月LPR报价出炉：五年期以上利率下调15个基点"
        details = "5年期以上LPR报4.05%，上月为4.20%；一年期LPR报3.6%，上月为3.6%"
        full = post(title, details)
        self.assertEqual(release_facts.lpr(full).changes, (0, -15))
        self.assertEqual(release_facts.lpr(full), release_facts.lpr(post(details)))
        for incomplete in (post(title), post(title, details.split("；")[0]),
                           post(title, "1年期LPR为3.6%，5年期LPR为4.05%"),
                           post(title.replace("五年期以上", "一年期"), details),
                           post(title.replace("15", "20"), details), post("预期" + title, details),
                           post(title, details + "，另有存款利率变化")):
            self.assertIsNone(release_facts.lpr(incomplete))

    def test_lpr_priced_moves_are_checked_against_prior_quotes(self):
        left = post("1年期和5年期LPR均下调10个基点",
                    "中国央行将1年期和5年期LPR分别从3.90%和4.2%下调至3.8%和4.1%")
        right = post("5年期和1年期LPR同步降息10BP",
                     "五年期与一年期LPR分别下调10个基点至4.1%和3.8%，上月分别为4.2%和3.9%")
        self.assertEqual(release_facts.lpr(left).changes, (-10, -10))
        self.assertEqual(release_facts.lpr(left), release_facts.lpr(right))
        for text in (left["quote"].replace("下调至", "上调至"),
                     right["quote"].replace("4.2%", "4.3%"), left["quote"]+"，另调整公布时间"):
            self.assertIsNone(release_facts.lpr(post(text)))

    def test_fixing_change_only_needs_matching_priced_evidence(self):
        plain = post("人民币兑美元中间价报7.1000")
        priced = post("人民币对美元中间价报7.1000，较上日调低12点", source_name="乙媒体")
        move = post("人民币兑美元中间价下调12点", source_name="丙媒体")
        def grouped(*items):
            return feed.shortlist([scored(e, mode="cash") for e in items])
        self.assertEqual(len(grouped(move, plain)), 2)
        self.assertEqual(len(grouped(plain, move, priced)), 1)
        opposite = grouped(move, post("人民币对美元中间价报7.1000，上调12点"))
        self.assertTrue(all(r["score"] == 0 for r in opposite))
        for text in ("离岸人民币兑美元报7.1000", "12月1日人民币对美元中间价报7.1000",
                     "预计人民币对美元中间价报7.1000", "人民币兑美元中间价报7.1000，欧元汇率回落"):
            self.assertEqual(len(grouped(priced, post(text))), 2)
        self.assertIsNone(release_facts.fixing(post(plain["title"], "人民币兑美元中间价报7.1222")))

    def test_fixing_accepts_only_identical_quote_and_calculation_note(self):
        headline = "人民币兑美元中间价报7.1130，较上日调高7点"
        note = "注：人民币中间价由中国外汇交易中心向做市商询价，将做市商报价加权平均得到。"
        wire = post(headline)
        body = headline + "。\n" + note
        other = post(headline, body, source_name="乙媒体")
        self.assertEqual(release_facts.fixing(wire), release_facts.fixing(other))
        self.assertEqual(len(feed.shortlist([scored(wire), scored(other)])), 1)
        for text in (body.replace("7.1130", "7.1220"), body.replace("调高", "调低"),
                     body.replace("询价", "询价并修订"), body.replace("每日", "昨日")+"预计调整",
                     body.replace("加权", "下调后加权"), body + "欧元汇率也上调2点。",
                     body + "\n新增其他事项", body.replace("\n", "")):
            self.assertIsNone(release_facts.fixing(post(headline, text)), text)
        self.assertIsNone(release_facts.fixing(post(headline, body,
            corpus=dict(key="news-sina", characters=200))))

    def test_currency_tables_roundups_and_local_banking_news(self):
        for title in ("2026年12月2日英镑兑换人民币汇率是多少", "2026年12月2日人民币和美元汇率转换查询",
                      "欧元兑换人民币汇率（2026年12月2日）"):
            self.assertTrue(signals.currency_lookup(title))
        for title in ("今日人民币汇率中间价发布", "人民币兑美元汇率走强（2026年12月2日）",
                      "预计欧元兑换人民币汇率（2026年12月2日）", "2026年12月2日结售汇政策调整",
                      "在岸人民币兑美元汇率（2026年12月2日）", "2026年12月2日美元兑换人民币汇率是多少，附银行政策"):
            self.assertFalse(signals.currency_lookup(title), title)
        for title, story in (("离岸人民币兑美元升破7.12", "行情变化"),
                             ("在岸人民币兑美元北京时间16:30收报7.1290", "行情变化"),
                             ("预计离岸人民币兑美元升破7.12", "预期或观点"),
                             ("人民币兑美元中间价报7.1200", "数据与政策")):
            self.assertEqual(scored(post(title), mode="cash")["ranking"]["story"], story)
        self.assertTrue(signals.NOISE.search("港股早报 | 甲公司业绩"))
        title = "马来西亚银行业协会公布本地支付指引"
        bank = ASSETS["600036.SH"]
        self.assertIsNone(signals.mention(post(title), bank))
        self.assertEqual(signals.mention(post(title + "，招商银行回应"), bank), "企业点名")
        self.assertEqual(signals.mention(post(title + "，涉及跨境支付"), bank), "行业点名")

    def test_private_weighting_currency_scope_and_priority(self):
        a,b,c=[dict(ASSETS[k],position="held",holding=100) for k in ("MSFT","META","00700.HK")]
        item=post("微软发布财报，营收增长")
        def points(rows):
            return scored(item,assets=rows)["ranking"]["parts"]["relation"]
        self.assertEqual(points([a,b]),points([a,b,dict(c,holding=10**9)]))
        self.assertGreater(points([dict(a,holding=10000),b]),points([a,b]))
        self.assertGreater(points([dict(a,weight=50),b]),points([a,b]))
        self.assertLess(points([dict(a,position="watch",weight=55),b]),points([a,b]))
        fx=post("人民币兑美元中间价报7.1280")
        normal=scored(fx,"BABA")
        raised=scored(fx,"BABA",topic="人民币汇率")
        self.assertEqual(raised["score"]-normal["score"],5)
        self.assertEqual(normal["score"],scored(fx,"BABA","09988.HK")["score"])
        self.assertLessEqual(sum(raised["ranking"]["parts"].values()),100)

    def test_tone_is_not_an_investment_direction(self):
        up=scored(post("微软发布财报，管理层乐观"),"MSFT")
        down=scored(post("微软发布财报，管理层悲观"),"MSFT")
        self.assertNotEqual(up["ranking"]["tone"],down["ranking"]["tone"])
        self.assertEqual(up["score"],down["score"])
        self.assertEqual(up["ranking"]["path"],down["ranking"]["path"])
        fresh=scored(post("微软发布财报",age=.1),"MSFT")
        old=scored(post("微软发布财报",age=25),"MSFT")
        self.assertGreater(fresh["score"],old["score"])
        long=scored(post("微软宣布新计划",corpus={"key":"major_news","characters":3400}),"MSFT")
        self.assertTrue(long["ranking"]["density"].startswith("较长"))

    def test_official_routine_and_conditional_effects(self):
        routine=post("央行开展七天逆回购",id="pboc-omo-test",kind="policy",source_url="https://www.pbc.gov.cn/")
        a=scored(routine,"600036.SH")
        b=scored(dict(routine,material_change=True),"600036.SH")
        self.assertEqual(a["ranking"]["parts"]["source"],20)
        self.assertGreater(b["score"],a["score"])
        self.assertIn("到期量",a["ranking"]["path"])
        seller=scored(post("亚马逊披露新卖家销售额同比增长"),"AMZN")
        users=scored(post("微软活跃用户数超过一万"),"MSFT")
        self.assertIn("佣金",seller["ranking"]["path"])
        self.assertIn("付费",users["ranking"]["path"])
        self.assertNotEqual(feed.observation(seller)["counter"],feed.observation(users)["counter"])

    def test_reprint_collapse_keeps_revisions_and_values(self):
        title="微软披露第三季度营业收入和利润数据"
        original=scored(post(title,"第三季度营收同比增长10%"),"MSFT")
        similar=scored(post(title,"第三季度营收同比增长10%",source_name="乙媒体",id="other"),"MSFT")
        result=feed.shortlist([copy.deepcopy(original),similar])
        self.assertEqual(len(result),1)
        self.assertEqual(len(result[0]["also_reported_by"]),1)
        for body in ("第三季度营收同比增长11%","第三季度营收同比增长10亿元","第二季度营收同比增长10%",
                     "更正：第三季度营收同比增长10%","第三季度营收环比增长10%","第三季度营收同比增长-10%"):
            other=scored(post(title,body),"MSFT")
            self.assertEqual(len(feed.shortlist([copy.deepcopy(original),other])),2,body)
        other=scored(post(title+"，更正","第三季度营收同比增长10%"),"MSFT")
        self.assertFalse(feed.similar(original,other))

    def test_fixing_reprints_conflicting_values_and_close_market(self):
        originals=[post("人民币兑美元中间价报7.1001，上调20点"),post("人民币对美元中间价报7.1001，较上日调高20点")]
        def rank(items):
            return feed.shortlist([scored(e,"BABA") for e in items])
        self.assertEqual(len(rank(originals)),1)
        for other in (post("人民币兑美元中间价报7.1111"),post("人民币兑美元中间价报7.1001，下调20点")):
            result=rank([originals[0],other])
            self.assertEqual(len(result),2)
            self.assertTrue(all(e["status"]=="conflict" and e["score"]==0 for e in result))
        self.assertEqual(len(rank([originals[0],dict(originals[0],date="2026-12-01")])),2)
        self.assertEqual(len(rank([originals[0],post("更正：人民币兑美元中间价报7.1001")])),2)
        close="在岸人民币兑美元北京时间03:00收报7.1001"
        self.assertEqual(len(rank([post(close),post(close.replace("在岸","离岸"))])),2)

    def test_diversity_is_deterministic_and_does_not_change_facts(self):
        def result(rows):
            items=feed.shortlist([scored(r,"MSFT","AMZN","META") for r in rows])
            return [(e["id"],e["score"],e["ranking"]["subject"]) for e in items[:10]]
        rows=[post("微软营收增长"+str(i)+"%") for i in range(12)]+[post("亚马逊披露业绩"),post("Meta 披露业绩")]
        one=result(rows)
        self.assertEqual(one,result(reversed(rows)))
        self.assertEqual(len({x[2] for x in one[:3]}),3)
        self.assertEqual([x[1] for x in one],sorted([x[1] for x in one],reverse=True))


    def test_fixings_never_suggest_fall_when_reported_stronger(self):
        stronger=post("人民币兑美元中间价报7.1001，上调5点")
        weaker=post("人民币兑美元中间价报7.1400，下调5点")
        for ident in ("BABA","00700.HK","300750.SZ"):
            self.assertIn("走强",scored(stronger,ident)["ranking"]["path"])
            self.assertIn("走弱",scored(weaker,ident)["ranking"]["path"])
            self.assertNotIn("走弱",scored(stronger,ident)["ranking"]["path"])
        self.assertIn("实际结算价",scored(stronger,mode="general")["ranking"]["path"])
        self.assertIn("银行的外汇卖出价",scored(stronger,mode="cash")["ranking"]["path"])
        self.assertNotIn("走弱",scored(post("人民币汇率中间价保持稳定"),"PDD")["ranking"]["path"])

    def test_distinct_claims_and_deposit_promises_have_specific_checks(self):
        for title,security,claim,counter in (
            ("多家银行揽储成本下降，净息差变化","600036.SH","净息差","贷款收益率"),
            ("腾讯接入多款创作工具","00700.HK","付费","免费试用"),
            ("阿里巴巴持股比例变化","BABA","控制权","稀释"),
            ("英伟达提供供应商融资支持","NVDA","担保方","第三方"),
            ("谷歌调整大模型编程成本","GOOGL","付费使用量","单位成本"),
            ("腾讯参股企业发布年报","00700.HK","会计处理","早已退出"),
            ("全国基础设施固定资产投资增长","600036.SH","对公贷款","财政拨款"),
        ):
            e=scored(post(title),security)
            self.assertIn(claim,e["ranking"]["path"])
            self.assertIn(counter,feed.observation(e)["counter"])
        self.assertEqual(signals.kind_of_story("美债收益率曲线为何倒挂？","",["美元利率"]),"预期或观点")
        item=scored(post("银行定期存款利率含额外贴息"),mode="cash")
        self.assertIn("合同",item["ranking"]["path"])


    def test_repo_rates_need_same_term_method_and_asof_evidence(self):
        from macro import governance
        def repo(day,table,**kw):
            record=dict(id="pboc-omo-"+day,source_name="中国人民银行",source_url="https://www.pbc.gov.cn/"+day,
                        date=day, known_at=day+"T09:00:00+08:00",quote="逆回购操作情况 期限 "+table)
            record.update(kw)
            return record
        old=repo("2026-12-01","操作利率 投标量 中标量 7天 1.50% 10亿元 10亿元 隔夜 1.25% 20亿元 20亿元")
        base=repo("2026-12-02","操作利率 投标量 中标量 7天 1.40% 50亿元 50亿元")
        def changes(a,b):
            return governance.repo_changes({a["id"]:[a],b["id"]:[b]},AT)
        self.assertEqual(len(governance.repo_rates(old["quote"])),2)
        found=changes(old,base)[base["id"]]
        self.assertEqual(found[0]["bp"],-10)
        self.assertEqual(found[0]["prior_url"],old["source_url"])
        self.assertIn("1.50% → 1.40%",governance.calendar_summary(dict(base,repo_changes=found)))
        for variation in [
            repo("2026-12-02","操作利率 投标量 中标量 7天 1.50% 70亿元 70亿元"),
            repo("2026-12-02","操作量 操作利率 14天 50亿元 1.40%"),
            repo("2026-12-02","中标量 中标利率 7天 50亿元 1.40%"),
            dict(base,source_url="https://example.com/a"),dict(base,imported=True),
            dict(base,status="conflict"),dict(base,known_at="2026-12-03T09:00:00+08:00"),
        ]:
            self.assertEqual(changes(old,variation),{})
        self.assertFalse(changes(repo("2026-11-15","操作量 操作利率 7天 20亿元 1.55%"),base))
        event=post("央行公开市场操作",id=base["id"],kind="policy",source_url=base["source_url"],
                   factors=["中国利率"],material_change=True,repo_changes=found)
        self.assertIn("LPR",scored(event,"600036.SH")["ranking"]["path"])
        self.assertIn("挂牌利率",scored(event,mode="cash")["ranking"]["path"])
