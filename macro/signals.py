"""High-precision local retrieval for the reading list, independent of the portfolio stored on disk."""
import re
from functools import lru_cache

# Aliases are scoped to the security being selected. Neither a price ticker in
# another word nor an article about fruit should become an Apple earnings event.
ALIASES = {
    "600036.SH": ("招行",), "300750.SZ": ("CATL",), "00700.HK": ("腾讯", "Tencent"),
    "09988.HK": ("阿里云", "淘宝", "天猫", "阿里集团", "Alibaba"),
    "BABA": ("阿里云", "淘宝", "天猫", "阿里集团", "Alibaba"),
    "PDD": ("Temu", "拼多多集团"), "NVDA": ("NVIDIA",),
    "AAPL": ("Apple", "iPhone"), "GOOGL": ("谷歌", "Google"),
    "MSFT": ("Microsoft",), "AMZN": ("Amazon", "AWS"),
    "META": ("Facebook", "Instagram"), "TSLA": ("Tesla",),
}
INDUSTRIES = {
    "600036.SH": ("商业银行", "银行板块", "银行业", "净息差", "存款利率"),
    "300750.SZ": ("动力电池", "储能电池", "碳酸锂", "锂电池"),
    "00700.HK": ("网络游戏", "游戏版号", "游戏行业", "互联网广告"),
    "09988.HK": ("平台经济", "跨境电商", "电商平台", "云计算"),
    "BABA": ("平台经济", "跨境电商", "电商平台", "云计算"),
    "PDD": ("跨境电商", "电商平台", "小额包裹"),
    "AAPL": ("智能手机出货", "智能手机市场", "智能手机销量"),
    "MSFT": ("企业软件", "云服务市场", "云计算市场"),
    "AMZN": ("跨境电商", "云服务市场", "云计算市场"),
    "META": ("互联网广告", "社交平台监管", "数字广告市场"),
    "GOOGL": ("搜索引擎市场", "互联网广告", "搜索广告"),
    "NVDA": ("AI芯片", "算力芯片", "GPU出口", "芯片出口管制"),
    "688981.SH": ("晶圆代工", "芯片制造", "半导体设备"),
}
# A regulator's name alone is not a rate signal (e.g. bank supervision or appointments).
FED_MENTION = re.compile(r"美联储|FOMC|鲍威尔|Federal Reserve", re.I)
DOLLAR_DATA = re.compile(r"美债收益率|美债利率|美国国债收益率|美国.{0,12}(?:利率|失业|就业|非农|通胀|CPI|PPI|PCE|GDP|零售销售)|联邦基金利率|美元利率", re.I)
MONETARY = re.compile(r"利率|利息|加息|降息|减息|升息|议息|点阵图|购债|缩表|扩表|紧缩|宽松|鹰派|鸽派|通胀|通货膨胀|非农|失业|就业|降温|物价|流动性|基点|收益率|货币政策(?:报告|声明|会议|决定|路径|立场|调整|收紧|转向)|会议纪要|FOMC|PCE|CPI|PPI", re.I)
CNY = re.compile(r"中国人民银行|中国央行|人民银行|我国央行|(?<![国外欧日韩加英澳俄法行])央行(?:今日|开展|公告|宣布|网站|行长|净投放|公开市场)|(?<![A-Za-z])(?:MLF|SLF|LPR|SHIBOR|DR007)(?![A-Za-z])|贷款市场报价利率|降准|存款准备金率|存款利率|存款挂牌|大额存单|房贷利率|人民币贷款|人民币存款|定期存款|活期存款|存款保险|储蓄国债|银行揽储|政策利率|货币政策|央行降息|逆回购利率", re.I)
FX = re.compile(r"离岸人民币|在岸人民币|人民币(?:兑|汇率|中间价|对美元|升值|贬值|走强|走弱)|(?:美元|港元|欧元|日元)(?:兑|对)人民币|USD[/ ]?CN[HY]|汇率中间价|结售汇", re.I)
DEMAND = re.compile(r"(?:中国|我国|全国|国内(?!生产总值)|国家统计局).{0,20}(?:GDP|PMI|CPI|PPI|物价|通胀|价格指数|居民消费|固定资产投资|进出口|工业增加值|社会消费品|零售总额|房地产|商品房|失业率|经济运行|内需)|中央经济工作会议|国民经济运行|促进消费|扩大内需|以旧换新|社会融资规模|消费品零售总额|增量财政政策|财政部.{0,15}(?:财政|赤字|国债|消费)|住宅销售价格|消费补贴", re.I)
RISK = re.compile(r"关税|出口管制|反垄断|中概股|风险偏好|恐慌指数|VIX指数|印花税|资本市场改革|证监会.{0,10}(?:发布|部署|支持|完善)|沪深港通|证券交易所.{0,8}规则", re.I)
MARKET = re.compile(r"沪指|上证指数|深证成指|恒生(?:科技)?指数|纳斯达克综合指数|标普500指数|道琼斯工业|A股三大指数", re.I)
CASH_BUYING = re.compile(r"CPI|居民消费价格|消费物价|通货膨胀|物价", re.I)
CASH_BANK = re.compile(r"定期存款|活期存款|大额存单|存款利率|挂牌利率|存款挂牌|存款准备金|储蓄国债|降准|降息|LPR|贷款市场报价利率|政策利率|MLF利率|逆回购利率|存款保险", re.I)
DIRECT_FACT = re.compile(r"财报|营收|净利润|业绩|亏损|盈利|毛利率|现金流|收入|销售额|销售量|月销|销量|交付|装机量|用户(?:数|突破|达)|订单|签约|合同|中标|增资|成立.{0,8}公司|投产|减产|裁员|停产|收购|并购|融资|分红|派息|回购股份|回购.{0,12}股|增持|减持|增发|净息差|不良率|成本|提价|涨价|降价|资本开支|付款条件|违约|违约金|出口管制|禁令|立案|起诉|召回|处罚|罚款|监管|反垄断|制裁|获批|关税|安全事件|数据泄露|整改|正式发布|上线|量产")
PRICE = re.compile(r"股价|收盘|涨超|跌超|涨停|跌停|涨幅|跌幅|盘前|盘后|盘中|短线|早盘|开盘|领涨|领跌|资金流向|净流入|净流出|现报|报.{0,8}(?:元|点)|涨\d|跌\d")
QUOTE_MOVE = re.compile(r"(?:上涨|下跌|涨|跌)(?:逾|超|近|约)?\s*\d+(?:\.\d+)?\s*[%％]")
FX_TRADE = re.compile(r"(?:在岸|离岸)人民币[兑对]美元[^，。；]{0,25}(?:升破|跌破|突破|收报|现报|报|升至|跌至)\s*\d+\.\d+")
PREVIEW = re.compile(r"大事提醒|下周关注|投资机会|基准(?:情形|情景)下|前瞻|[？?]\s*$")
OPINION = re.compile(r"明年.{0,12}(?:展望|年底|降息)|展望|或(?:将|再|会)?(?:加息|降息|降准|上调|下调|升至|降至)|料将|目标(?:价|点?位)|预计|据悉|传闻|传出|知情人士|消息人士|网传|或将|或于|有望|预判|预测|猜测|概率|可能|机构：|分析师|呼吁|应该|看好|担忧|称将|倾向于|据传|爆料")
DATA = re.compile(r"同比|环比|公布|发布|决定|公告|发行|下调|上调|调降|调升|生效|实施|办法|新规|印发|基点|维持|报\d|净投放")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*(?:%|％|亿元?|万元?|万|美元|基点|元|个点|家|倍|台|点|辆|个百分点)")
NOISE = re.compile(r"早报\s*[｜丨|：:]|新闻早班车|行业周报|晨间速递|新闻早餐|盘前要闻|热点聚焦|广告推广|扫码领取|个股精选|龙虎榜|涨停复盘|股吧|独家荐股|限时优惠|点击领取|有奖竞猜|免责声明|精彩回顾|一图读懂今日|今日财经日历|晨报精选|晚间公告速递|开盘必读|投资避雷针|早报】|午报】|晚报】|财经早报|晨读|每日精选|财经早餐|新闻汇总|一周回顾|全球市场综述|重要新闻|要闻速递|早知道|盘前速览|融资买入|融资余额|融券余额|融资净买入|集体飘红|权重股护盘|周[一二三四五]（.{1,12}）纽约尾盘|龙虎榜|盘点|量化选股|盘中速览|捐赠|公益活动|音乐会|答谢会|厚植责任|个人简历|挂钩.*牛熊证|牛熊证.*挂钩|盘前必读")
FRUIT = re.compile(r"苹果(?:期货|主力|现货|产区|种植|收购价|批发价|富士|价格指数)|水果|红富士|苹果汁|苹果产业带|苹果种植户")
ROUTINE = re.compile(r"公开市场操作|逆回购|流动性投放")
MATERIAL_RATE = re.compile(r"加息|降息|降准|上调|下调|调降|调升|利率调整|首次|暂停|重启|意外")
TABLE_DATE = r"\d{4}年\d{1,2}月\d{1,2}日"
TABLE_PAIR = r"(?:[一-龥A-Za-z]{2,12}(?:兑换|兑|和|与)人民币|人民币(?:兑换|兑|和|与)[一-龥A-Za-z]{2,12})汇率"
FX_TABLE = re.compile(TABLE_DATE + TABLE_PAIR + r"(?:是多少|(?:转换|换算)?查询)[？?]?|"
                      + TABLE_PAIR + r"[（(]" + TABLE_DATE + r"[）)]")


def currency_lookup(title):
    """Exclude dated conversion tables from recommendations, never from the archive."""
    if "汇率" not in title:
        return False
    compact = re.sub(r"\s+", "", title)
    return bool(FX_TABLE.fullmatch(compact) and not OPINION.search(compact)
                and not re.search("中间价|在岸|离岸|结售汇|政策|调整|升值|贬值|波动|走势|涨|跌|修订", compact))


# A bilateral tariff in another country does not establish an exposure
# for every listing with a generic risk factor. Named companies still match.
OTHER_MARKET = re.compile("波兰|匈牙利|挪威|荷兰|捷克|阿联酋|智利|新西兰|台湾地区|欧洲|英国央行|欧洲央行|斯里兰卡|阿根廷|巴西|加拿大|澳大利亚|意大利|西班牙|土耳其|英国|欧元区|日本|韩国|印度|越南|墨西哥|德国|法国|南非|俄罗斯|泰国|菲律宾|新加坡|瑞典|瑞士|印尼|印度尼西亚|马来西亚|孟加拉|哥伦比亚|委内瑞拉|丹麦|奥地利|欧盟")
FOREIGN = re.compile(OTHER_MARKET.pattern + "|美国|美联储|海外")
FOREIGN_BANKS = re.compile(r"(?:" + FOREIGN.pattern + r")(?:当地|的)?银行(?:业|公会)")
BROAD_TRADE = re.compile(r"中国|我国|中美|美中|对华|输华|中国大陆|香港|中概|我国企业|人民币|全球|各国|所有国家|普遍关税")
FUND_PRODUCT = re.compile(r"(?:基金旗下|旗下.{0,18}ETF|(?:ETF|联接基金).{0,16}(?:[（(]\d{6}[）)]|获净申购|申购代码|连续净流入|资金净流入|份额|涨超|跌超)|(?:申购|认购)代码)", re.I)


# High precision matters more than filling the last slot. A company's one-off
# incident should not be mapped to every issuer with a broad market exposure.
SINGLE = re.compile(r"董事长|董事会|公司.{0,6}(?:移出|列入|公告|回应|被)|有限公司|前高管|辞职|被指控|被.{0,8}立案|违约金|涉嫌|个股|本公司|涨停|跌停|连板|异动[｜|]|减持|持股比例|股票交易异常|(?:董秘|公司)回应|个股公告")
SECTOR = re.compile(r"全行业|全市场|行业(?:政策|监管|数据|产量|销量|出口|市场|整体)|板块|产业链|全(?:国|球).{0,6}(?:出货|交付|装机|销量)|市场份额|普遍|多家|新规|政策|关税|白名单|禁令|准入|管理办法")
MEASURES = re.compile(r"中国|我国|国内(?!生产总值)|人民币|人民银行|国家统计局|中国央行|央行公开市场|全国居民|LPR|MLF|DR007", re.I)
LOCAL_SAVINGS = re.compile(r"存单|存款(?:挂牌|利率|到期)|揽储|定存|贴息|储蓄国债|居民存款")
HOUSING = re.compile(r"房价|住房|住宅销售价格|商品房|房地产|楼市|房贷")
COMPANY_NEWS = re.compile(r"^[^，。；]{2,11}[：:].*(?:本公司|增资|中标|拟|公告|签订|并购|营收|净利润|回购股份|减持|不涉及|暂无|订单|持股|业绩预告|股权)|(?:拟|计划)(?:通过|赴|在)?.{0,6}IPO(?:募资|融资)", re.I)
CROSS_MARKET = re.compile(r"关税|中概股|港股|恒生|美股|美债|美联储|全球|美国|标普|纳斯达克|美元|道琼斯", re.I)
EDITORIAL = re.compile(r"行业周报|行业月报|每日研报|行业研究|券商观点|研究报告|财经观察|研报精选|早盘策略|复盘报告|中期策略|投资策略|开门红攻略|要闻汇编")
RATES = re.compile(r"存款|存单|储蓄国债|贷款|利率|贴现|回购|准备金|降准|降息|加息|银行间|流动性|信贷|政策工具|LPR|MLF|SLF|SHIBOR|DR007|货币政策|银行揽储", re.I)
SPECIFIC_RETAIL = re.compile("烟酒类|金银珠宝类|化妆品类|粮油食品类|家具类|体育娱乐用品类")
TRADE_COMMENT = re.compile("总统|总理|议员|官员|部长|发言人|特朗普|希望|表示|认为|评论")
REMARKS = re.compile(r"(?:联储|央行|FOMC).{0,18}(?:主席|理事|行长|票委|委员).{0,50}[：:]|(?:总统|总理|财政部长|特朗普).{0,10}[：:]",re.I)
GENERIC = {"AI", "银行", "互联网", "金融", "科技", "其他", "社交", "广告", "算力", "搜索",
           "软件", "电商", "消费", "平台", "云计算", "芯片", "硬件", "服务", "制造", "通信"}


def classify(text):
    factors = []
    domestic = not FOREIGN.search(text) or MEASURES.search(text)
    if DOLLAR_DATA.search(text) or (FED_MENTION.search(text) and MONETARY.search(text)):
        factors.append("美元利率")
    if FX.search(text):
        factors.append("人民币汇率")
    if CNY.search(text) and RATES.search(text) and domestic:
        factors.append("中国利率")
    if DEMAND.search(text) and domestic:
        factors.append("中国需求")
    if RISK.search(text) or MARKET.search(text):
        trade_opinion = "关税" in text and TRADE_COMMENT.search(text) and not re.search("加征|暂停|豁免|落地|生效|上调|下调|延长|实施",text)
        bilateral = "关税" in text and OTHER_MARKET.search(text) and not BROAD_TRADE.search(text)
        if not (trade_opinion or bilateral or SINGLE.search(text) or COMPANY_NEWS.search(text)):
            factors.append("风险偏好")
    return factors


def exposure(event, asset, factors):
    """Narrow the asset's broad factor tag to the subject actually covered."""
    title = event["title"]
    if SINGLE.search(title) or COMPANY_NEWS.search(title) or FUND_PRODUCT.search(title):
        return []
    if not factors:
        return []
    allowed = set(factors)
    if SPECIFIC_RETAIL.search(title) and not (
            "烟酒类" in title and re.search("酒|茅台", asset["name"] + (asset.get("industry") or ""))):
        allowed.discard("中国需求")
    if (LOCAL_SAVINGS.search(title) or HOUSING.search(title)) and not re.search(
            "银行|地产|保险|房产|家居|建材|建筑|物业|金融", asset["name"] + (asset.get("industry") or "")):
        allowed.difference_update(("中国利率", "中国需求"))
    if "风险偏好" in allowed and MARKET.search(title):
        if asset["market"]=="US" and not CROSS_MARKET.search(title):
            allowed.remove("风险偏好")
        elif asset["market"]=="A" and not re.search("A股|沪指|上证指数|深证成指|全球",title):
            allowed.remove("风险偏好")
        elif asset["market"]=="HK" and not re.search("港股|恒生|全球",title):
            allowed.remove("风险偏好")
    return [f for f in factors if f in allowed]


def cash_theme(e):
    facts = e["title"] + " " + e.get("quote", "")[:70]
    factors = e.get("factors", [])
    if e.get("repo_changes") and "中国利率" in factors:
        return "中国利率"
    if (EDITORIAL.search(e["title"]) or PREVIEW.search(e["title"])
            or re.search(r"结售汇业务(?:试点|资格)", e["title"])):
        return None
    if re.search("国库现金|国库定存|财政性存款|同业存单|机构存款", facts) or (FOREIGN.search(facts) and not FX.search(facts)):
        return None
    rate_calendar = e.get("kind") == "calendar" and re.search("利率|货币政策|存款", e["title"])
    if "中国利率" in factors and (rate_calendar or CASH_BANK.search(
            e["title"] if e.get("kind") == "news" else facts)):
        return "中国利率"
    if "中国需求" in factors and CASH_BUYING.search(e["title"]) and not (DOLLAR_DATA.search(facts) or FED_MENTION.search(facts)):
        return "中国需求"
    if "人民币汇率" in factors and (FX.search(facts) or e.get("kind") == "calendar" and "汇率" in facts):
        return "人民币汇率"
    return None


def pattern(terms):
    parts = []
    for word in sorted(set(terms), key=lambda x: (-len(x), x)):
        if len(word) < 2:
            continue
        part = re.escape(word)
        if word.isascii():
            part = r"(?<![A-Za-z0-9])" + part + r"(?![A-Za-z0-9])"
        parts.append(part)
    return re.compile("|".join(parts) if parts else r"(?!)", re.I)


@lru_cache(maxsize=256)
def terms(ticker, name, industry):
    subject = [s.strip() for s in name.split("·") if s.strip() not in ("ADR", "美股", "港股", "A股")][:1]
    subject.extend(ALIASES.get(ticker, ()))
    if "." in ticker or len(ticker) >= 3:
        subject.append(ticker)
    sector = [s.strip().replace(" ", "") for s in re.split(r"[/、,，]", industry)
              if s.strip().replace(" ", "").upper() not in GENERIC]
    sector.extend(INDUSTRIES.get(ticker, ()))
    return tuple(subject), tuple(sector)


@lru_cache(maxsize=256)
def names(ticker, name, industry):
    subject, sector = terms(ticker, name, industry)
    return pattern(subject), pattern(sector)


def mention(e, asset):
    direct, industry = names(asset["id"], asset["name"], asset.get("industry") or "")
    title = e["title"]
    if asset["id"] == "AAPL" and FRUIT.search(title):
        return None
    if re.search("前" + re.escape(asset["name"]) + "(?:员工|高管| |副总)|回购专项贷款承诺函", title):
        return None
    if direct.search(title):
        return "企业点名"
    if SINGLE.search(title) or COMPANY_NEWS.search(title) or FUND_PRODUCT.search(title):
        return None
    lead = e.get("quote", "")[:90]
    if (direct.search(lead) and DIRECT_FACT.search(title)
            and not (asset["id"] == "AAPL" and FRUIT.search(lead))):
        if ("融资" not in title and not re.search(r"财报|预告|盘点|排名|榜单|沪市|深市|港股|名单|多家|多股|市场综述", title)
                and direct.search(lead[:45])):
            return "正文提及"
    # A foreign banking association alone is not evidence about a domestic
    # bank. Explicit company mentions and cross-border reports still qualify.
    if (asset.get("market") == "A" and FOREIGN_BANKS.search(title)
            and not re.search("中国|我国|国内银行|中资|人民币|跨境|全球|对华", title)):
        return None
    if industry.search(title.replace(" ", "")) and (
            SECTOR.search(title) or not re.search("获批|成立|某公司|发布新品|个股|回应|涨超|跌超|获融资|开售|拟收购|拟投资", title)):
        return "行业点名"
    return None


def retrieval_filter(assets):
    """Linear literal prefilter. Boundary and issuer checks still run in mention()."""
    words = {term.casefold().replace(" ", "") for a in assets
             for group in terms(a["id"], a["name"], a.get("industry") or "")
             for term in group if len(term) >= 2}
    def contains(text):
        compact = text.casefold().replace(" ", "")
        return any(word in compact for word in words)
    return contains


def kind_of_story(title, text, factors):
    if ROUTINE.search(title) and not MATERIAL_RATE.search(title):
        return "例行操作"
    if re.search("国库现金|国库定存", title):
        return "例行操作"
    if (REMARKS.search(title) or re.search(r"美联储[\u4e00-\u9fa5·]{2,9}[：:]", title)) and not re.search("正式发布|正式宣布|即日起生效|签署法令",title):
        return "预期或观点"
    if OPINION.search(title) or EDITORIAL.search(title) or PREVIEW.search(title) or re.search(r"为何|如何看待|能否持续|怎么看|意味着什么", title):
        return "预期或观点"
    if re.search("谈及|仍待|传言|拟增资|尚存不确定", title):
        return "预期或观点"
    if "中间价" not in title and FX_TRADE.search(title):
        return "行情变化"
    if factors and re.search("中间价|人民币(?:[兑对]|汇率)|大额存单|存款利率|净息差|贷款利率|挂牌利率|政策利率|国债收益率|美债收益率|非农|居民消费|物价指数|货币政策|PMI|CPI|PPI|GDP|PCE", title, re.I):
        return "数据与政策"
    if factors and re.search("同比|环比",title) and not DIRECT_FACT.search(title):
        return "数据与政策"
    if DIRECT_FACT.search(title):
        return "业务进展"
    if PRICE.search(title) or QUOTE_MOVE.search(title):
        return "行情变化"
    if DATA.search(title) and factors:
        return "数据与政策"
    return "相关报道"
