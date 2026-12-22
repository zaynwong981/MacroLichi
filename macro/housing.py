"""Versioned official housing facts and private, local-only property scenarios."""
import copy
import json
import math
import re
from datetime import datetime
from urllib.parse import urlsplit
from bs4 import BeautifulSoup
from . import core

CITIES = '北京 天津 石家庄 太原 呼和浩特 沈阳 大连 长春 哈尔滨 上海 南京 杭州 宁波 合肥 福州 厦门 南昌 济南 青岛 郑州 武汉 长沙 广州 深圳 南宁 海口 重庆 成都 贵阳 昆明 西安 兰州 西宁 银川 乌鲁木齐 唐山 秦皇岛 包头 丹东 锦州 吉林 牡丹江 无锡 徐州 扬州 温州 金华 蚌埠 安庆 泉州 九江 赣州 烟台 济宁 洛阳 平顶山 宜昌 襄阳 岳阳 常德 韶关 湛江 惠州 桂林 北海 三亚 泸州 南充 遵义 大理'.split()
AREAS = {'all':'总体','le90':'90㎡及以下','90_144':'90–144㎡','gt144':'144㎡以上'}
TYPES = {'new':'新建商品住宅','second':'二手住宅'}
RULE = 'housing-2026-10-28.1'


def initialize(store):
    with store.connect() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS housing_releases(month TEXT,version TEXT,source_url TEXT NOT NULL,
          published_at TEXT NOT NULL,known_at TEXT NOT NULL,raw_id TEXT,body TEXT NOT NULL,
          PRIMARY KEY(month,version));
        CREATE TABLE IF NOT EXISTS housing_facts(month TEXT,city TEXT,market TEXT,area TEXT,version TEXT,
          mom REAL,yoy REAL,extra REAL,extra_label TEXT,base_year INTEGER,
          PRIMARY KEY(month,city,market,area,version),
          FOREIGN KEY(month,version) REFERENCES housing_releases(month,version));
        CREATE INDEX IF NOT EXISTS housing_city ON housing_facts(city,market,area,month);
        CREATE TABLE IF NOT EXISTS housing_documents(id TEXT,version TEXT,kind TEXT,city TEXT,
          published_at TEXT,known_at TEXT,body TEXT NOT NULL,PRIMARY KEY(id,version));
        ''')
        # v0.6 prerelease schema allowed only numeric indices. The official
        # 2020-01 table contains one explicit '--'; preserve that as NULL.
        if any(r['name']=='mom' and r['notnull'] for r in c.execute('PRAGMA table_info(housing_facts)')):
            c.executescript('''
            BEGIN;
            CREATE TABLE housing_facts_nullable(month TEXT,city TEXT,market TEXT,area TEXT,version TEXT,
              mom REAL,yoy REAL,extra REAL,extra_label TEXT,base_year INTEGER,
              PRIMARY KEY(month,city,market,area,version),
              FOREIGN KEY(month,version) REFERENCES housing_releases(month,version));
            INSERT INTO housing_facts_nullable SELECT * FROM housing_facts;
            DROP TABLE housing_facts;
            ALTER TABLE housing_facts_nullable RENAME TO housing_facts;
            CREATE INDEX housing_city ON housing_facts(city,market,area,month);
            COMMIT;
            ''')


def compact(value):
    return re.sub(r'\s+', '', value or '')


def parse_release(raw, url, reference_month=None, inherited_facts=None):
    soup = BeautifulSoup(raw, 'html.parser')
    meta = soup.find('meta', attrs={'name':'ArticleTitle'})
    title = compact(meta.get('content') if meta else soup.title.get_text() if soup.title else '')
    period = re.search(r'(20\d{2})年(\d{1,2})月份?70个大中城市', title)
    if not period:
        # The information-disclosure mirror has a generic HTML title.
        for p in soup.find_all('p'):
            m = re.search(r'(20\d{2})年(\d{1,2})月70个大中城市', compact(p.get_text()))
            if m: period = m; break
    if not period: raise ValueError('未识别官方住宅价格公报月份')
    bulletin_month = f'{int(period[1]):04d}-{int(period[2]):02d}'
    month = reference_month or bulletin_month
    if reference_month and not (reference_month == '2011-01' and bulletin_month == '2011-02' and inherited_facts):
        raise ValueError('仅允许有原始总体数据的2011年1月分类补表')
    datetime.strptime(month, '%Y-%m')
    meta = soup.find('meta', attrs={'name':'PubDate'})
    stamp = meta.get('content','') if meta else ''
    if not stamp:
        # Older official pages show the original timestamp in the article
        # header, even when their URL was migrated in 2023.
        header=soup.select_one('.detail-title-des, .detail-header, .header-title, .article-header')
        if header:
            match=re.search(r'20\d{2}[/\-]\d{2}[/\-]\d{2}\s+\d{2}:\d{2}',header.get_text(' ',strip=True))
            if match:stamp=match[0]
    if not stamp:
        text = soup.get_text(' ',strip=True)
        m = re.search(r'成文日期\s*(20\d{2})年(\d{1,2})月(\d{1,2})日',text)
        if m: stamp = f'{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}'
    stamp = stamp.strip().replace('/','-').replace(' ','T')
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?)?', stamp):
        raise ValueError('缺少可核验的公报日期，不使用URL日期猜测')
    # A date-only mirror is bounded at end-of-day for conservative point-in-time use.
    published = stamp + ('T23:59:59' if len(stamp)==10 else ':00' if len(stamp)==16 else '') + '+08:00'
    if core.dt(published) > core.dt(core.now()): raise ValueError('公报发布时间在未来')
    if month < '2011-01':
        raise ValueError('2011年前采用旧统计方案，须使用独立历史采集适配器')
    base = 2025 if month >= '2026-01' else 2020 if month >= '2021-01' else 2015 if month >= '2016-01' else 2010
    facts = {(f['city'],f['market'],f['area']):dict(f) for f in (inherited_facts or [])}; missing_values=[]
    for table in soup.find_all('table'):
        rows = table.find_all('tr')
        heading = compact(''.join(row.get_text() for row in rows[:3]))
        label = ''
        own_title = compact(rows[0].get_text()) if rows else ''
        if own_title.startswith('城市'):
            for previous in table.find_all_previous(['p','h2','h3']):
                previous_text = compact(previous.get_text())
                if re.match(r'表\d+[：:]',previous_text):
                    if '变动对比表' in previous_text or re.search(r'15个.*城市',previous_text):
                        heading = '变动对比表'  # explicit exclusion before semantic role parsing
                    break
        if '变动对比表' in heading or re.search(r'15个.*城市', heading):
            continue  # half-month/hotspot subset is not the monthly 70-city table
        if re.fullmatch(r'表[1-4][：:]住宅销售价格指数', own_title):
            label = own_title
        elif any(word in heading for word in ('新建商品住宅', '二手住宅', '新建住宅')):
            label = heading
        else:
            for prev in table.find_all_previous(['p','h2','h3']):
                text = compact(prev.get_text())
                if re.match(r'表\d+[：:]', text) and '住宅' in text:
                    label = text; break
        if not label: continue
        if '变动对比表' in label or re.search(r'15个.*城市', label): continue
        # Early bulletins can also carry previous-month area supplements.
        table_period = re.search(r'(20\d{2})年(\d{1,2})月', label)
        if reference_month and not table_period: continue
        if table_period and f'{int(table_period[1]):04d}-{int(table_period[2]):02d}' != month:
            continue
        if '二手住宅' in label:
            market = 'second'
        elif '新建商品住宅' in label:
            market = 'new'
        elif '新建住宅' in label:
            continue
        elif re.fullmatch(r'表[1-4][：:]住宅销售价格指数', label):
            number = int(label[1]); market = 'new' if number in (1,3) else 'second'
        else:
            continue
        overall = not ('分类' in label or '90m' in heading or '90平方米' in heading) if ('二手住宅' in label or '新建商品住宅' in label) else int(label[1]) in (1,2)
        rows = table.find_all('tr')
        headers = compact(''.join(x.get_text() for row in rows[:3] for x in row.find_all(['td','th'],recursive=False)))
        extra_label = '定基' if '定基' in headers else (re.search(r'1[-—–](\d{1,2})月平均',headers).group(0) if re.search(r'1[-—–](\d{1,2})月平均',headers) else '累计' if '累计' in headers else None)
        n = 3 if extra_label else 2
        for tr in rows:
            cells = [compact(x.get_text()).rstrip('*＊') for x in tr.find_all(['td','th'],recursive=False)]
            cells = ['襄阳' if x == '襄樊' else x for x in cells]
            if not cells or cells[0] not in CITIES: continue
            groups = [(0,'all'),(n+1,'all')] if overall else [(0,a) for a in ('le90','90_144','gt144')]
            for offset,area in groups:
                city = cells[offset] if overall and offset < len(cells) else cells[0]
                start = offset+1 if overall else 1 + ('le90','90_144','gt144').index(area)*n
                if city not in CITIES or start+n > len(cells): raise ValueError('住宅表格列数或城市不完整')
                nums = cells[start:start+n]
                if any(x not in ['--','—','…'] and not re.fullmatch(r'\d+(\.\d+)?',x) for x in nums): raise ValueError('住宅指数不是完整数值')
                vals = [None if x in ['--','—','…'] else float(x) for x in nums]
                for name,token,value in zip(['mom','yoy','extra'],nums,vals):
                    if value is None:missing_values.append(dict(city=city,market=market,area=area,field=name,source_token=token))
                if any(x is not None and not 0 < x < 1000 for x in vals): raise ValueError('住宅指数超出合理格式范围')
                fact = dict(month=month,city=city,market=market,area=area,mom=vals[0],yoy=vals[1],extra=vals[2] if n==3 else None,extra_label=extra_label,base_year=base)
                key = (city,market,area)
                if key in facts and facts[key] != fact: raise ValueError('公报重复表存在冲突值')
                facts[key] = fact
    available_areas = ['all'] if month == '2011-01' and len(facts) == 140 else list(AREAS)
    required = {(city,market,area) for city in CITIES for market in TYPES for area in available_areas}
    if set(facts) != required:
        raise ValueError(f'公报未满足70城×两类×四档：{len(facts)}/560，拒收')
    release = dict(month=month,title=(month+'分类补表 · 随'+bulletin_month+'公报发布') if reference_month else title or month+'住宅价格公报',published_at=published,source_url=url,base_year=base,
                   method_note='市辖区，不包括县；2011年起采用住宅新方案，新房不含保障性住房。基期2010/2015/2020/2025分段；跨基期不机械拼接。无成交月份处理以当期原文说明为准。',parser_version=RULE, available_areas=available_areas)
    rows = sorted(facts.values(), key=lambda r:(r['city'],r['market'],r['area']))
    release['missing_values']=list({core.digest(x):x for x in missing_values}.values())
    release['version'] = core.digest([release,rows])
    return release, rows


def save_release(store, release, facts, raw_id=None, known_at=None, run_id=None):
    known = known_at or core.now()
    areas=release.get('available_areas',list(AREAS))
    if areas != list(AREAS) and not (release['month']=='2011-01' and areas==['all']):
        raise ValueError('无效的历史可用面积口径')
    required={(c,m,a) for c in CITIES for m in TYPES for a in areas}
    if len(facts)!=len(required) or {(f['city'],f['market'],f['area']) for f in facts}!=required:
        raise ValueError('仅接收完整且不重复的月度已公布事实（通常560条）')
    if core.dt(known)<core.dt(release['published_at']) or core.dt(known)>core.dt(core.now()):raise ValueError('公报可得时间无效')
    for f in facts:
        if f['month']!=release['month']:raise ValueError('事实与公报月份不一致')
        number(f['mom'],'环比指数',.001,999.999,nullable=True)
        number(f['yoy'],'同比指数',.001,999.999,nullable=True)
        if f.get('extra') is not None:number(f['extra'],'第三列指数',.001,999.999)
    with store.connect() as c:
        c.execute('INSERT OR IGNORE INTO housing_releases VALUES (?,?,?,?,?,?,?)',
          (release['month'],release['version'],release['source_url'],release['published_at'],known,raw_id,json.dumps(release,ensure_ascii=False)))
        for f in facts:
            c.execute('INSERT OR IGNORE INTO housing_facts VALUES (?,?,?,?,?,?,?,?,?,?)',
             (f['month'],f['city'],f['market'],f['area'],release['version'],f['mom'],f['yoy'],f['extra'],f['extra_label'],f['base_year']))
        if run_id:
            c.execute('INSERT OR IGNORE INTO lineage VALUES (?,?,?,?,?)',(run_id,'国家统计局70城','housing',release['month'],release['version']))


def profile(store):
    return store.get('housing_profile', {'cities':['深圳'],'properties':[]})


def number(value, label, low=0, high=1e12, nullable=False):
    if nullable and (value is None or value==''): return None
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(label+'无效')
    return value


def validate_profile(body):
    if not isinstance(body,dict): raise ValueError('房产配置必须为对象')
    cities = body.get('cities',[]); props = body.get('properties',[])
    if not isinstance(cities,list) or not 1 <= len(cities) <= 5 or any(not isinstance(c,str) or c not in CITIES for c in cities) or len(set(cities))!=len(cities): raise ValueError('请选择1–5个70城范围内的城市')
    if not isinstance(props,list) or len(props)>20: raise ValueError('房产档案最多20项')
    result = []; seen=set()
    for p in props:
        if not isinstance(p,dict): raise ValueError('房产档案格式无效')
        alias = p.get('alias',''); id = p.get('id') or core.digest([alias,p.get('city'),len(result)])
        if not isinstance(alias,str) or not 1<=len(alias.strip())<=60 or not isinstance(id,str) or not re.fullmatch(r'[\w-]{1,80}',id) or id in seen: raise ValueError('房产别名或编号无效')
        seen.add(id)
        if p.get('city') not in CITIES or p.get('use') not in ['self','rent','watch'] or p.get('market') not in TYPES: raise ValueError('房产城市、用途或关注市场无效')
        value = number(p.get('value'),'本人估值',nullable=True)
        date = p.get('value_date') or None; basis = p.get('value_basis','')
        if not isinstance(basis,str) or len(basis)>300: raise ValueError('估值依据过长')
        if value is not None:
            try: datetime.strptime(date,'%Y-%m-%d')
            except (TypeError,ValueError): raise ValueError('录入估值时请填写估值日期')
            if date > core.now()[:10] or not basis.strip(): raise ValueError('估值需非未来日期与依据')
        loan = p.get('loan')
        if loan is not None:
            mortgage(loan)
            loan = {k:loan.get(k) for k in ['balance','months','rate','method','kind','tenor','spread_bp','reset_date','reset_months']}
            if loan['tenor'] not in ['1y','5y'] or loan['reset_months'] not in [3,6,12]: raise ValueError('贷款基准期限或重定价周期无效')
            number(loan['spread_bp'],'加点bp',-1000,2000)
            if loan['reset_date']:
                try: datetime.strptime(loan['reset_date'],'%Y-%m-%d')
                except (TypeError,ValueError): raise ValueError('重定价日期无效')
        result.append(dict(id=id,alias=alias.strip(),city=p['city'],use=p['use'],market=p['market'],value=value,value_date=date,value_basis=basis.strip(),loan=loan))
    return {'cities':cities,'properties':result}


def mortgage(body):
    if not isinstance(body,dict): raise ValueError('贷款参数必须为对象')
    p=number(body.get('balance'),'剩余本金'); n=number(body.get('months'),'剩余期数',1,600)
    if int(n)!=n: raise ValueError('剩余期数需为整数月')
    rate=number(body.get('rate'),'当前年利率',0,30)
    method=body.get('method','annuity');kind=body.get('kind','floating')
    if method not in ['annuity','principal'] or kind not in ['floating','fixed']: raise ValueError('仅支持商业贷款等额本息/等额本金与浮动/固定利率')
    delta=number(body.get('delta_bp',0),'情景变化bp',-1000,1000)
    target=rate+delta/100 if kind=='floating' else rate
    if not 0<=target<=30: raise ValueError('情景利率需在0–30%之间')
    def schedule(annual):
        r=annual/1200
        if method=='annuity':
            amount=p/n if r==0 else p*r/(-math.expm1(-n*math.log1p(r)))
            return dict(first=round(amount,2),last=round(amount,2),interest=round(max(0,amount*n-p),2))
        return dict(first=round(p/n+p*r,2),last=round(p/n+p/n*r,2),interest=round(p*r*(n+1)/2,2))
    a,b=schedule(rate),schedule(target)
    return dict(current=a,scenario=b,current_rate=rate,scenario_rate=round(target,4),change_first=round(b['first']-a['first'],2),change_interest=round(b['interest']-a['interest'],2),applies=kind=='floating',
        note='静态敏感性比较：使用当前剩余本金和期数，未模拟重定价前的还款或银行计息日；浮动利率须到合同重定价时核对执行，固定利率不随LPR变化。')


def release_rows(store, cutoff=None):
    cutoff=cutoff or core.now()
    with store.connect() as c:
        rows=c.execute('''SELECT * FROM (SELECT *,row_number() OVER (PARTITION BY month ORDER BY julianday(known_at) DESC,rowid DESC) rank
            FROM housing_releases WHERE julianday(known_at)<=julianday(?) AND julianday(published_at)<=julianday(?)) WHERE rank=1 ORDER BY month''',(cutoff,cutoff)).fetchall()
    return [dict(r) for r in rows]


def documents(store, cutoff=None):
    with store.connect() as c:
        rows=c.execute('''SELECT * FROM (SELECT *,row_number() OVER(PARTITION BY id ORDER BY julianday(known_at) DESC,rowid DESC) rank
         FROM housing_documents WHERE julianday(known_at)<=julianday(?) AND julianday(published_at)<=julianday(?)) WHERE rank=1 ORDER BY published_at DESC''',(cutoff or core.now(),cutoff or core.now())).fetchall()
    return [dict(json.loads(r['body']),known_at=r['known_at']) for r in rows]


def snapshot(store, cutoff=None, conf=None):
    cutoff=cutoff or core.now()
    if conf is None:
        history=[h for h in store.get('housing_profile_history',[]) if core.dt(h['at'])<=core.dt(cutoff)]
        conf=history[-1]['value'] if history else {'cities':['深圳'],'properties':[]}
    releases=release_rows(store,cutoff)
    relevant_cities=set(conf['cities'])|{p['city'] for p in conf['properties']}
    latest=releases[-1] if releases else None
    rows=[]
    if latest:
        with store.connect() as c:
            rows=[dict(r) for r in c.execute("SELECT * FROM housing_facts WHERE month=? AND version=? AND area='all'",(latest['month'],latest['version'])) if r['city'] in relevant_cities]
    docs=[d for d in documents(store,cutoff) if d.get('city') in {'全国',*relevant_cities}]
    return dict(rule_version=RULE,profile=copy.deepcopy(conf),month=latest['month'] if latest else None,release=dict(json.loads(latest['body']),known_at=latest['known_at']) if latest else None,facts=rows,documents=docs,
                note='月度城市统计，不是单套房成交估值或完整市场冷热指标。个人估值与贷款参数仅保存在本机。')


def overview(store, city='深圳', market='second', area='all'):
    if city not in CITIES or market not in TYPES or area not in AREAS: raise ValueError('城市或住宅类型、面积档无效')
    releases=release_rows(store); history=[]
    with store.connect() as c:
        for r in releases:
            f=c.execute('SELECT * FROM housing_facts WHERE month=? AND version=? AND city=? AND market=? AND area=?',(r['month'],r['version'],city,market,area)).fetchone()
            if f: history.append(dict(f,published_at=r['published_at'],known_at=r['known_at'],source_url=r['source_url'],source_urls=json.loads(r['body']).get('source_urls',[r['source_url']])))
        latest=releases[-1] if releases else None
        cities=[dict(f) for f in c.execute("SELECT * FROM housing_facts WHERE month=? AND version=? AND area='all'",(latest['month'],latest['version']))] if latest else []
    start='2011-01';last=core.dt(core.now());lastmonth=(last.year*12+last.month-2)
    target=f'{lastmonth//12:04d}-{lastmonth%12+1:02d}'
    expected=[];year,mon=2011,1
    if store.get('demo_mode'):
        start='2026-06'; target='2026-08'; year,mon=2026,6
    while f'{year:04d}-{mon:02d}'<=target:
        expected.append(f'{year:04d}-{mon:02d}');mon+=1
        if mon==13:year+=1;mon=1
    have={r['month'] for r in releases}
    counts={m:{'up':0,'flat':0,'down':0} for m in TYPES}
    for f in cities:
        if f['mom'] is not None:counts[f['market']]['up' if f['mom']>100 else 'down' if f['mom']<100 else 'flat']+=1
    return dict(city=city,market=market,area=area,history=history,cities=CITIES,areas=AREAS,types=TYPES,latest=cities,counts=counts,
        coverage=dict(first=releases[0]['month'] if releases else None,last=latest['month'] if latest else None,months=len(releases),target_start=start,target_end=target,missing=[m for m in expected if m not in have],facts=sum(70*2*len(json.loads(r['body']).get('available_areas',AREAS)) for r in releases),official_missing_values=sum(len(json.loads(r['body']).get('missing_values',[])) for r in releases)),
        profile=profile(store),documents=documents(store),collection=store.get('housing_collection',{}),documents_collection=store.get('housing_documents_collection',{}),read_at=core.now())


def asset_totals(store, conf=None, financial=None):
    conf=conf if conf is not None else profile(store)
    financial=financial if financial is not None else store.get('profile',{})
    props=[p for p in conf['properties'] if p['use']!='watch']
    values=[p['value'] for p in props if p.get('value') is not None]
    debt=sum((p.get('loan') or {}).get('balance',0) for p in props)
    # No implicit FX or equity-weight conversion. Missing foreign holdings stay unknown.
    assets=financial.get('assets',[])
    cny=[a['holding'] for a in assets if a.get('currency')=='CNY' and a.get('holding') is not None]
    complete=bool(props or assets) and all(p.get('value') is not None and p.get('loan') is not None for p in props) and all(a.get('currency')=='CNY' and a.get('holding') is not None for a in assets)
    gross=sum(values)+sum(cny)
    return dict(property_value=sum(values),loan_balance=debt,financial_cny=sum(cny),gross=gross,net=gross-debt,complete=complete,
        note='仅已录入人民币估值／证券金额范围；外币与缺失金额未折算，不代表完整家庭资产。待购档案不计入持有资产；未填房贷按未声明贷款处理。')


def save_document(store, document, raw_id=None, known_at=None, run_id=None):
    body=copy.deepcopy(document)
    core.dt(body['published_at'])
    if core.dt(body['published_at'])>core.dt(core.now()):raise ValueError('政策/LPR公布时间不能在未来')
    if body['kind'] not in ['policy','lpr'] or not core.url_ok(body['source_url']):raise ValueError('文档类型或来源无效')
    version=core.digest(body)
    known=known_at or core.now()
    body.update(version=version,known_at=known,raw_id=raw_id)
    with store.connect() as c:
        c.execute('INSERT OR IGNORE INTO housing_documents VALUES (?,?,?,?,?,?,?)',(body['id'],version,body['kind'],body['city'],body['published_at'],known,json.dumps(body,ensure_ascii=False)))
        if run_id:c.execute('INSERT OR IGNORE INTO lineage VALUES (?,?,?,?,?)',(run_id,body['source_name'],'housing_document',body['id'],version))


def market_distribution(facts):
    """Anonymous counts at published precision. Never substitute zero for a missing index."""
    groups = []
    for market, name in TYPES.items():
        rows = [f for f in facts if f['market'] == market]
        if len(rows) != len(CITIES) or {f['city'] for f in rows} != set(CITIES):
            return []
        indices = [f['mom'] for f in rows if f['mom'] is not None]
        groups.append(dict(name=name, up=sum(v > 100 for v in indices),
                           flat=indices.count(100), down=sum(v < 100 for v in indices),
                           missing=len(rows) - len(indices)))
    return groups


def calendar_events(store, cutoff, cities, *, releases=None):
    result=[]
    for r in release_rows(store,cutoff) if releases is None else releases:
        d=json.loads(r['body']);day=r['published_at'][:10]
        with store.connect() as c:
            facts = [dict(f) for f in c.execute(
                "SELECT city,market,mom,yoy FROM housing_facts WHERE month=? AND version=? AND area='all'",
                (r['month'],r['version']))]
        rows = [f for f in facts if f['city'] in cities]
        distribution = market_distribution(facts)
        summary='；'.join(f"{f['city']}{TYPES[f['market']]}环比{change_text(f['mom'])}，同比{change_text(f['yoy'])}" for f in rows)
        synthetic = bool(d.get('synthetic'))
        e=core.sanitize_event(dict(id='housing-'+r['month'],title=r['month']+(' · 合成体验住宅指数' if synthetic else ' · 70城住宅销售价格公报'),country='CN',source_url=r['source_url'],source_name=d.get('source_name','国家统计局70城'),quote=summary or d['method_note'],known_at=r['known_at'],released_at=r['published_at'],date=day,reference=r['month'],basis='合成交互样例' if synthetic else '城市市辖区住宅销售价格指数',unit='指数',kind='housing',factors=[],fact_status='合成示例' if synthetic else '官方公报',precision='minute',example=synthetic))
        e.update(calendar_date=day,calendar_start=day,phase='已公布',analysis_status='房产观察 · 本地统计',evidence_strength='官方统计',evidence_reason='城市统计非单套估值',score=0,matches=[],market_responses=[],related_weight=None,surprise=None,version=r['version'],versions=[dict(version=r['version'],known_at=r['known_at'],quote=e['quote'],actual=None,forecast=None,fact_status='官方公报',released_at=r['published_at'])],date_note='北京时间 (GMT+8)',analysis=dict(summary=summary or '查看房产观察中的城市趋势与统计范围。',paths=[],watch=['结合LPR、地方政策和个人合同核对，不从价格指数推断成交热度。']))
        # The selected-city table is local only. Research receives the aggregate below.
        official = (not synthetic and urlsplit(r['source_url']).hostname in {'www.stats.gov.cn', 'stats.gov.cn'}
                    and bool(distribution))
        e.update(housing_rows=rows, housing_counts=distribution, housing_official=official)
        result.append(e)
        if synthetic:
            e['evidence_strength']='合成示例'
            e['versions'][0]['fact_status']='合成示例'
    return result


def change_text(index):
    return '官方缺值' if index is None else f'{index-100:+.1f}%'
