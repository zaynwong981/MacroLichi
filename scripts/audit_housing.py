#!/usr/bin/env python3
"""Read-only replay of stored official raw HTML against current monthly facts."""
import argparse
import gzip
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from macro import housing

FIELDS=('month','city','market','area','mom','yoy','extra','extra_label','base_year')


def audit(root):
    path=Path(root).resolve()/'data'/'macro.sqlite3'
    result=dict(months=0,facts=0,official_nulls=0,raw_replayed=0,errors=[])
    with sqlite3.connect(f'file:{path}?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row
        releases=c.execute('''SELECT * FROM (SELECT *,ROW_NUMBER() OVER
          (PARTITION BY month ORDER BY julianday(known_at) DESC,rowid DESC) AS rank
          FROM housing_releases) WHERE rank=1 ORDER BY month''').fetchall()
        for r in releases:
            try:
                body=json.loads(r['body'])
                if body.get('synthetic'): continue
                raw=c.execute('SELECT o.gzip_body,o.sha256 FROM raw_responses r JOIN raw_objects o USING(sha256) WHERE r.id=?',(r['raw_id'],)).fetchone()
                if not raw: raise ValueError('缺少原始响应')
                content=gzip.decompress(raw['gzip_body'])
                if hashlib.sha256(content).hexdigest()!=raw['sha256']: raise ValueError('原始响应哈希不符')
                options={}
                if r['month']=='2011-01' and body.get('source_urls'):
                    original=c.execute('SELECT o.gzip_body FROM raw_responses r JOIN raw_objects o USING(sha256) WHERE r.url=? ORDER BY r.rowid LIMIT 1',(body['source_urls'][0],)).fetchone()
                    if not original: raise ValueError('缺少一月总体原表')
                    _,inherited=housing.parse_release(gzip.decompress(original[0]).decode(),body['source_urls'][0])
                    options=dict(reference_month='2011-01',inherited_facts=inherited)
                release,facts=housing.parse_release(content.decode(),r['source_url'],**options)
                if release['month']!=r['month']:raise ValueError('统计月与原文不符')
                stored=c.execute('SELECT * FROM housing_facts WHERE month=? AND version=?',(r['month'],r['version'])).fetchall()
                expected={tuple(f[k] for k in FIELDS) for f in facts}
                actual={tuple(f[k] for k in FIELDS) for f in stored}
                if len(stored)!=len(facts) or actual!=expected:raise ValueError(f'存储与重解析不同：{len(actual ^ expected)}行')
                result['months']+=1;result['facts']+=len(stored);result['raw_replayed']+=1
                result['official_nulls']+=sum(f[k] is None for f in stored for k in ('mom','yoy'))
            except Exception as exc:result['errors'].append(dict(month=r['month'],error=str(exc)))
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--workspace',type=Path,default=Path(__file__).resolve().parents[1]);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    r=audit(a.workspace);a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(r,ensure_ascii=False,indent=2));print(json.dumps(r,ensure_ascii=False),flush=True)
    raise SystemExit(bool(r['errors']))
