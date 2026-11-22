"""Explicit local v0.4 upgrade. Backup, apply asset pool/default provider, optionally refresh."""
import argparse
import copy
import json
import os
import sqlite3
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from macro import core, portfolio, sources, governance
from macro.service import Service


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--collect',action='store_true')
    parser.add_argument('--generate',action='store_true')
    parser.add_argument('--since',help='Explicit ISO timestamp for bounded corpus gap (max 31 days)')
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    path=root/'data/macro.sqlite3'
    backup=root/'data/backups'/('pre-v0.4.0-'+core.now().replace(':','-')+'.sqlite3')
    backup.parent.mkdir(parents=True,exist_ok=True)
    os.chmod(backup.parent,0o700)
    with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True) as src, sqlite3.connect(backup) as dest:
        src.backup(dest)
    os.chmod(backup,0o600)
    service=Service(root)
    if not service.store.get('migration:v0.4.0'):
        current=service.store.get('profile')
        old={a['id']:a for a in current['assets']}
        p=portfolio.baseline()
        for a in p['assets']:
            for k in ['holding','weight','industry','confirmed','exposure_basis']:
                if k in old.get(a['id'],{}): a[k]=old[a['id']][k]
        known={a['id'] for a in p['assets']}
        p['assets'] += [copy.deepcopy(a) for a in current['assets'] if a['id'] not in known and a['id']!='601899.SH']
        p['base_currency']=current.get('base_currency','CNY')
        p['horizon']=portfolio.horizon(current.get('horizon'))
        p['weight_scope']='partial'
        core.validate_assets(p)
        service.store.put('profile',p)
        service.store.put('profile:'+core.digest(p),p)
        settings=service.store.get('settings') or {'calendar_view':'week','glossary':True}
        service.save_settings({**settings,'llm_provider':'deepseek'})
        service.store.put('migration:v0.4.0',{'at':core.now(),'assets':[a['id'] for a in p['assets']]})
    summary={'version':core.VERSION,'at':core.now(),'assets':len(service.store.get('profile')['assets']),'provider':service.llm_provider(),'backup':backup.name}
    if args.collect:
        capture=governance.Capture(service.store)
        try:
            events,prices,fx,statuses=sources.collect(service.store.get('profile')['assets'],lambda x:print(x,flush=True),capture=capture,since=args.since)
            summary['ingest']=capture.ingest(events,prices,fx,statuses)
            summary['sources']=statuses
            service.remember_snapshot('source_status',statuses,core.now())
            if fx:service.remember_snapshot('fx',fx,fx['fetched_at'])
        except Exception as e:
            capture.fail(type(e).__name__)
            raise
    r=service.build(core.now(),use_llm=args.generate)
    summary['report']={'id':r['id'],'mode':r['mode'],'cutoff':r['cutoff'],'events':len(r['events']),'run':r['run']}
    out=root/'data/governance/v0.4.0-update.json';out.parent.mkdir(exist_ok=True,parents=True)
    out.write_text(json.dumps(summary,ensure_ascii=False,indent=2));os.chmod(out,0o600)
    print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)

if __name__=='__main__':main()
