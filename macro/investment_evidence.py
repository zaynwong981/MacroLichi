"""Local links between one saved event, its selected assets and recent supporting material."""
import re
import sqlite3
from datetime import timedelta
from difflib import SequenceMatcher

from . import core, corpus, feed, governance, investor_selection, portfolio, reading, signals

# Only words found in the public headline can leave via search. No user-supplied
# tickers, portfolio fields, body text, author instructions or local query strings.
TOPICS = (
    "Cybercab", "柏林", "超级工厂", "量产", "扩产", "交付", "产能", "订单", "工厂", "库存", "自动驾驶",
    "销售额", "发布会", "召回", "资本支出", "资本开支", "财报", "利润", "回购股份", "业绩", "毛利率",
    "分红", "融资", "并购", "收购", "AI芯片", "云计算", "云服务", "出口管制", "关税", "反垄断",
    "发改委", "财政部", "国家统计局", "人民银行", "中国央行", "美联储", "FOMC", "美债", "降准",
    "LPR", "贷款市场报价利率", "存款利率", "贷款利率", "利率", "逆回购", "MLF", "SLF", "降息",
    "Shibor", "人民币", "中间价", "汇率", "存款", "净息差", "房贷", "房地产", "住房", "房价",
    "算力", "花呗", "编程", "网络安全", "网络防御", "新模型", "芯片", "半导体", "储能", "ASIC", "转码",
    "电池", "新能源汽车", "绿证", "能源局", "价格指数", "客服", "电商", "港股", "美股", "消费补贴",
    "中国", "美国", "居民消费", "非农", "失业率", "就业", "通胀", "核心", "CPI", "PPI", "PMI",
    "GDP", "PCE", "零售销售", "个人收入", "工业增加值", "以旧换新", "中概股", "恒生指数", "纳斯达克",
)
PUBLIC_SUBJECTS = tuple(signals.names(a["id"], a["name"], "")[0] for a in portfolio.baseline()["assets"])
PUBLIC_NAMES = tuple(dict.fromkeys(term for a in portfolio.baseline()["assets"]
                                   for term in signals.terms(a["id"], a["name"], "")[0] if len(term) >= 2))
HORIZONS = {"lt30": "少于 30 天", "30_90": "30–90 天", "90_180": "90–180 天", "gt180": "超过 180 天"}
EXPANSION = re.compile(r"扩产|量产|增产|扩建|投产|建厂|新增产能|新建.{0,8}(工厂|产线)|工厂.{0,12}(招聘|增聘)")
PLAN = re.compile(r"拟|筹划|计划|预计|目标|意向|有望|最快|最早|将于|准备")
CAP = 3000


def keywords(title):
    folded = title.casefold()
    return [w for w in TOPICS if w.casefold() in folded and
            (not w.isascii() or signals.pattern((w,)).search(title))]


def public_topic(event):
    """Search has an independent input boundary, including for manually imported events."""
    if event.get("kind") == "housing" or event.get("imported") or event.get("example") or governance.is_excluded(event):
        return ""
    title = event["title"]
    words = [s for s in PUBLIC_NAMES if signals.pattern((s,)).search(title)]
    words += keywords(title)
    if not words or all(w in {"中国", "美国", "核心", "港股", "美股"} for w in words):
        return ""
    return " ".join({w.casefold(): w for w in words[:7]}.values())


def connection(event, basis, factors, held, horizon, asset):
    """A useful local starting point even when the reader cannot call a model."""
    title = event["title"]
    if event["id"].startswith("pboc-omo-") or "逆回购" in title:
        return "先对照同期限上次操作利率，再查当日到期量。中标量不能直接当作净投放，短期操作也不能直接推导贷款利率变化。"
    if basis != "企业点名":
        if "中国利率" in factors and re.search(r"LPR|贷款市场报价利率", title, re.I):
            if "银行" in asset["name"] or "银行" in (asset.get("industry") or ""):
                return "先看贷款端多久重定价，再对照存款成本调整的速度。两边调整不同步时，净息差可能变化。"
            return "先核对借款附注中的浮息负债、参考利率和下次重定价日。固定利率存量借款不会随报价立即变化。"
        if "人民币汇率" in factors:
            if signals.FX.search(title) and asset["id"] in ("300750.SZ", "BABA", "PDD", "09988.HK", "00700.HK"):
                return feed.fx_path(title, asset)
            return "先从财报找收入、成本与债务的计价币种。仅凭上市地和人民币中间价，无法确认净影响。"
        if "美元利率" in factors:
            return "这是间接关联。把美元融资成本和未来利润的折现分开，先核对浮息债务占比及到期日。"
        anchor = ("、".join(factors) if basis == "主题匹配" else "") or basis
        return f"通过{anchor}关联。先确认公司实际涉及的业务、地区或合同，再判断影响。"
    if EXPANSION.search(title):
        if PLAN.search(title) and horizon == "lt30":
            return ("短期先核对已付的设备款和合同承诺。量产目标暂不计入当期现金流。" if held
                    else "近期先找已签订单和开工许可。仅有量产目标时，暂不把新增销量写进增长假设。")
        return ("先核对已付的设备款和员工成本，再看新增交付能否带来现金。"
                if held else "把产能目标与新增订单分开。确认有客户接货后，再把它计入增长判断。")
    if asset["id"] == "META" and re.search(r"定制.{0,2}芯片|转码芯片", title):
        return ("核对开发和设备投入，再比较同样处理量下节省的费用。采购承诺和实际节省要分开算。" if held
                else "先分清芯片开发、批量采购和实际上线到了哪一步，再看每次处理的成本有没有下降。")
    if re.search(r"算力|编程|云服务|模型推理", title):
        return ("拆开单位算力成本、对客单价和付费使用量，检验降本是否留在公司毛利里。" if held
                else "把尝鲜和持续付费分开。先对照客户续费、单位收入与算力成本，再判断增长质量。")
    if re.search(r"交付|订单|合同|签约|中标", title):
        return ("先查公司在合同中是采购方还是供货方。前者要核对采购成本，后者要核对交付和回款。" if held
                else "区分采购和销售。只有与这家公司收入、成本或交付直接挂钩的订单，才进入盈利判断。")
    if re.search(r"营收|业绩|利润|财报|销售额", title):
        return "把经常性利润与一次性收益拆开，再用经营现金流核对利润能否转化为现金。"
    return ("对照你原先持有这家公司的理由，找出本次最可能改变的收入、成本或风险。" if held
            else "从这家公司能兑现的业务变化入手，决定是否值得继续研究。")


def _portfolio_context(targets, assets, primary):
    """Point out shared research questions locally. Do not infer net exposure from tags."""
    checks = {"美元利率": "对照浮息债务和到期日", "中国利率": "对照收付息方向和重定价日",
              "人民币汇率": "对照收支币种和套保比例", "中国需求": "对照内销占比和订单变化",
              "风险偏好": "对照各自行业指数，排除市场普涨普跌"}
    for target in targets:
        if target["basis"] != "主题匹配":
            continue
        issuer = assets[target["id"]]["issuer"]
        factors = sorted(target["factors"], key=lambda f: f != primary)
        for factor in factors:
            peers = {}
            for other in targets:
                if other["basis"] != "主题匹配" or factor not in other["factors"]:
                    continue
                other_issuer = assets[other["id"]]["issuer"]
                if other_issuer != issuer:
                    peers.setdefault(other_issuer, other["name"])
            if peers:
                names = "、".join(list(peers.values())[:2])
                if len(peers) > 2:
                    names += f"等 {len(peers)} 家"
                target["peers"] = f"组合内的{names}也匹配「{factor}」。{checks[factor]}，影响方向可能不同。"
                break


def targets(report, event):
    """Never promote a watchlist item to a position, or a tag to an issuer fact."""
    p = report["profile"]
    if event.get("kind") == "housing":
        return [dict(id="", name="住宅市场", role="", basis="70 城统计", factors=[], confirmed=False,
                     note="分开看新房与二手房的环比变化。城市指数不能替代单套估价，贷款重定价日期还需核对合同。"
                          "仅用各类涨跌城市数解读，关注城市和房产档案留在本机。", horizon="")]
    assets = {a["id"]: a for a in p["assets"]}
    result = []
    for m in event.get("matches", []):
        a = assets.get(m["id"])
        if not a or p.get("selection_mode") in ("general", "cash"):
            continue
        basis = m.get("basis") or "主题匹配"
        held = feed.held(a)
        factors = [f for f in m.get("factors", []) if f in core.FACTORS]
        horizon = portfolio.horizon(p.get("horizon"))
        note = connection(event, basis, factors, held, horizon, a)
        result.append(dict(id=a["id"], name=a["name"], market=a["market"], role="实际持有" if held else "仅关注",
                           basis=basis, factors=factors, confirmed=bool(m.get("confirmed")),
                           note=note, horizon=HORIZONS[horizon]))
    if len(result) > 1:
        _portfolio_context(result, assets, event.get("ranking", {}).get("factor"))
    # A rate decision or inflation print can match a long list of tickers
    # solely through factors. Keep a separate issuer-neutral research target.
    macro_only = (bool(result) and investor_selection.topic(event) in investor_selection.MACRO
                  and all(t["basis"] == "主题匹配" for t in result))
    if not result or macro_only:
        cash = p.get("selection_mode") == "cash"
        cash_note = "按用款日核对到期、赎回到账和提前支取条款，区分合同利率与新报价。"
        theme = signals.cash_theme(event) if cash else None
        if theme == "人民币汇率":
            cash_note = "若有外币支出，按用款日对照银行卖出价与手续费。中间价不能直接当作实际换汇成本。"
        elif theme == "中国需求":
            cash_note = "把下次用款的主要支出列出来，用对应分类价格重算预算。总指数未必反映个人开销。"
        note = {
            "credit": "先分清到期收益率与票息，比较同期限国债和信用债的利差，再看久期对价格波动的影响。",
            "currency": "分清中间价、市场成交价和银行结售汇报价，按实际收付币种和日期核对换汇成本。",
            "cash": "核对产品期限、赎回到账日和提前支取条款，再比较同期限利率。",
            "liquidity": "区分政策利率与实际融资报价，核对发布时间、期限以及下一次合同重定价日。",
            "housing": "先核对政策生效地与适用人群，再看存量贷款和新增贷款分别何时调整。",
            "cycle": "对照同一统计期的分项和上期修订值，分清同比变化与当月变化。",
        }.get(investor_selection.topic(event), "本条没有直接匹配的证券。仅分析事件本身，暂不推断对个人持仓的影响。")
        if event["id"].startswith("pboc-omo-") or "逆回购" in event["title"]:
            note = "将中标量与当日到期量对照，再比较同期限操作利率。缺少到期量时不能判断净投放，也不能据此推断 LPR 调整。"
        if macro_only:
            names = "、".join(t["name"] for t in result[:2])
            if len(result) > 2:
                names += f"等 {len(result)} 只证券"
            result.insert(0, dict(id="", name="事件本身", role="", basis="宏观事件", factors=[],
                                  confirmed=False, note=note, horizon="",
                                  linked_note=f"{names}与这条消息有主题关联。切换到具体证券，核对影响路径。"))
        else:
            result.append(dict(id="", name="现金安排" if cash else "市场概览", role="",
                               basis="现金观察" if cash else "未匹配证券", factors=[], confirmed=False,
                               note=cash_note if cash else note, horizon=""))
    return result


def event_material(event, target):
    """Compact, whitelisted facts. Never serialize the event or profile as a whole."""
    if event.get("kind") == "housing":
        counts = "。".join(
            f"{row['name']}环比上涨{row['up']}城，持平{row['flat']}城，下降{row['down']}城，缺值{row['missing']}城"
            for row in event["housing_counts"])
        return dict(id="E", title=event["title"], excerpt=counts, status="官方公报",
                    published=event["released_at"], period=event["reference"], pending=False)
    title = event["title"]
    quote = governance.display_event(event)["quote_clean"]
    # Include a few informative fragments instead of entire licensed articles. Never send the raw page.
    if event.get("corpus") or event.get("broadcast"):
        # Prefer a whole, qualified project milestone to a clipped opening paragraph.
        fragments, limit = [], min(215, len(quote)//2)
        sentences = re.split(r"[。\n；]", quote[:1500])
        if not any(8 <= len(s.strip()) <= min(100, limit) for s in sentences):
            sentences = re.split(r"[。，\n；]", quote[:1500])
        for idx, sentence in enumerate(sentences):
            sentence = sentence.strip()
            if not 8 <= len(sentence) <= min(100, limit) or sentence in title:
                continue
            score = 2*bool(re.search(r"计划投资|预计|目标|披露|投产|动工|工程|安装|订单|调整|利率|同比|环比", sentence))
            score += bool(re.search(r"\d", sentence))
            fragments.append((-score, idx, sentence))
        chosen = []
        for _, idx, sentence in sorted(fragments):
            if len(chosen) < 3 and len(sentence) <= limit:
                chosen.append((idx, sentence))
                limit -= len(sentence) + 1
        summary = "。".join(s for _, s in sorted(chosen))
    else:
        summary = quote[:320]
    material = dict(id="E", title=title[:180], excerpt=summary,
                    status=event.get("fact_status"), phase=event.get("phase"),
                    published=event.get("released_at"), scheduled=event.get("scheduled_at"),
                    pending=bool(PLAN.search(title) or (EXPANSION.search(title) and PLAN.search(quote[:500]))))
    if event.get("broadcast"):
        material["broadcast_day"] = event["date"]
    if event.get("accepted_at"):
        material["accepted_at"] = event["accepted_at"]
    if event.get("actual") is not None:
        material.update(actual=event["actual"], unit=event.get("unit"), period=event.get("reference"))
    if event.get("lpr_check"):
        material["official_check"] = event["lpr_check"]["quote"][:170]
    price = next((row for row in event.get("market_responses", [])
                  if target["id"] and row.get("asset_id") == target["id"]), None)
    if price:
        material["close_comparison"] = {k: price.get(k) for k in ("from", "to", "adjustment")}
        material["close_comparison"]["change"] = "{:.2%}".format(price["change"])
    return material


def _similar(x, y):
    if x == y or (min(len(x), len(y)) >= 10 and (x in y or y in x)):
        return True
    return SequenceMatcher(None, x[:100], y[:100], autojunk=False).ratio() > .79


def _requirements(event):
    """A shared country, issuer or common word alone does not establish relevance."""
    title = event["title"]
    rules = []
    for applies, needed in (
        ("港股|恒生指数", "港股|恒生|港交所|香港股市|恒指"),
        ("美股|纳斯达克|标普500", "美股|纳斯达克|标普500|纳指|道琼斯"),
        ("美国|美联储|非农|FOMC", "美国|美联储|非农|FOMC|美债|美联邦"),
        ("绿证", "绿证"), ("中间价", "中间价"), ("LPR|贷款市场报价利率", "LPR|贷款市场报价利率"),
        ("GDP|国内生产总值", "GDP|国内生产总值"), ("PCE|个人消费支出", "PCE|个人消费支出"),
        ("CPI|居民消费价格", "CPI|居民消费价格"), ("PPI|工业生产者出厂价格", "PPI|工业生产者出厂价格"),
        ("芯片|ASIC|转码", "芯片|ASIC|转码"), ("算力|编程|网络防御", "算力|编程|网络防御"),
        ("新能源汽车", "新能源汽车|新能源车|电动汽车"),
    ):
        if re.search(applies, title, re.I):
            rules.append(re.compile(needed, re.I))
    if event.get("kind") == "calendar" and event.get("country") == "CN":
        rules.append(re.compile("中国|我国|全国|人民银行|国家统计局|中国央行"))
    return rules


def related_web(topic, text):
    """A generic word such as 工厂/利率 is insufficient for a named project or macro release."""
    if any(not p.search(text) for p in _requirements({"title": topic})):
        return False
    companies = [p for p in PUBLIC_SUBJECTS if p.search(topic)]
    if companies and not any(p.search(text) for p in companies):
        return False
    for needle, accepted in (("Cybercab", "Cybercab|赛博出租车"), ("柏林", "柏林|Berlin|格林海德"),
                             ("美联储|FOMC", "美联储|FOMC|联邦公开市场委员会|Federal Reserve"),
                             ("非农", "非农|nonfarm")):
        if re.search(needle, topic, re.I) and not re.search(accepted, text, re.I):
            return False
    terms = [t for t in topic.split() if t not in ("美国", "中国", "核心")]
    return bool(companies or signals.pattern(terms).search(text))


def related(data, event, target, cutoff):
    """Shortlist at most three distinct headlines. Limit before joins, including on sparse topics."""
    if event.get("kind") == "housing":
        return [], dict(channels=0, partial=[], window_days=7, capped=0, aggregate_only=True)
    cutoff = core.dt(cutoff).astimezone(core.UTC)
    t = event["title"]
    requirements = _requirements(event)
    anchor = feed.normalized_title(t)
    primary = event.get("corpus", {}).get("id")
    specific = [w for w in keywords(t) if w not in {"中国", "美国", "核心", "利率", "工厂"}]
    expansion = EXPANSION.search(t)
    if expansion:
        specific += ["投产", "建厂", "扩产", "交付", "订单", "产能", "资本开支", "工厂", "成本"]
    if "LPR" in t.upper() or "贷款市场报价利率" in t:
        specific += ["LPR", "贷款市场报价利率", "存款利率", "净息差", "重定价"]
    subjects = signals.names(target["id"], target["name"], "")[0] if target["id"] else None
    # An issuer's other factories or regions do not corroborate this project.
    projects = [s.casefold() for s in re.findall(r"[A-Za-z][A-Za-z0-9-]{4,}", t)
                if not (subjects and subjects.search(s))] if expansion else []
    terms = list(dict.fromkeys(w.casefold() for w in specific))
    named = target["basis"] in ("企业点名", "正文提及")
    extra = [w.casefold() for w in re.findall(r"[A-Za-z]{4,16}|[\u4e00-\u9fff]{4,}", t)
             if w not in ("有限公司", "股份有限公司") and len(w) < 12]
    stats = dict(channels=0, partial=[], window_days=7, capped=0)
    if not terms and not subjects and not extra:
        return [], stats
    candidates = []
    for key in corpus.ACTIVE:
        db = corpus.location(data, key) / "index.sqlite3"
        if not db.is_file():
            continue
        try:
            with corpus.connect(data, key) as c:
                c.execute("PRAGMA busy_timeout=250")
                rows = c.execute("""SELECT a.id,a.title,a.publisher,a.published,p.fetched
                    FROM (SELECT id,title,publisher,published,page FROM articles
                          WHERE published BETWEEN ? AND ? ORDER BY published DESC LIMIT ?) a
                    JOIN pages p ON p.id=a.page WHERE p.fetched<=?""",
                    (corpus.stamp(cutoff - timedelta(days=7)), corpus.stamp(cutoff),
                     CAP, cutoff.isoformat()))
                count = 0
                for row in rows:
                    count += 1
                    title = row["title"]
                    lower = title.casefold()
                    hits = sum(word in lower for word in terms)
                    if not hits and not any(word in lower for word in extra):
                        continue
                    if any(not pattern.search(title) for pattern in requirements):
                        continue
                    if event.get("kind") == "calendar" and re.search(
                            r"总统|如果|回应|发言|称[，：]|表示|将会|外盘看点|[?？]|占.{0,8}GDP|GDP.{0,4}(?:比重|比率|之比|占比)|赤字|债务",
                            title, re.I):
                        continue
                    same = bool(subjects and subjects.search(title))
                    if named and terms and (not hits or ("订单" in t and "芯片" in t and hits < 2)):
                        continue
                    same_project = any(p in lower for p in projects)
                    if projects and (not same_project or hits < 2):
                        continue
                    if named and not same and not same_project:
                        continue
                    if not named and not same and not hits:
                        continue
                    if (row["id"].hex() == primary or signals.NOISE.search(title)
                            or signals.currency_lookup(title) or "新闻联播" in row["publisher"]
                            or core.dt(row["fetched"]) > cutoff):
                        continue
                    if not same and len(terms) > 1 and hits < 2 and terms[0] not in lower:
                        continue
                    score = hits + 3*same + int(key == "npr")
                    candidates.append((score, row["published"], key, row))
                stats["channels"] += 1
                stats["capped"] += int(count >= CAP)
        except (sqlite3.DatabaseError, corpus.ArchiveError, OSError, ValueError):
            stats["partial"].append(reading.NAMES[key])
    seen, result = [anchor], []
    for _, published, key, row in sorted(candidates, key=lambda r: r[:3], reverse=True)[:100]:
        title = feed.normalized_title(row["title"])
        if any(_similar(title, other) for other in seen):
            continue
        seen.append(title)
        result.append(dict(id="L" + str(len(result)+1), title=row["title"][:160],
                           publisher=row["publisher"], published=published,
                           kind="预期或观点" if signals.OPINION.search(row["title"]) else "标题线索",
                           known_at=row["fetched"], source=key, article=row["id"].hex()))
        if len(result) == 3:
            break
    return result, stats
