"""Local, explainable event ranking. Five signals, conservative story grouping and a diversity pass."""
import re
from datetime import date
from collections import Counter
from urllib.parse import urlparse

from . import core, release_facts, signals

OFFICIAL = {'www.pbc.gov.cn', 'www.stats.gov.cn', 'www.federalreserve.gov',
            'www.bls.gov', 'api.bls.gov', 'data.bls.gov', 'www.sec.gov', 'data.sec.gov',
            'www.bea.gov', 'www.chinamoney.com.cn'}
PATHS = {
    '中国利率': '若实际贷款利率下调，企业续贷时的利息支出可能下降。可在下次财报核对融资成本。',
    '美元利率': '若美元利率上升，未来利润折算到今天的价值可能下降。盈利改善可能抵消这部分影响。',
    '中国需求': '若需求回暖延续到企业订单，收入可能改善。还要核对利润率能否维持。',
    '人民币汇率': '若人民币走弱，外币收入折成人民币可能增加，进口成本也可能上升。需核对收支币种。',
    '风险偏好': '若投资者要求更高的风险补偿，即使盈利不变，估值也可能承压。',
}
CASH = {
    '中国利率': '若银行随后调整挂牌利率，新存或续存的利息可能变化。可在资金到期前核对同期限报价。',
    '中国需求': '若物价持续上涨，同一笔现金能买到的东西可能变少。可对照下一次物价公布与自己的主要开支。',
    '人民币汇率': '若近期有外币支出，人民币汇率会改变兑换成本。可按实际用款日核对银行牌价。',
}
KEY_EVENTS = re.compile(r'利率|降准|LPR|FOMC|非农|CPI|PCE|GDP|通胀|通货膨胀', re.I)
COMPUTE_COST = r"(?:编程|大模型|模型推理|推理服务|模型调用|API调用|云服务).{0,10}(?:成本|降价|定价|费用|价格)"
INVESTMENT = r"固定资产投资|基建投资|基础设施投资"


def source_type(event):
    host = urlparse(event["source_url"]).hostname or ""
    if event.get("example"):
        return "示例资料", 2
    if event.get("broadcast"):
        return "电视新闻整理稿", 13
    if event.get("corpus", {}).get("key") == "npr":
        return "政策转引", 15
    if event.get("corpus") and event.get("kind") == "news":
        return ("财经媒体", 13) if host not in {"tushare.pro", "api.tushare.pro"} else ("媒体快讯", 10)
    if host == "www.newyorkfed.org":
        return "官方日历转引", 17
    if host in OFFICIAL or host.endswith(".gov.cn"):
        return "官方原文", 20
    name = event["source_name"]
    if host in {"tushare.pro", "api.tushare.pro"} or "Tushare" in name:
        return "数据接口转引", 9
    if any(x in name for x in ["通讯社", "财经", "新闻", "Reuters"]):
        return "财经媒体", 12
    if any(x in name for x in ["证券", "银行", "基金"]):
        return "机构资料", 9
    return ("自媒体", 4) if "自媒体" in name else ("其他来源", 5)


def associations(event, assets):
    if event.get("sec_tickers"):
        # An EDGAR record speaks for the matching issuer, not a macro factor.
        return [dict(id=a["id"], name=a["name"], issuer=a["issuer"], basis="企业点名",
                     factors=[], confirmed=bool(a.get("confirmed"))) for a in assets
                if a["market"] == "US" and a["id"].upper().replace(".", "-") in event["sec_tickers"]]
    _, broad = core.relevance(event, assets)
    if event.get("corpus") or event.get("broadcast"):
        by_id = {a["id"]:a for a in assets}
        for m in broad:
            m["factors"] = signals.exposure(event, by_id[m["id"]], m["factors"])
        broad = [m for m in broad if m["factors"]]
    matches = {m["id"]: m for m in broad}
    for asset in assets:
        basis = signals.mention(event, asset)
        if basis:
            match = matches.setdefault(asset["id"], dict(id=asset["id"], name=asset["name"],
                issuer=asset["issuer"], factors=[], confirmed=bool(asset.get("confirmed"))))
            match["basis"] = basis
    # A company announcement mentioning the economy is not a matched story
    # about every instrument with the same broad macro tag.
    if (event.get("corpus") or event.get("broadcast")) and any(m.get("basis") for m in matches.values()):
        return [m for m in matches.values() if m.get("basis")]
    return list(matches.values())


def held(asset):
    return asset.get("position", "held" if asset.get("holding") or asset.get("weight") else "watch") == "held"


def affinity(asset, match):
    base = {"企业点名": 24, "行业点名": 17, "正文提及": 13}.get(
        match.get("basis"), 15 if match["confirmed"] else 10)
    return base


def elapsed(event, cutoff):
    stamp = event.get("released_at") or event.get("accepted_at") or event.get("scheduled_at")
    if stamp:
        return (cutoff - core.dt(stamp)).total_seconds()/3600
    if event.get("date"):
        return (cutoff.astimezone(core.CN).date() - date.fromisoformat(event["date"])).days*24
    return None


def body_length(event):
    return event.get("corpus", {}).get("characters", len(event.get("quote", "")))


def impact(event, story, age):
    headline, kind = event["title"], event.get("kind")
    if event.get("material_change") or event.get("actual") is not None or event.get("fact_status") == "修订":
        return 25
    if event["id"].startswith("pboc-omo-") or story == "例行操作":
        return 3
    if kind == "calendar":
        if age is not None and age > 0:
            return 4
        return 20 if KEY_EVENTS.search(headline) else 15
    if kind == "policy":
        return 21 if signals.DATA.search(headline) or KEY_EVENTS.search(headline) else 16
    if event.get("sec_tickers"):
        return 19
    value = {"业务进展": 19, "行情变化": 4, "预期或观点": 8, "数据与政策": 19}.get(story, 9)
    if story == "预期或观点":
        return value
    if re.search("国库现金|国库定存", headline):
        return 2
    if story != "行情变化" and signals.NUMBER.search(headline):
        value += 3
    if (story != "行情变化" and (KEY_EVENTS.search(headline) or
            re.search("净利润|净息差|指引|分红|并购|违约|监管|禁令|立案|通胀|中间价", headline))):
        value += 3
    if signals.SPECIFIC_RETAIL.search(headline):
        value -= 6
    if not event.get("quote") or "no_body" in event.get("corpus", {}).get("flags", []):
        value -= 4
    if body_length(event)>1500 and story in ("相关报道", "预期或观点"):
        value -= 2
    if age is not None and age > 24 and kind == "news":
        value -= 6
    return min(25, max(1, value))


def fx_path(headline, lead, cash=False):
    """Treat a fixing as a reference. Only use a direction explicitly stated in the report."""
    fixing = "中间价" in headline
    if cash:
        if fixing:
            return "中间价仅供参考。若要购汇，按用款日银行的外汇卖出价与手续费计算实际支出。"
        return CASH["人民币汇率"]
    identifier = lead["id"] if lead else ""
    stronger = re.search(r"人民币.{0,12}(?:走强|升值)", headline)
    weaker = re.search(r"人民币.{0,12}(?:走弱|贬值)", headline)
    if fixing and central_parity(normalized_title(headline)):
        stronger = stronger or re.search("上调|调高", headline)
        weaker = weaker or re.search("下调|调低", headline)
    if identifier == "300750.SZ":
        if stronger and not weaker:
            return "若结算时人民币也走强，外币收入折算额和进口材料成本都可能减少。核对外币净收入与套保比例。"
        if weaker and not stronger:
            return "若结算时人民币也走弱，外币收入折算额和进口材料成本都可能增加。核对外币净收入与套保比例。"
        return "汇率会同时影响海外收入和进口材料成本。对照实际结算价、外币净收入与套保比例。"
    if identifier in ("BABA", "PDD", "09988.HK", "00700.HK"):
        if stronger and not weaker:
            return "若人民币相对上市地货币走强，同一笔人民币利润折算后会增加。核对财报币种和汇兑损益。"
        if weaker and not stronger:
            return "若人民币相对上市地货币走弱，同一笔人民币利润折算后会减少。核对财报币种和汇兑损益。"
        return "人民币利润折成上市地货币后会随汇率变化。核对报表币种、外币成本和汇兑损益。"
    if fixing:
        return "中间价是当日参考。先对照在岸成交价和实际结算价，再看外币收入与进口成本相抵后的净影响。"
    return "外币收入和进口成本可能同时变化。核对实际结算价、收支币种和套期保值比例。"


def path_for(event, factor, theme, lead, story):
    """Conditional checks attached to the claim, not a forecast inferred from tone."""
    headline = event["title"]
    if event.get("status") == "conflict":
        return "先核对相互冲突的来源，当前暂停判断。"
    if event.get("sec_tickers"):
        if event.get("form", "").endswith("/A"):
            return "这是修订文件。先核对修订说明，再与原申报逐项比较。"
        if event.get("form") in ("8-K", "6-K"):
            return "打开申报原件，核对事项发生日和附件，再判断是否改变现金流或经营预期。"
        return "申报索引未列出财务结果。查原件的收入、经营现金流和风险因素，按相同报告期比较。"
    if event.get("fed_statement"):
        return "对照上次声明，分清本次目标利率区间与未来政策措辞，再核对企业的美元融资期限。"
    if event["id"].startswith("us-fed-bcreg"):
        return "先确认提案或终稿、适用银行与生效时间，再核对资本约束和信贷成本。"
    if factor == "中国利率" and release_facts.lpr(event):
        if theme:
            return "LPR 是贷款报价，存款利率由银行另行公布。续存前核对同期限挂牌利率和提前支取条件。"
        if lead and "银行" in lead["name"]:
            return "贷款收益取决于重定价进度和合同加点。对照新增贷款定价与存款成本，再看净息差。"
        if lead:
            return "企业借款利息取决于合同采用的报价期限和加点。核对浮动利率借款占比与重定价日。"
        return "浮动利率房贷按合同约定的日期重定价。核对适用哪一期 LPR、合同加点和下次重定价日。"
    if factor == "中国利率" and story == "预期或观点" and release_facts.LPR.search(headline):
        if theme:
            return "市场对 LPR 的预期不能确定续存利率。到期前核对银行实际挂牌利率和用款日期。"
        return "这是对贷款报价的市场判断。先核对正式公布的两档 LPR，再看实际贷款的重定价安排。"
    if event.get("repo_changes"):
        if theme:
            return "银行间利率变化未必同步到个人存款。到期前核对同期限挂牌利率和提前支取条件。"
        return "先看同期限资金利率是否跟随，再核对下一次 LPR 和贷款重定价日。企业实际融资成本可能滞后。"
    if re.search("国库现金|国库定存", headline):
        return "这笔存款面向银行。先看同业资金价格，再查个人存贷款挂牌利率是否跟随变化。"
    if story == "例行操作" or event["id"].startswith("pboc-omo-") and not event.get("material_change"):
        return "操作量只反映当日投放。对照到期量和银行间资金利率，再判断资金松紧。"
    if theme:
        if theme == "人民币汇率":
            return fx_path(headline, None, cash=True)
        if theme == "中国利率" and "贴息" in headline:
            return "先看合同和银行正式报价。口头承诺的额外贴息可能无法兑现，核对实际计息规则与到账记录。"
        if theme == "中国利率" and "存款保险" in headline:
            return "先核对机构和产品是否纳入存款保险。再合并本息，按同一家投保机构核对偿付限额。"
        if theme == "中国利率" and "储蓄国债" in headline:
            return "核对期限和付息方式。若提前用钱，先查提前兑取的利息扣减和手续费。"
        if theme == "中国利率" and "美元" in headline:
            return "先确认是否确实要用美元。若最终换回人民币，汇差和换汇费用可能抵消利息。"
        if theme == "中国利率" and re.search("存款|存单|揽储", headline):
            return "到期前对照同期限挂牌利率，核对起存金额、提前支取计息和实际用钱日期。"
        return CASH[theme]
    if lead and lead.get("basis"):
        for pattern, path in (
            ("商保试点|车险试点", "若试点改变车险价格，购车和使用成本可能变化。先核对试点地区、适用车型与实际保费。"),
            ("持股比例|股权比例", "持股比例变化可能来自交易或股本变动。先查权益披露，核对交易金额与控制权是否变化。"),
            ("入股|参股", "参股企业的业务增长能否影响上市公司，取决于持股比例和会计处理。核对出资金额、持股时间与权益披露。"),
            (COMPUTE_COST, "用户使用成本和服务商的利润可能不同步。对照每次调用的成本、实际收费和付费使用量。"),
            ("供应商融资", "先确认公司是出资方、担保方还是供应商。查看授信条款、回款安排和最大风险敞口。"),
            ("创作工具|上线.{0,6}工具", "接入工具数不等于付费用户数。看活跃用户、付费转化率和每位用户的服务成本。"),
            ("尚存不确定|拟增资|拟收购|拟投资", "交易尚未落地，资金占用取决于最终对价。先核对审批节点、出资比例和付款条件。"),
            ("卖家.{0,6}销售额|成交总额|GMV", "卖家成交增长能否带动平台收入，还要看收费比例和补贴。对照下一季佣金与履约成本。"),
            ("活跃.{0,5}用户|用户数|用户突破|上线.{0,6}工具|创作工具", "使用量增长要转成付费收入，才可能改善盈利。关注付费率、续费率和服务成本。"),
            ("工厂|产线|投产|新建产能", "新增产能会先带来设备和用工成本。核对投产进度、产能利用率和实际出货。"),
            ("净息差|贴息|揽储|大额存单|定期存款", "如果揽储成本下降得比贷款收益率更快，息差压力会减轻。对比下季存款成本与净息差。"),
            ("净息差|存款利率|贷款利率|LPR", "贷款收益率若先于存款成本下行，银行息差会承压。看下季净息差和存款成本。"),
            ("销售额|销量|交付|用户|订单|装机量|中标|合同", "业务量增长能否转成利润，取决于单价和履约成本。对照下期收入与毛利率。"),
            ("营收|净利润|财报|盈利|亏损|利润率|业绩", "先分清主营业务和一次性损益，再对照经营现金流，判断利润变化能否延续。"),
            ("监管|调查|反垄断|处罚|禁令|管制|关税|制裁|整改|立案|安全事件", "核对监管文件涉及的业务、地区和生效时间。再查公司披露的收入占比与合规成本。"),
            ("分红|派息|回购|增持|减持", "核对公告中的金额、期限和实际执行进度，再看现金流与股本如何变化。"),
            ("收购|并购|融资|资本开支|付款条件|增资", "先查交易条款、付款时间和资金来源，再对照现金流与负债变化。"),
            ("涨价|提价|降价|成本|碳酸锂", "对照采购价、售价和库存周期，观察成本变化能否传导到毛利率。"),
            ("发布|量产|上线|投产|推出", "新产品对收入的影响取决于付费和交付进度。关注订单、实际出货和毛利率。"),
        ):
            if re.search(pattern, headline, re.I):
                return path
        if story == "行情变化":
            return "先与同一时段的行业指数比较，再查公司公告，区分板块波动和公司自身变化。"
        if story == "预期或观点":
            return "这条消息仍有待证实。核对公司公告和交易条款，再判断是否影响收入或现金流。"
        return "核对公司披露涉及的业务和影响范围，再看下一份公告能否确认收入或成本变化。"
    if factor == "中国利率" and signals.LOCAL_SAVINGS.search(headline):
        if lead and "银行" in lead["name"]:
            return "高息存单只影响部分负债。核对实际发行量和到期续存比例，再看整体存款成本与净息差。"
        return "单款产品的最高利率未必适用于一般储户。对照同期限挂牌利率、起存金额和提前支取规则。"
    if factor == "中国需求" and signals.CASH_BUYING.search(headline):
        return "价格上涨也可能来自供给收缩。对照分项价格和实际消费量，再判断企业能否提高售价。"
    if factor == "风险偏好" and re.search("关税|出口管制",headline):
        return "核对适用的商品、贸易方向和执行日期。只有涉及相关市场的收入或成本才会直接受影响。"
    if factor == "中国需求" and signals.HOUSING.search(headline) and lead and "银行" in lead["name"]:
        return "房价变化会影响抵押物价值，按揭需求还和成交量有关。对照地区贷款余额、逾期率和抵押率。"
    if factor == "中国需求" and lead and "银行" in lead["name"] and re.search(INVESTMENT, headline):
        return "投资项目可能带来中长期贷款需求。先核对项目资金来源，再看银行对公贷款投放、定价和回款情况。"
    if factor == "中国需求" and lead and "银行" in lead["name"]:
        return "消费回暖若带动刷卡和借款，零售业务收入可能增加。对照信用卡交易额、贷款余额和逾期率。"
    if factor == "中国利率" and lead and ("银行" in lead["name"] or lead["id"] == "600036.SH"):
        return "贷款利率若比存款成本降得快，银行息差可能收窄。可在下次财报核对净息差。"
    if factor == "中国需求" and signals.HOUSING.search(headline):
        return "房价指数反映成交价格变化。结合所在城市、住宅类型和成交量核对，不能据此估算单套住房价值。"
    if factor == "美元利率" and story == "预期或观点":
        if signals.REMARKS.search(headline):
            return "这是个人表态。看短期美债收益率是否变化，再同下一次美联储决议和会议纪要对照。"
        return "利率预期会影响估值。先看美债收益率是否跟随变化，再与美联储正式声明对照。"
    if factor == "美元利率" and re.search("CPI|PPI|PCE|非农|就业|通胀", headline, re.I):
        return "若通胀或就业数据推高利率预期，估值可能承压。核对公布值与美债收益率的反应。"
    if factor == "人民币汇率":
        return fx_path(headline, lead)
    if factor == "美元利率" and "曲线" in headline:
        return "长短期美债收益率变化可能方向不同。分开核对两年期和十年期收益率，再看企业融资成本。"
    return PATHS.get(factor, "核对公告涉及的业务和生效条件，再观察后续披露。")


def rank(event, profile, matches, cutoff):
    by_id = {a["id"]: a for a in profile["assets"]}
    mode = profile.get("selection_mode", "all")
    factors = event["factors"]
    theme = signals.cash_theme(event) if mode == "cash" else None
    def relation_score(match):
        asset = by_id[match["id"]]
        score = affinity(asset, match)
        if held(asset):
            score += 6
            if asset.get("weight") is not None:
                score += min(5, round(float(asset["weight"]) / 10))
            elif asset.get("holding"):
                total = sum(float(a.get("holding") or 0) for a in by_id.values()
                            if held(a) and a["currency"] == asset["currency"])
                if total:
                    score += round(5 * asset["holding"] / total)
        return min(35, score)
    matches.sort(key=lambda m: (-relation_score(m), m["id"]))
    lead = matches[0] if matches else None
    title = event["title"]
    category = ("企业" if any(m.get("basis") in ("企业点名", "正文提及") for m in matches)
                else "行业" if any(m.get("basis") == "行业点名" for m in matches)
                else "宏观" if factors or event.get("kind") in ("policy", "calendar") else "市场")
    story = signals.kind_of_story(title, event.get("quote", ""), factors)
    if event.get("sec_tickers"):
        story = "公司申报"
    if event.get("repo_changes"):
        story = "同期限利率变化"
    elif event.get("kind") == "calendar":
        story = "日程" if event.get("actual") is None else "公布值"
    elif release_facts.lpr(event):
        story = "数据与政策"
    relation = relation_score(lead) if lead else 0
    if theme:
        relation = 32 if theme == "中国利率" else 27 if theme == "中国需求" else 24
    elif not lead and mode == "general":
        relation = 16 if factors else 4
        if signals.MARKET.search(title):
            relation += 3
    source, quality = source_type(event)
    age = elapsed(event, cutoff)
    importance = impact(event, story, age)
    if age is None:
        timing = 0
    elif event.get("kind") == "calendar":
        timing = max(0, 15-round(abs(age)/9)) if age <= 0 else max(0, 4-round(age/4))
    else:
        half = 3 if story == "行情变化" else 36 if event.get("kind") == "policy" else 10
        timing = round(15 * 2**(-abs(age)/half), 2)
    preference = profile.get("topic") in factors
    parts = dict(relation=relation, importance=importance, source=quality,
                 timing=timing, preference=5 if preference else 0)
    conflict = event.get("status") == "conflict"
    total = 0 if conflict else round(sum(parts.values()), 2)
    basis = lead.get("basis", "主题匹配") if lead else "现金观察" if theme else "市场概览"
    shared = (lead["factors"] if lead else factors) or factors
    factor = theme or (profile.get("topic") if profile.get("topic") in shared else next(iter(shared), None))
    if lead:
        why = ("持有" if held(by_id[lead["id"]]) else "关注") + "的" + lead["name"]
        if lead.get("basis"):
            why += " · " + basis
        elif factor:
            more = len({m["issuer"] for m in matches}) - 1
            why += " · " + factor + (f" · 另关联 {more} 家" if more else "")
    else:
        why = basis + " · " + ({"中国利率": "续存利息", "中国需求": "购买力",
                                 "人民币汇率": "换汇成本"}.get(theme) or factor or category)
    path = path_for(event, factor, theme, lead, story)
    if conflict:
        why += " · 来源数值有分歧"
    tone_up = bool(re.search("乐观|提振信心|看好", title.replace("不容乐观", "")))
    tone_down = bool(re.search("悲观|担忧|不容乐观", title))
    change = ("来源冲突" if conflict else "原值修订" if event.get("fact_status") == "修订"
              else "已有公布值" if event.get("actual") is not None else story)
    subject = ("issuer:" + lead["issuer"]) if lead and lead.get("basis") else (factor or category)
    return dict(total=total, parts=parts, version=core.RULE_VERSION, why=why, basis=basis,
                path=path, subject=subject, story=story, factor=factor,
                strength="待核验" if conflict or not lead else "直接关联" if basis == "企业点名" else "初步关联",
                change=change, category=category, source=source,
                tone="悲观" if tone_down and not tone_up else "乐观" if tone_up and not tone_down else "未判明" if tone_up else "中性或未表态",
                density=("精简" if body_length(event) <= 240 else "较长") + (" · 重点" if importance >= 18 else " · 常规"))


PUNCTUATION = re.compile(r"[^\w.%]+")
DIRECTION = re.compile(r"上调|下调|增加|减少|增长|下滑|上升|下降|上涨|下跌|升值|贬值|加息|降息|修订|否认|辟谣|澄清|不变|维持|亏损|盈利|增持|减持|提价|降价|获批|驳回|下行|上行")


def normalized_title(title):
    text = re.sub(r"^(?:财联社|新华社|新浪财经|据媒体报道)\d*月?\d*日?电[，,:：]?", "", title)
    text = PUNCTUATION.sub("", text.casefold().replace("％", "%")).strip(".").replace("超过", "超")
    if "中间价" in text:
        text = re.sub("较上日|较前一交易日|较上一交易日|较昨日|较前日", "", text)
        text = text.replace("调高", "上调").replace("调低", "下调")
    return text


def central_parity(title):
    # "报 6.70 ... 上一交易日为 6.71" and "报 6.70" describe the same fixing.
    # Different current quotes or dates can never be folded together.
    return re.search(r"人民币(?:兑|对)美元(?:汇率)?中间价(?:报|为|定为)?(\d+\.\d+)", title)


# Keep releases with different numbers, units, periods or confirmations separate.
# Only merge same-day quotes from the same market with the same precise timestamp.
REVISION = re.compile(r"更正|修正|修订|否认|辟谣|澄清|传闻|预期|预计|预测|拟|不再|尚未|暂停|取消|未能|未获|不会|不予|并非|没有|不实|传出|不变|维持")
QUANTITY = re.compile(r"[+−-]?\d+(?:[.,]\d+)*(?:%|个百分点|亿元|亿股|万美元|万元|万股|万|亿|美元|元|基点|点|年|月|日|季度|台|吨|家|倍|辆|bp)?", re.I)
SESSION = re.compile(r"(在岸|离岸)人民币[兑对]美元(?:（?(?:CNY|CNH)）?)?北京时间(\d{1,2}:\d{2})收报(\d+\.\d+)", re.I)
REFERENCE = re.compile(r"去年|今年|明年|上季|下季|本季|[一二三四]季度|[上下]半年|[上本下]月|前值|初值|终值|同比|环比")


def fact_markers(text):
    text = text.replace("％", "%").replace("−", "-")
    return (tuple(QUANTITY.findall(text)), tuple(DIRECTION.findall(text)),
            tuple(REVISION.findall(text)), tuple(REFERENCE.findall(text)),
            tuple(re.findall("在岸|离岸|新建商品住宅|新房|二手房|二手住宅|上海|深圳|北京|广州|日元|欧元|港元|人民币|美元",text)))


def close_key(e):
    if (e.get("kind") != "news" or not e.get("corpus") or e.get("status") == "conflict"
            or e.get("fact_status") != "媒体报道"):
        return None
    text = e["title"]+" "+e.get("quote", "")[:140]
    if REVISION.search(text) or REFERENCE.search(text) or re.search("昨日|上周|回顾|预测", text):
        return None
    if "中间价" in text or release_facts.LPR.search(text):
        return None
    close = SESSION.search(re.sub(r"\s+","", text))
    if close:
        return ("close", e.get("date"), *close.groups())
    return None


def body_facts(e):
    return e["_facts"] if "_facts" in e else fact_markers(e.get("quote", ""))


def signature(e):
    if e.get("sec_tickers") or e["id"].startswith("us-fed-"):
        return ("official", e["id"])
    if e.get("kind") not in ("news", "policy") or e.get("status") == "conflict":
        return (e["id"],)
    title = normalized_title(e["title"])
    close = close_key(e)
    if close:
        return close
    if "中间价" in title or release_facts.LPR.search(e["title"]):
        # A forecast, revision, different term or mixed story failed the strict
        # release parser. Never let the looser title deduper undo that decision.
        return (e.get("date"), e["id"])
    extra = e.get("quote") if not e.get("corpus") or len(title)<12 else body_facts(e)
    return (e.get("date"), title, e.get("reference"), e.get("actual"), e.get("unit"),
            e.get("basis"), e.get("status"), e.get("rate"), e.get("amount"), e.get("effective_at"),
            e.get("fact_status"), e.get("ranking", {}).get("subject"), extra, fact_markers(e["title"]))


def similar(a, b):
    if not a.get("corpus") or not b.get("corpus") or a["kind"] != "news" or b["kind"] != "news":
        return False
    if a["date"] != b["date"] or a["ranking"]["subject"] != b["ranking"]["subject"]:
        return False
    if any(e.get("status") == "conflict" or close_key(e) or "中间价" in e["title"]
           or release_facts.LPR.search(e["title"]) for e in (a, b)):
        return False
    if any(a.get(k) != b.get(k) for k in ("reference", "actual", "unit", "basis", "fact_status")):
        return False
    ta, tb = normalized_title(a["title"]), normalized_title(b["title"])
    if min(len(ta), len(tb)) < 12 or fact_markers(a["title"]) != fact_markers(b["title"]):
        return False
    if body_facts(a) != body_facts(b):
        return False
    # A shared substring with a different named subject can be a separate release.
    if ta in tb or tb in ta:
        return (min(len(ta),len(tb))/max(len(ta),len(tb))>=.75
                and a["ranking"]["category"]=="企业") or ta==tb
    if a["ranking"]["category"] != "企业":
        return False
    aa, bb = ({t[i:i+2] for i in range(len(t)-1)} for t in (ta, tb))
    return len(aa & bb) / max(1, len(aa | bb)) >= .78


def angle(e):
    """Additional detail remains searchable. Repeated product coverage loses priority."""
    r = e.get("ranking", {})
    if r.get("category") not in {"行业","企业"}:
        return None
    title = e["title"].lower()
    tokens = re.findall("[a-z]{4,}", title)
    if not tokens:
        return None
    return r["subject"], max(tokens, key=len), r["story"]


def group_releases(events, order, lpr_evidence):
    """Pick a complete dispatch for each unambiguous release, never combine its fields."""
    by_day = {}
    for e in events:
        if (fact := release_facts.fixing(e)):
            name = "人民币中间价"
        elif (fact := release_facts.lpr(e)):
            name = "两档 LPR"
        else:
            continue
        by_day.setdefault((name, e["date"]), []).append((fact, e))
    omitted = set()
    for (name, day), group in by_day.items():
        priced = [(f, e) for f, e in group if f.levels is not None]
        official = lpr_evidence.get(day) if name == "两档 LPR" and priced else None
        if len(group) < 2 and not official:
            continue
        levels = {f.levels for f, _ in priced}
        if official:
            levels.add(official[0])
        changes = {f.changes for f, _ in group if f.changes is not None}
        if len(levels) <= 1 and len(changes) <= 1:
            if not priced:
                continue
            # Prefer a headline showing the actual release without opening the
            # article. Keep the score, source and evidence of that one report.
            def presentation(e):
                title = e["title"].replace("％", "%")
                explicit = (len(re.findall(release_facts.RATE, title)) >= 2
                            if name == "两档 LPR" else bool(central_parity(normalized_title(title))))
                return not explicit, order(e)
            primary = min((e for _, e in priced), key=presentation)
            if official:
                primary["lpr_check"] = official[1]
            corroborated = {f.changes for f, _ in priced if f.changes is not None}
            sources = set(primary.get("also_reported_by", []))
            for fact, e in group:
                if e is primary or (fact.levels is None and fact.changes not in corroborated):
                    continue
                sources.update([e["source_name"], *e.get("also_reported_by", [])])
                omitted.add(id(e))
            sources.discard(primary["source_name"])
            if sources:
                primary["also_reported_by"] = sorted(sources)[:10]
            continue
        # Keep the minority value visible even if many outlets repeat the first one.
        distinct = {}
        for fact, e in sorted(group, key=lambda item: order(item[1])):
            distinct.setdefault(fact, e)
        sources = [dict(source_name=e["source_name"], source_url=e["source_url"],
                        quote=e.get("quote") or e["title"]) for e in list(distinct.values())[:10]]
        if official and any(f.levels != official[0] for f, _ in priced):
            sources.insert(0, official[1])
        for _, e in group:
            e.update(status="conflict", fact_status="来源冲突", phase="来源冲突", score=0,
                     evidence_strength="不足", conflicting_sources=sources)
            r = e["ranking"]
            r.update(total=0, change="来源冲突", strength="待核验", path=f"先核对{day}的{name}，当前暂停判断。",
                     why=r["why"]+" · 来源数值有分歧")
    return [e for e in events if id(e) not in omitted]


class _Diversity:
    """The same counters score the candidates and explain an already saved order."""
    def __init__(self):
        self.subjects = Counter()
        self.categories = Counter()
        self.angles = set()
        self.titles = set()

    def costs(self, ranking, title, perspective, revised):
        subject, category = ranking.get("subject"), ranking.get("category")
        return (
            min(32, self.subjects[subject] * 11) if subject else 0,
            7 * max(0, self.categories[category] - 2) if category in ("企业", "行业") else 0,
            16 if perspective in self.angles else 0,
            35 if title in self.titles and not revised else 0,
        )

    def accept(self, ranking, title, perspective):
        if ranking:
            self.subjects[ranking["subject"]] += 1
            self.categories[ranking["category"]] += 1
            if perspective:
                self.angles.add(perspective)
        self.titles.add(title)


def explain_order(events):
    """Annotate display copies only. Never infer a breakdown for old rules or mismatched totals."""
    prior = _Diversity()
    for event in events:
        r = event.get("ranking") or {}
        if r.get("version") != core.RULE_VERSION or not all(k in r for k in ("subject", "category", "story")):
            break
        title, perspective = normalized_title(event["title"]), angle(event)
        costs = prior.costs(r, title, perspective, event.get("fact_status") == "修订")
        base = r.get("base_score")
        if isinstance(base, (int, float)):
            final = max(0, round(base - sum(costs), 2))
            if final == r.get("total") and round(base - final, 2) == r.get("diversity_penalty"):
                keys = ("subject", "category", "product", "title")
                event["ranking"] = dict(r, repeat_costs=dict(zip(keys, costs)))
        prior.accept(r, title, perspective)


def shortlist(events, *, lpr_evidence=None):
    """Greedy rerank of the first ten. Repeated subjects cost attention, not credibility."""
    def order(e):
        stamp = e.get("released_at") or e.get("accepted_at") or e.get("scheduled_at")
        return -e["score"], -(core.dt(stamp).timestamp() if stamp else 0), e["id"]
    events = group_releases(events, order, lpr_evidence or {})
    unique, publishers = {}, {}
    for e in sorted(events, key=order):
        key = signature(e)
        unique.setdefault(key, e)
        publishers.setdefault(key, set()).update([e["source_name"], *e.get("also_reported_by", [])])
    remaining = list(unique.values())
    for key, e in unique.items():
        if len(publishers[key]) > 1:
            e["also_reported_by"] = sorted(publishers[key] - {e["source_name"]})[:10]
    prior, picked = _Diversity(), []
    titles = {id(e): normalized_title(e["title"]) for e in remaining}
    perspectives = {id(e): angle(e) for e in remaining}
    while remaining and len(picked) < 10:
        def adjusted(e):
            penalty = sum(prior.costs(e.get("ranking", {}), titles[id(e)], perspectives[id(e)],
                                      e.get("fact_status") == "修订"))
            return max(0, round(e["score"] - penalty, 2))
        # Ties inherit the stable publication-time and ID order established above.
        best = max(range(len(remaining)), key=lambda i: adjusted(remaining[i]))
        e = remaining.pop(best)
        original, e["score"] = e["score"], adjusted(e)
        r = e.get("ranking", {})
        if r:
            r.update(base_score=original, diversity_penalty=round(original-e["score"], 2), total=e["score"])
        prior.accept(r, titles[id(e)], perspectives[id(e)])
        picked.append(e)
        merged = set(e.get("also_reported_by", []))
        keep = []
        for other in remaining:
            if similar(e, other):
                merged.update([other["source_name"], *other.get("also_reported_by", [])])
            else:
                keep.append(other)
        if merged:
            e["also_reported_by"] = sorted(merged - {e["source_name"]})[:10]
        remaining = keep
    for e in picked:
        e.pop("_facts", None)
    return picked + remaining

def observation(event):
    """Use the same claim on the card and in the detail, with one countercondition."""
    ranking = event["ranking"]
    title = event["title"]
    clauses = ranking["path"].rstrip("。").split("。")
    counter = None
    if ranking["basis"] == "现金观察":
        counter = {
            "中国利率": "已存入的定期存款通常按存入时的合同计息，提前支取可能改变实际收益。",
            "人民币汇率": "若收支都以人民币结算，短期汇率波动不会直接改变账户余额。",
            "中国需求": "个人日常开支的结构可能与居民消费价格指数的权重不同。",
        }.get(ranking["factor"])
        if "储蓄国债" in title:
            counter = "若资金能持有至到期，提前兑取条件对本次收益的影响较小。"
        elif "存款保险" in title:
            counter = "即使通过同一家银行购买，理财和基金也不属于被保险存款。"
        elif "美元" in title and ranking["factor"] == "中国利率":
            counter = "若之后直接用美元支付，换回人民币的汇率风险会减小。"
    elif ranking["basis"] in ("企业点名", "行业点名", "正文提及"):
        for pattern, note in (
            ("商保试点|车险试点", "若仅少数地区或车型适用，整体销量可能几乎不变。"),
            ("持股比例|股权比例", "如果是被动稀释，持股数量和现金流可能没有变化。"),
            ("入股|参股", "若持股很少或早已退出，标的公司的经营变化对当期收益影响可能有限。"),
            (COMPUTE_COST, "如果服务降价幅度超过单位成本降幅，使用量增长也未必能改善利润。"),
            ("供应商融资", "若融资责任由第三方承担，公司的实际资金占用可能很低。"),
            ("存款|息差|揽储|贴息", "若贷款收益率下降更快，节省的揽储成本可能无法抵消利息收入下降。"),
            ("卖家|交易额|GMV", "若佣金率下降或补贴增加，成交增长也可能没有带来更多利润。"),
            ("活跃|用户|创作工具", "免费试用或一次性活动也能推高使用量，留存和付费可能没有变化。"),
            ("工厂|产线|投产", "若新产能只是替代旧工厂，实际出货量可能没有增加。"),
            ("监管|管制|处罚|立案|禁令|制裁|关税", "若产品型号、经营地区或合约享有豁免，实际影响可能较小。"),
            ("收购|增资|并购", "若审批推迟、终止交易或条款改变，资金需求也会变化。"),
            ("销量|销售|订单|合同|签约|装机", "若降价换量、交付推迟或回款变慢，经营现金流未必改善。"),
            ("业绩|财务|净利|营收", "资产处置、汇兑和税率变动都可能造成一次性损益。"),
        ):
            if re.search(pattern, title, re.I):
                counter = note
                break
    else:
        counter = {
            "中国需求": "如果订单来自提前备货或补贴，需求回升可能无法延续。",
            "中国利率": "若合同采用固定利率或尚未到重定价日，当期利息支出可能不变。",
            "美元利率": "若市场已经消化这次变化，或盈利预期同步改善，估值反应可能有限。",
            "人民币汇率": "同币种成本、远期合约和自然对冲都可能减少净影响。",
            "风险偏好": "若盈利预期同步改善，估值压力可能被抵消。",
        }.get(ranking.get("factor"))
        if event.get("repo_changes"):
            counter = "即使操作利率改变，贷款报价和企业实际利息也可能暂时不动。"
        elif ranking["story"] == "例行操作":
            counter = "若投放量只覆盖到期资金，银行体系的净流动性可能基本不变。"
        elif ranking["factor"] == "中国利率" and signals.LOCAL_SAVINGS.search(title):
            counter = ("若新发规模很小，银行整体资金成本可能变化有限。" if "银行" in ranking["why"]
                       else "未到期的存款通常仍按原合同计息。")
        elif ranking["factor"] == "中国需求" and signals.CASH_BUYING.search(title):
            counter = "若价格变化集中在少数类别，其他行业的销量和利润可能没有同步变化。"
        elif signals.HOUSING.search(title):
            counter = "成交结构和区域差异都会影响城市指数，个别楼盘的价格可能不同。"
        elif "银行" in ranking["why"] and ranking["factor"] == "中国需求" and re.search(INVESTMENT, title):
            counter = "若项目主要使用财政拨款、自有资金或发债融资，银行新增贷款可能很少。"
        elif "银行" in ranking["why"] and ranking["factor"] == "中国需求":
            counter = "若消费来自现有储蓄，贷款需求未必同步增加。"
        elif "银行" in ranking["why"] and ranking["factor"] == "中国利率":
            counter = "存款成本如果同步下降，净息差压力可能减小。"
    return dict(event_id=event["id"], summary=clauses[0]+"。", paths=[], counter=counter,
                watch=[x+"。" for x in clauses[1:] if x] or ["核对原文适用范围与下一次同口径披露。"],
                evidence_ids=[event["id"]])
