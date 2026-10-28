#!/usr/bin/env python3
"""Manual/resumable NBS backfill; stores raw responses in the local database."""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from macro.store import Store
from macro.housing_collect import collect, collect_documents, discover_archive
p=argparse.ArgumentParser();p.add_argument('--pages',type=int,default=150);p.add_argument('--refresh',action='store_true');p.add_argument('--discover-archive',action='store_true',help='Search official yearly archives back to 2011');p.add_argument('--workspace',type=Path,default=Path(__file__).resolve().parents[1]);a=p.parse_args()
store=Store(a.workspace)
if a.discover_archive:discover_archive(store,lambda m:print(m,flush=True))
result=collect(store,lambda m:print(m,flush=True),a.pages,a.refresh)
result['reference_documents']=collect_documents(store)
print(json.dumps(result,ensure_ascii=False),flush=True)
