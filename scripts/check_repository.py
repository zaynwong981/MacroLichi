"""Small tracked-file guard. Reports paths/rules only, never sensitive values."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
files = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\0')
patterns = [
    ('credential-shaped-value', re.compile(r'\b(?:sk-[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9_]{30,}|github_pat_[A-Za-z0-9_]{30,})\b')),
    ('private-key', re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----')),
    ('configured-secret', re.compile(r'^\s*(?:TUSHARE_TOKEN|DEEPSEEK_API_KEY|ARK_API_KEY)\s*=\s*[\x22\x27]?[A-Za-z0-9_-]{20,}', re.M)),
]
issues = []
for name in filter(None, files):
    if name.startswith(('data/', '.venv/')) or (Path(name).name.startswith('.env') and name != '.env.example'):
        issues.append((name, 'private-runtime-path'))
    path = ROOT / name
    if not path.is_file():
        continue
    try:
        text = path.read_text(encoding='utf-8')
    except UnicodeDecodeError:
        continue
    for rule, pattern in patterns:
        if pattern.search(text):
            issues.append((name, rule))
for name, rule in issues:
    print(f'{rule}: {name}')
if issues:
    raise SystemExit(1)
print(f'Tracked-file guard passed ({len(list(filter(None, files)))} paths). Review images and data licensing separately before publication.')
