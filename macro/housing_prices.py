"""City-level third-party residential sample prices, separate from NBS indices."""
import json
import re
from bs4 import BeautifulSoup
from . import core, housing

SOURCE = 'FBMQuant · 百城住宅固定样本'
URL = 'https://www.fbmquant.cn/research/market-price-index'


def parse_page(html):
    panel = BeautifulSoup(html, 'html.parser').select_one('#city-price-detail')
    if not panel:
        raise ValueError('缺少城市价格明细')
    text = panel.get_text('', strip=True)
    match = re.search(r'(' + '|'.join(housing.CITIES) + r')(新房|二手房)样本均价单位：元/平方米', text)
    table = panel.find('table')
    if not match or not table or [v.get_text(strip=True) for v in table.select('thead th')][:2] != ['月份','样本均价']:
        raise ValueError('城市、样本均价或单位不匹配')
    rows = {}
    for tr in table.select('tbody tr'):
        cells = [td.get_text('',strip=True) for td in tr.find_all('td')]
        if len(cells) < 2 or not re.fullmatch(r'20\d\d\.(?:0[1-9]|1[0-2])', cells[0]):
            raise ValueError('统计月无效')
        value = re.fullmatch(r'([\d,]+(?:\.\d+)?)元/平方米', cells[1])
        month = cells[0].replace('.', '-')
        if not value or month in rows or month > core.now()[:7]:
            raise ValueError('样本价格、月份或单位无效')
        price = float(value[1].replace(',',''))
        if price <= 0:
            raise ValueError('样本均价必须为正数')
        rows[month] = price
    if len(rows) < 2:
        raise ValueError('至少需要两期样本价')
    return match[1], {'新房':'new','二手房':'second'}[match[2]], rows


def ingest(store, html):
    city, market, observations = parse_page(html)
    key = 'housing_sample_prices:' + city + ':' + market
    with store.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        prior = c.execute('SELECT value FROM kv WHERE key=?', (key,)).fetchone()
        data = json.loads(prior[0]) if prior else {}
        data.update(observations)
        c.execute('INSERT OR REPLACE INTO kv VALUES (?,?)', (key,json.dumps(data)))
        receipt = dict(city=city, market=market, source=URL, observed=observations,
                       known_at=core.now(), unit='元/平方米')
        c.execute('INSERT OR IGNORE INTO kv VALUES (?,?)',
                  ('housing_price_import:'+core.digest([city,market,observations]),json.dumps(receipt,ensure_ascii=False)))
    return city, market, len(observations)


def history(store, city, market):
    values = store.get('housing_sample_prices:' + city + ':' + market, {})
    return [dict(month=m, price=v, source_url=URL, source_name=SOURCE) for m,v in sorted(values.items())]
