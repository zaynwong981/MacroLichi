"""Locally generated synthetic experience data; never copies an owner database."""
import json
from pathlib import Path
import sqlite3
from . import core, housing, portfolio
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
    store.upsert_events(events)
    for month in ['2026-06', '2026-07', '2026-08']:
        rows = [dict(month=month, city=city, market=market, area=area,
                     mom=round(99.5 + (i % 9) / 10, 1), yoy=round(98 + (i % 8) / 10, 1),
                     extra=None, extra_label=None, base_year=2025)
                for i, city in enumerate(housing.CITIES)
                for market in housing.TYPES for area in housing.AREAS]
        release = dict(month=month, title='合成体验住宅指数（非真实城市数据）',
                       published_at='2026-09-09T09:30:00+08:00',
                       source_url='https://example.com/macrolichi-synthetic',
                       base_year=2025, parser_version=MARKER, missing_values=[],
                       method_note='合成数据仅用于交互验证，不用于研究或投资判断。')
        release.update(synthetic=True,source_name='合成体验数据（非官方事实）')
        release['version'] = core.digest([release, rows])
        housing.save_release(store, release, rows, known_at='2026-09-09T10:00:00+08:00')
