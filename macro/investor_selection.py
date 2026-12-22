"""Deterministic local routing of research methods. No ranking of people by returns."""
import re
from urllib.parse import urlsplit

from . import portfolio, signals

ISSUERS = [(a["market"], signals.names(a["id"], a["name"], "")[0])
           for a in portfolio.baseline()["assets"]]

# For each research question the two lists are ordered, never sampled. Their
# first three entries also determine the six seats when both markets apply.
ORDERS = {
    "liquidity": ("利率与流动性", "li qiu feng deng zhang duan", "dalio marks soros buffett lynch livermore"),
    "currency": ("汇率与跨境定价", "li deng feng qiu zhang duan", "soros dalio marks buffett lynch livermore"),
    "credit": ("债券与信用风险", "qiu li feng deng duan zhang", "marks dalio buffett soros lynch livermore"),
    "cash": ("现金与用款期限", "li qiu duan feng deng zhang", "marks dalio buffett soros lynch livermore"),
    "housing": ("住宅与信贷周期", "li deng qiu feng zhang duan", "dalio marks soros buffett lynch livermore"),
    "cycle": ("经济与需求周期", "li deng qiu zhang feng duan", "dalio lynch marks soros buffett livermore"),
    "trend": ("价格与交易情绪", "feng li deng qiu duan zhang", "livermore soros marks dalio lynch buffett"),
    "capacity": ("产能与供需", "deng zhang duan feng li qiu", "lynch buffett soros marks dalio livermore"),
    "innovation": ("技术与商业化", "zhang duan deng feng qiu li", "lynch buffett soros marks livermore dalio"),
    "margin": ("息差与资产质量", "qiu li feng deng duan zhang", "buffett marks dalio lynch soros livermore"),
    "value": ("估值与股东回报", "qiu duan feng deng zhang li", "buffett marks lynch dalio soros livermore"),
    "consumer": ("消费与品牌", "duan zhang qiu deng feng li", "lynch buffett marks dalio soros livermore"),
    "risk": ("下行风险与预期差", "feng qiu li deng zhang duan", "marks soros buffett dalio livermore lynch"),
    "business": ("商业模式与现金流", "duan qiu deng zhang feng li", "buffett lynch marks dalio soros livermore"),
}
RULES = (
    ("housing", r"房贷|商品住宅|70城|住房|房价|楼市|房地产|购房|二手房"),
    ("currency", r"美元兑|人民币兑|兑人民币|外汇|汇率|中间价|离岸人民币|USD[/ ]?CN[HY]"),
    ("risk", r"违约|暴雷|破产|减值|诉讼|立案|停牌|退市|债务重组|偿债"),
    ("credit", r"信用债|国债|美债|债基|债券|可转债|债市|债收益率|信用利差|久期|债务"),
    ("margin", r"净息差|不良率|拨备|银行股|净利息收入"),
    ("cash", r"定期存款|活期存款|存款利率|存款挂牌|大额存单|现金管理|货币基金|理财赎回|存单到期"),
    ("liquidity", r"准备金率|公开市场操作|逆回购|政策会议|议息|利率|降息|加息|降准|流动性|LPR|MLF|SLF|FOMC|央行|货币政策"),
    ("cycle", r"CPI|PPI|PMI|GDP|PCE|通胀|非农|就业|总需求|消费价格|工业增加值|社零|零售销售|失业率|财政政策"),
    ("trend", r"涨停|跌停|涨超|跌超|成交额|放量|缩量|收盘|股价|指数|反弹|回撤|大跌|大涨|资金流向|新高"),
    ("value", r"回购股份|股份回购|分红|派息|股息|股东回报|估值|市盈率|净利润|自由现金流"),
    ("capacity", r"扩产|量产|扩建|投产|产能|订单|交付|库存|建厂|供应链|出货|钢铁|有色|原油|铜价|黄金|煤炭"),
    ("innovation", r"研发|新品|专利|创新药|人工智能|芯片|半导体|算力|云计算|新模型|机器人|新技术"),
    ("consumer", r"品牌|提价|消费|白酒|零售|餐饮|客单价|渠道"),
)
INDUSTRY = (("margin", "银行|信贷"), ("housing", "地产|房产|住宅"), ("credit", "债券|债基|固收"),
            ("capacity", "汽车|电池|制造|矿业|能源|钢铁|机械|化工|有色|光伏"),
            ("consumer", "零售|食品|消费|白酒|家电|餐饮"),
            ("innovation", "科技|软件|生物医药|半导体|云计算|游戏|人工智能|平台|互联网"))
MACRO = {"housing", "currency", "credit", "cash", "liquidity", "cycle"}


def topic(event):
    if event.get("kind") == "housing":
        return "housing"
    if event.get("id", "").startswith("pboc-omo-"):
        return "liquidity"
    title = event.get("title", "")
    for key, expr in RULES:
        if re.search(expr, title, re.I):
            return key
    factors = set(event.get("factors", ()))
    if event.get("kind") in {"calendar", "policy"} or not event.get("matches"):
        if "人民币汇率" in factors:
            return "currency"
        if factors & {"中国利率", "美元利率"}:
            return "liquidity"
        if "中国需求" in factors:
            return "cycle"
    return "business"


def subject(event):
    """Article country is often a provider default. Use the publisher of an
    official release, or a named decision maker in a report, before that default.
    """
    try:
        host = (urlsplit(event.get("source_url", "")).hostname or "").lower()
    except ValueError:
        host = ""
    source, title = event.get("source_name", ""), event.get("title", "")
    if (event.get("kind") == "housing" or event.get("id", "").startswith("pboc-omo-")
            or source in {"中国人民银行", "国家统计局", "国家统计局70城", "中国货币网"}
            or host in {"pbc.gov.cn", "www.pbc.gov.cn", "www.stats.gov.cn", "www.chinamoney.com.cn"}):
        return "CN", "中国官方发布"
    if (source in {"Federal Reserve", "BEA", "BLS", "纽约联储经济日历"}
            or host in {"www.federalreserve.gov", "www.bls.gov", "www.bea.gov", "www.newyorkfed.org",
                        "www.sec.gov", "data.sec.gov", "api.bls.gov", "data.bls.gov"}):
        return "US", "美国官方发布"
    if re.search(r"中美|美中关系|人民币兑美元|美元兑人民币|USD[/ ]?CN[HY]", title, re.I):
        return "both", "跨境市场"
    if re.search(r"日本央行|欧洲央行|欧元区|英国央行|澳洲联储|加拿大央行|瑞士央行|韩国央行|英国股市|日经指数", title):
        return "US", "海外市场"
    cn = bool(re.search(r"中国人民银行|中国央行|人民银行|人行.{0,10}逆回购|央行公开市场|央行开展|央行逆回购|国家统计局|中国货币网|"
                        r"中国(?:利率|国债|经济|信贷|楼市|房价|制造业|非制造业|CPI|GDP|PMI)|LPR|贷款市场报价利率|"
                        r"人民币(?:汇率)?中间价|人民币对美元中间价|A股|上证指数|深证成指|沪指|沪深|北交所", title, re.I))
    us = bool(re.search(r"美联储|联邦公开市场委员会|FOMC|美国(?:劳工部|财政部|经济|国债|非农|通胀|利率|住房|房价|CPI|GDP|PMI|PCE)|"
                        r"美国.{0,10}(?:就业|零售|政策利率|投资者信心|失业率|通胀率)|非农就业|纳斯达克|纳指|道琼斯|标普500|美股|美债|联邦基金利率", title, re.I))
    if cn != us:
        return ("CN", "中国市场") if cn else ("US", "美国市场")
    if cn or re.search(r"全球|中美|跨市场|港股|港交所|恒生|香港金管局|离岸人民币|人民币兑美元|美元兑人民币|USD/CN[HY]", title, re.I):
        return "both", "跨市场"
    if re.search(r"中概股|拼多多|阿里巴巴|(?:^|\W)(?:BABA|PDD)(?![A-Za-z0-9])", title, re.I):
        return "both", "中概股"
    if event.get("corpus") or not event.get("country"):
        exchanges = {market for market, pattern in ISSUERS if pattern.search(title) and not signals.FRUIT.search(title)}
        if exchanges == {"A"}:
            return "CN", "A 股公司"
        if exchanges == {"US"}:
            return "US", "美股公司"
        if exchanges or "中概股" in title:
            return "both", "港股或跨市场公司"
    factors = set(event.get("factors", ()))
    if "中国利率" in factors and "美元利率" in factors:
        return "both", "中美利率"
    if topic(event) == "currency" and "人民币汇率" in factors:
        return "both", "跨境汇率"
    if "美元利率" in factors:
        return "US", "美元市场"
    if "中国利率" in factors or "中国需求" in factors:
        return "CN", "中国市场"
    # In the text corpus CN may simply mean no dollar-rate term was found.
    region = None if event.get("corpus") else event.get("country")
    return {"CN": ("CN", "中国市场"), "US": ("US", "美国市场")}.get(region, ("both", "市场未明确"))


def _groups(profile, event, asset):
    """No matched target means that unrelated holdings have no vote."""
    ordinary = profile.get("selection_mode") not in ("cash", "general") and event.get("kind") != "housing"
    assets = {a["id"]:a for a in profile.get("assets", ())} if ordinary else {}
    matches = [m for m in event.get("matches", ()) if m.get("id") in assets]
    markets = {a.get("market") for a in assets.values()}
    home, label = subject(event)
    if not asset or not matches:
        return home, label
    if asset and portfolio.china_listing(asset):
        return "both", "美股上市 · 中国业务"
    if asset.get("market") == "HK":
        return "both", "港股标的"
    if "A" in markets and "US" in markets:
        return "both", "A 股与美股组合"
    if not any(m.get("basis") in {"企业点名", "正文提及", "行业点名"} for m in matches) and (
            event.get("kind") in {"calendar", "policy"} or topic(event) in MACRO):
        return home, label
    if asset.get("market") == "A":
        return "CN", "A 股标的"
    if asset.get("market") == "US":
        return "US", "美股标的"
    return home, label


def order(key, market, lead):
    _, cn, us = ORDERS[key]
    cn, us = cn.split(), us.split()
    if market != "both":
        return cn if market == "CN" else us
    first, second = (us, cn) if lead == "US" else (cn, us)
    return first[:3] + second[:3]


def _lead(event, asset, region, key, basis):
    if not asset:
        return region
    if portfolio.china_listing(asset):
        title = event.get("title", "")
        if re.search(r"美联储|美债|美股|美元融资|美元利率|美[国股]监管|纳斯达克|纽交所|美[国股]上市|盘[前后]|存托凭证|SEC\b|FOMC", title, re.I):
            return "US"
        if re.search(r"国内|境内|中国|人民币|电商|补贴|平台监管|零售|消费|订单|配送|内需", title):
            return "CN"
        if "美元利率" in event.get("factors", ()) and key == "liquidity":
            return "US"
        return "CN"
    if basis in {"企业点名", "行业点名", "正文提及"} or region == "both" or key not in MACRO:
        return asset.get("market")
    return region


def select(profile, event, targets=()):
    """Each object has six visible methods. The same function authorizes a paid call."""
    key = topic(event)
    if profile.get("selection_mode") == "cash" and key in {"business", "value", "consumer", "trend"}:
        key = "cash"
    region = subject(event)[0]
    by_id = {a["id"]: a for a in profile.get("assets", ())}
    if profile.get("selection_mode") in ("general", "cash") or event.get("kind") == "housing":
        by_id = {}
    if not targets:
        targets = [m for m in event.get("matches", ()) if m.get("id") in by_id] or [{"id": ""}]
    orders = []
    for target in targets:
        asset = by_id.get(target["id"])
        group, reason = _groups(profile, event, asset)
        lens = key
        if asset:
            industry = " ".join(str(asset.get(k) or "") for k in ("name", "industry"))
            fit = next((category for category, terms in INDUSTRY if re.search(terms, industry)), None)
            if fit and (key == "business" or (fit == "margin" and key in ("credit", "liquidity")
                                               and not event.get("id", "").startswith("pboc-omo-"))):
                lens = fit
        lead = _lead(event, asset, region, key, target.get("basis"))
        orders.append(dict(id=target["id"], market=group, reason=reason, theme=ORDERS[lens][0],
                           styles=order(lens, group, lead)))
    return dict(orders[0], orders=orders)
