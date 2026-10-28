"""Community historical archive, deliberately outside official housing facts."""
import csv
import hashlib
import io
import json
import math
from . import core, housing, governance

URL = 'https://github.com/hugohe3/70cityprice/blob/main/70cityprice.csv'
SOURCE = '70cityprice社区整理（待官方逐项核验）'
COLUMNS = {
    ('new','all'):'CommodityHouseIDX', ('second','all'):'SecondHandIDX',
    ('new','le90'):'CommodityBelow90IDX', ('new','90_144'):'Commodity144IDX',
    ('new','gt144'):'CommodityAbove144IDX', ('second','le90'):'SecondHandBelow90IDX',
    ('second','90_144'):'SecondHand144IDX', ('second','gt144'):'SecondHandAbove144IDX',
}


def initialize(store):
    with store.connect() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS housing_archive_sets(
          version TEXT PRIMARY KEY,known_at TEXT NOT NULL,raw_id TEXT,body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS housing_archive_facts(
          version TEXT NOT NULL REFERENCES housing_archive_sets(version),month TEXT,city TEXT,
          market TEXT,mom REAL,yoy REAL,PRIMARY KEY(version,month,city,market));
        ''')


def inspect(raw, store=None):
    version = hashlib.sha256(raw).hexdigest()
    blob = hashlib.sha1(f'blob {len(raw)}\0'.encode()+raw).hexdigest()
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    if not {'DATE','CITY','FixedBase',*COLUMNS.values()} <= set(reader.fieldnames or []):
        raise ValueError('历史CSV缺少必需字段')
    records = {}; months = set(); count = 0
    for row in reader:
        y,m,d = map(int,row['DATE'].split('/'))
        if d != 1: raise ValueError('统计月必须以月首标识')
        month = f'{y:04d}-{m:02d}'
        core.dt(month+'-01T00:00:00+08:00')
        city = '襄阳' if row['CITY'] == '襄樊' else row['CITY']
        if city not in housing.CITIES or row['FixedBase'] not in ['同比','环比','定基比']:
            raise ValueError('历史城市或指标类型无效')
        key = (month,city,row['FixedBase'])
        if key in records: raise ValueError('历史CSV主键重复')
        parsed = {}
        for col in COLUMNS.values():
            value = row[col].strip()
            parsed[col] = float(value) if value else None
            if parsed[col] is not None and (not math.isfinite(parsed[col]) or not 0 < parsed[col] < 1000):
                raise ValueError('历史CSV指数格式或范围无效')
        records[key] = parsed
        months.add(month); count += 1
    old_months = [f'{y}-{m:02d}' for y in range(2006,2011) for m in range(1,13)]
    facts = []
    for month in old_months:
        for city in housing.CITIES:
            for market in housing.TYPES:
                col = COLUMNS[market,'all']
                mom = (records.get((month,city,'环比')) or {}).get(col)
                yoy = (records.get((month,city,'同比')) or {}).get(col)
                if mom is None or yoy is None: raise ValueError('2006–2010总体环比/同比不完整')
                facts.append(dict(month=month,city=city,market=market,mom=mom,yoy=yoy))
    checks = dict(compared_values=0, differences=0, community_missing=0, examples=[])
    if store:
        with store.connect() as c:
            for release in housing.release_rows(store):
                for fact in c.execute('SELECT * FROM housing_facts WHERE month=? AND version=?',(release['month'],release['version'])):
                    col = COLUMNS[fact['market'],fact['area']]
                    for field,base in [('mom','环比'),('yoy','同比')]:
                        other = (records.get((fact['month'],fact['city'],base)) or {}).get(col)
                        if other is None:
                            if fact[field] is not None: checks['community_missing'] += 1
                            continue
                        if fact[field] is None: continue
                        checks['compared_values'] += 1
                        if abs(fact[field]-other) > .00001:
                            checks['differences'] += 1
                            if len(checks['examples']) < 10:
                                checks['examples'].append(dict(month=fact['month'],city=fact['city'],market=fact['market'],area=fact['area'],field=field,official=fact[field],community=other))
    report = dict(sha256=version,git_blob_sha=blob,csv_rows=count,months=len(months),first=min(months),last=max(months),
        historical_months=60,historical_facts=len(facts),crosscheck=checks,source_url=URL,
        verification='待官方逐项核验；结构连续性与重叠区间比对不等于旧年份原文核验。',
        ignored_columns='不使用第三方定基比列，不补面积分类，不覆盖官方主表。')
    return report,facts


def import_archive(store, raw, expected_blob):
    report, facts = inspect(raw, store)
    if report['git_blob_sha'] != expected_blob: raise ValueError('历史CSV与指定Git Blob不一致')
    initialize(store)
    capture = governance.Capture(store)
    try:
        raw_id = capture.raw(SOURCE,URL,None,raw.decode('utf-8'))
        known = core.now()
        with store.connect() as c:
            c.execute('INSERT OR IGNORE INTO housing_archive_sets VALUES (?,?,?,?)',
                (report['sha256'],known,raw_id,json.dumps(report,ensure_ascii=False)))
            c.execute('UPDATE housing_archive_sets SET raw_id=? WHERE version=?',(raw_id,report['sha256']))
            for f in facts:
                c.execute('INSERT OR IGNORE INTO housing_archive_facts VALUES (?,?,?,?,?,?)',
                    (report['sha256'],f['month'],f['city'],f['market'],f['mom'],f['yoy']))
            c.execute('UPDATE ingest_runs SET ended_at=?,status=?,summary=?,heartbeat_at=? WHERE id=?',
                (known,'complete',json.dumps(report,ensure_ascii=False),known,capture.id))
        return report
    except Exception as exc:
        capture.fail(type(exc).__name__)
        raise


def overview(store, city='深圳', market='second'):
    if city not in housing.CITIES or market not in housing.TYPES: raise ValueError('城市或住宅类型无效')
    with store.connect() as c:
        dataset = c.execute('SELECT * FROM housing_archive_sets ORDER BY rowid DESC LIMIT 1').fetchone()
        rows = c.execute('SELECT month,city,market,mom,yoy FROM housing_archive_facts WHERE version=? AND city=? AND market=? ORDER BY month',
            (dataset['version'],city,market)).fetchall() if dataset else []
    return dict(city=city,market=market,history=[dict(r) for r in rows],metadata=json.loads(dataset['body']) if dataset else None,
        known_at=dataset['known_at'] if dataset else None,source_name=SOURCE,source_url=URL)
