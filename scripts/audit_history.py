#!/usr/bin/env python3
"""Read-only heuristic history audit. Never prints matched credential values."""
import argparse
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = [
    ('credential-shaped-value', re.compile(rb'\b(?:sk-[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9_]{30,}|github_pat_[A-Za-z0-9_]{30,})\b')),
    ('private-key', re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----')),
    ('configured-secret', re.compile(rb'^\s*(?:TUSHARE_TOKEN|DEEPSEEK_API_KEY|ARK_API_KEY)\s*=\s*[\x22\x27]?[A-Za-z0-9_-]{20,}', re.M)),
]


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)


def audit():
    objects = git('rev-list', '--objects', '--all').decode().splitlines()
    findings, media, paths = [], [], []
    scanned = 0
    for line in objects:
        oid, _, name = line.partition(' ')
        if not name or git('cat-file', '-t', oid).strip() != b'blob':
            continue
        scanned += 1
        body = git('cat-file', 'blob', oid)
        for rule, pattern in PATTERNS:
            if pattern.search(body):
                findings.append(dict(object=oid, path=name, rule=rule))
        if b'/Users/' in body:
            paths.append(dict(object=oid, path=name, rule='local-absolute-path'))
        try:
            body.decode('utf-8')
        except UnicodeDecodeError:
            media.append(dict(object=oid, path=name, bytes=len(body)))
        if name.startswith(('data/', '.venv/')) or (Path(name).name.startswith('.env') and name != '.env.example'):
            findings.append(dict(object=oid, path=name, rule='private-runtime-path'))
    return dict(commits=int(git('rev-list', '--all', '--count')), blobs_scanned=scanned,
                findings=findings, local_path_references=paths, binary_review_required=media,
                limitations='模式扫描不能排除任意格式密钥、个人文本或图片隐私；二进制需人工复核。不修改Git历史。')


if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('--output', type=Path, required=True); a = p.parse_args()
    result = audit()
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(result, ensure_ascii=False, indent=2)); a.output.chmod(0o600)
    print(json.dumps({k: len(v) if isinstance(v, list) else v for k, v in result.items()}, ensure_ascii=False))
    raise SystemExit(bool(result['findings']))
