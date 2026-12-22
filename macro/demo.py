"""Locally generated synthetic experience data; never copies an owner database."""
import json
from pathlib import Path
import sqlite3
from . import core, governance, housing, portfolio
from .store import ClosingConnection, Store

MARKER = 'synthetic-offline-v1'
CUTOFF = '2026-09-09T12:01:00+08:00'


def prepare(root):
    root = Path(root).resolve()
    path = root / 'data' / 'macro.sqlite3'
    if path.exists():
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, factory=ClosingConnection) as c:
            try:
                row = c.execute("SELECT value FROM kv WHERE key='demo_mode'").fetchone()
            except sqlite3.DatabaseError:
                row = None
        if not row or json.loads(row[0]) != MARKER:
            raise ValueError('离线体验只允许空工作区或已标记的合成体验库；请指定新 --workspace')
        return
    store = Store(root)
    store.put('demo_mode', MARKER)
    store.put('profile', portfolio.baseline())
    events = []
    for i, (country, factor, name) in enumerate([
        ('CN', '中国利率', '利率发布'), ('CN', '中国需求', '需求指标'),
        ('US', '美元利率', '政策会议'), ('CN', '人民币汇率', '汇率观察'),
    ]):
        events.append(core.sanitize_event(dict(
            id=f'synthetic-{i}', title=f'合成体验 · {name}', country=country,
            kind='calendar', date='2026-09-09', scheduled_at='2026-09-09T15:00:00+08:00',
            source_url='https://example.com/macrolichi-synthetic', source_name='合成体验数据（非官方事实）',
            quote='为验证事件阅读、资产关联和保存交互而构造；不是实际发生或计划发布的事件。',
            known_at='2026-09-09T10:00:00+08:00', factors=[factor],
            example=True, fact_status='合成示例', reference='固定体验时间，非当前行情',
        )))
    for key, title, factor, quote in [
        ("repo", "隔夜逆回购操作公告", "中国利率",
         "本期按固定利率开展隔夜逆回购，采用数量招标。以下数字均为虚构。\n"
         "隔夜逆回购操作情况\n期限\n操作利率\n投标量\n中标量\n隔夜\n1.40%\n980亿元\n960亿元\n"
         "演示资料室\n2026年9月9日"),
        ("index", "居民消费价格指数月度变化", "中国需求",
         "<article><p>样例中的消费价格同比增幅连续两个月回落。所有数字均为虚构。</p>"
         "<table><caption>居民消费价格同比变化</caption><tr><th>月份</th><th>同比（%）</th></tr>"
         "<tr><td>2026-05</td><td>0.7</td></tr><tr><td>2026-06</td><td>1.2</td></tr>"
         "<tr><td>2026-07</td><td>0.9</td></tr><tr><td>2026-08</td><td>0.6</td></tr></table>"
         "<p>各月均与上年同月比较。</p></article>"),
    ]:
        events.append(core.sanitize_event(dict(
            id="synthetic-" + key, title="合成体验 · " + title, country="CN",
            kind="policy" if key == "repo" else "calendar", date="2026-09-09",
            source_url="https://example.com/macrolichi-synthetic", source_name="合成体验数据",
            quote=quote, released_at="2026-09-09T10:30:00+08:00", known_at="2026-09-09T10:32:00+08:00",
            factors=[factor], example=True, fact_status="合成示例", reference="演示数据",
        )))
    # Calendar changes use invented figures and deliberately generic issuers.
    for month, (day, country, factor, subject) in enumerate([
            (12, "CN", "中国需求", "居民消费价格同比变化"),
            (18, "US", "美元利率", "美国通胀数据发布"),
            (16, "CN", "中国利率", "贷款市场报价利率公布"),
            (20, "CN", "人民币汇率", "人民币汇率月内波动扩大"),
            (14, "CN", "中国需求", "全国零售销售增幅回落"),
            (15, "US", "美元利率", "美联储公布议息结果"),
            (22, "CN", "中国需求", "居民消费价格同比增幅回落"),
            (28, "CN", "人民币汇率", "人民币中间价月度变化"),
            (1, "US", "美元利率", "美国就业数据公布"),
            (1, "CN", "中国需求", "制造业需求指数变化"),
            (9, "US", "美元利率", "美债收益率盘中回落"),
        ], 1):
        stamp = f"2026-{min(month,9):02}-{day:02}T09:30:00+08:00"
        events.append(core.sanitize_event(dict(
            id=f"synthetic-prior-{month}", title="合成体验 · " + subject, country=country, kind="news",
            source_url="https://example.com/macrolichi-synthetic", source_name="合成市场资料",
            quote="虚构指标，仅用于比较同一时段的不同线索。", date=stamp[:10], released_at=stamp, known_at=stamp,
            factors=[factor], example=True, fact_status="合成示例",
        )))
    store.upsert_events(governance.normalize_events(store,events))
    for code, currency, values in [
        ("600036.SH", "CNY", [30, 32, 31, 33]), ("300750.SZ", "CNY", [50, 52, 54, 53]),
        ("BABA", "USD", [66, 70, 72, 73]), ("00700.HK", "HKD", [99, 107, 113, 110]),
    ]:
        prices = []
        for day, value in zip(("2026-01-08","2026-06-08","2026-09-01","2026-09-08"), values):
            stamp = day + ("T16:00:00-04:00" if currency == "USD" else "T16:00:00+08:00")
            prices.append(core.validate_price(dict(asset_id=code, date=day, close=value, currency=currency,
                available_at=stamp, close_at=stamp, source_name="合成价格", source_url="https://example.com/demo",
                adjustment="adjusted", example=True)))
        store.save_prices(prices)
    for month in ['2026-06', '2026-07', '2026-08']:
        rows = [dict(month=month, city=city, market=market, area=area,
                     mom=round(99.5 + (i % 9) / 10, 1), yoy=round(98 + (i % 8) / 10, 1),
                     extra=None, extra_label=None, base_year=2025)
                for i, city in enumerate(housing.CITIES)
                for market in housing.TYPES for area in housing.AREAS]
        release_day = f"2026-{int(month[-2:])+1:02}-09"
        release = dict(month=month, title='合成体验住宅指数（非真实城市数据）',
                       published_at=release_day+'T09:30:00+08:00',
                       source_url='https://example.com/macrolichi-synthetic',
                       base_year=2025, parser_version=MARKER, missing_values=[],
                       method_note='合成数据仅用于交互验证，不用于研究或投资判断。')
        release.update(synthetic=True,source_name='合成体验数据（非官方事实）')
        release['version'] = core.digest([release, rows])
        housing.save_release(store, release, rows, known_at=release_day+'T10:00:00+08:00')


# Editorial exercises, never presented as generated results or a person's real views.
LENSES = {
    "duan": "把短期条件变化和顾客愿意长期付钱的原因分开。后者有什么变化？",
    "feng": "反过来想，假如最坏的情形没有出现，今天的担忧还有多少依据？",
    "qiu": "先查损失由谁承担，再比较收益能不能覆盖这份风险。",
    "deng": "从需求到生产再到回款，一次公告改变了其中的哪一步？",
    "li": "先看这笔钱能用多久，再看同期限资金的价格。量和价可以朝不同方向走。",
    "zhang": "假如这种变化持续几年，谁有能力继续投入？回报靠什么兑现？",
    "buffett": "把临时省下的钱剔除。明年同样的资本还能留下多少现金？",
    "lynch": "找一个能在业务里数出来的变化。销量或订单能不能和新闻对上？",
    "marks": "把最晚到账日往后挪一挪。判断错了，哪一笔支出会先受影响？",
    "dalio": "收入、信用和支出有不同的节奏，先找这条消息最先影响的一项。",
    "soros": "市场的预期会改变参与者的行为。变化会强化原来的判断，还是逐渐抵消它？",
    "livermore": "单次价格跳动说明不了趋势。下一次回落时，成交和价格还相互印证吗？",
}


def examples(event, styles):
    key = event["id"]
    if key == "synthetic-repo":
        check = "投标 980 亿元，中标 960 亿元，相差 20 亿元。要算净投放，还得找同日到期量。"
    elif key == "synthetic-index":
        check = "6 月至 8 月的同比增幅从 1.2% 回落到 0.6%。价格仍高于上年同月，表里没有月环比。"
    elif event["kind"] == "housing":
        check = "在表中对照新房和二手住宅的环比方向。同一座城市的两个市场可能并不同步。"
    else:
        check = "先在日历中核对这项指标的公布时间。当前只有日程，等结果发布后再与前值比较。"
    return dict(check=check, lenses={k: LENSES[k] for k in styles})


def period_example(info, styles):
    checks = {
        "day": "同一天的公开市场操作、价格指数和海外利率消息各自反映不同期限，不能据此断定融资成本同步变化。",
        "month": "先对齐本月的实际观察日期，再把业务需求和融资成本分开核对。单只证券涨跌无法代表整个组合。",
        "year": "把每月材料按时间排开，区分反复出现的主题和仅出现一次的消息，回看原先判断赖以成立的条件。",
    }
    return dict(check=checks[info["period"]], lenses={k: LENSES[k] for k in styles})
