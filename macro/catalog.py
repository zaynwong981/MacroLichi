"""Read-only browser of the local data baseline; never invokes providers or LLMs."""
import json
from contextlib import contextmanager
from . import core, reading

MODELS = {
    'events': '''SELECT event_id AS id, event_date AS date, source_name AS source,
        title, country, kind, known_at, quote_clean, calendar_summary, quality_status,
        flags, source_url, cleaner_version FROM event_records
        WHERE rowid IN (SELECT rid FROM (
          SELECT rowid AS rid, ROW_NUMBER() OVER (PARTITION BY event_id ORDER BY julianday(known_at) DESC,
            cleaner_version DESC,event_version DESC) AS rank FROM event_records
        ) WHERE rank=1)''',
    'prices': '''SELECT asset_id AS id, date,
        coalesce(json_extract(body,'$.source_name'),'未标注来源') AS source,
        json_extract(body,'$.close') AS value,
        json_extract(body,'$.currency') AS currency,
        json_extract(body,'$.adjustment') AS adjustment,
        json_extract(body,'$.available_at') AS known_at,
        json_extract(body,'$.source_url') AS source_url FROM prices
        WHERE rowid IN (SELECT rid FROM (
          SELECT rowid AS rid, ROW_NUMBER() OVER (PARTITION BY asset_id,date ORDER BY
            julianday(json_extract(body,'$.available_at')) DESC,rowid DESC) AS rank FROM prices
        ) WHERE rank=1)''',
    'fx': '''SELECT pair AS id,date,'Federal Reserve H.10' AS source,value,
        available_at AS known_at,source_url FROM (
          SELECT *,ROW_NUMBER() OVER (PARTITION BY pair,date ORDER BY julianday(available_at) DESC,version DESC) AS rank
          FROM fx_observations
        ) WHERE rank=1''',
}


@contextmanager
def connect(store):
    # macOS SQLite can return SQLITE_IOERR_LOCK if a read-only file descriptor
    # owns a shared lock and another thread opens the same database for writing.
    # Match Store's open mode and enforce read-only SQL on this connection.
    c = store.connect()
    try:
        c.execute('PRAGMA query_only=ON')
        c.execute('BEGIN')
        yield c
    finally:
        c.rollback()
        c.close()


def overview(store):
    counts, sources = {}, []
    with connect(store) as c:
        for kind, sql in MODELS.items():
            rows = c.execute('WITH current AS ('+sql+') SELECT source,count(*) AS count,min(date) AS first,max(date) AS last FROM current GROUP BY source ORDER BY count(*) DESC,source').fetchall()
            counts[kind] = sum(r['count'] for r in rows)
            sources.extend(dict(r, category=kind) for r in rows)
        latest = c.execute('SELECT max(fetched_at) FROM raw_responses').fetchone()[0]
        quality = [dict(r) for r in c.execute('WITH current AS ('+MODELS['events']+') SELECT quality_status,count(*) AS count FROM current GROUP BY quality_status')]
        versions = c.execute('SELECT count(*) FROM events').fetchone()[0]
        housing=dict(c.execute('SELECT count(DISTINCT month) months,min(month) first,max(month) last FROM housing_releases').fetchone())
        housing['facts']=c.execute('SELECT count(*) FROM housing_facts').fetchone()[0]
        housing['documents']=c.execute('SELECT count(DISTINCT id) FROM housing_documents').fetchone()[0]
    return {'counts':counts,'sources':sources,'corpus':reading.inventory(store.path.parent),'checks':store.get('source_status', []),'latest_collection':latest,'read_at':core.now(),'event_versions':versions,'quality':quality,'housing':housing}


def records(store, kind='events', source='', query='', page=1):
    if kind not in MODELS or not isinstance(page, int) or not 1 <= page <= 100000:
        raise ValueError('无效的数据类型或页码')
    if len(query)>120 or len(source)>200:
        raise ValueError('查询内容过长')
    columns = 'title,calendar_summary,id' if kind=='events' else 'id,date'
    clauses, args = [], []
    if source:
        clauses.append('source=?'); args.append(source)
    if query:
        # Treat %, _ and backslash literally, including user-entered symbols.
        term = '%'+query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
        clauses.append('('+' OR '.join(x+" LIKE ? ESCAPE '\\'" for x in columns.split(','))+')')
        args.extend([term]*len(columns.split(',')))
    where=' WHERE '+' AND '.join(clauses) if clauses else ''
    prefix='WITH current AS ('+MODELS[kind]+') '
    fields = 'id,date,source,title,country,kind,known_at,calendar_summary,quality_status,flags' if kind=='events' else '*'
    with connect(store) as c:
        total = c.execute(prefix+'SELECT count(*) FROM current'+where,args).fetchone()[0]
        pages=max(1,(total+24)//25); page=min(page,pages)
        rows = [dict(r) for r in c.execute(prefix+'SELECT '+fields+' FROM current'+where+' ORDER BY date DESC,id ASC LIMIT 25 OFFSET ?',args+[(page-1)*25])]
    for row in rows:
        if 'flags' in row: row['flags']=json.loads(row['flags'])
    return {'kind':kind,'rows':rows,'total':total,'page':page,'pages':pages,'read_at':core.now()}


def event(store, id):
    if not id or len(id)>140: raise ValueError('事件编号无效')
    with connect(store) as c:
        row=c.execute('WITH current AS ('+MODELS['events']+') SELECT * FROM current WHERE id=?',(id,)).fetchone()
    if not row: raise ValueError('未找到该事件')
    result=dict(row); result['flags']=json.loads(result['flags'])
    return result
