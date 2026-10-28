#!/usr/bin/env python3
"""Explicit import of an approved, SHA-verified community archive. No download."""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from macro.housing_archive import import_archive
from macro.store import Store

if __name__ == '__main__':
    p=argparse.ArgumentParser()
    p.add_argument('csv',type=Path)
    p.add_argument('--expected-blob',required=True)
    p.add_argument('--workspace',type=Path,default=Path(__file__).resolve().parents[1])
    a=p.parse_args()
    print(json.dumps(import_archive(Store(a.workspace),a.csv.read_bytes(),a.expected_blob),ensure_ascii=False,indent=2))
