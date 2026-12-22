#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
.venv/bin/python -m unittest discover -s tests -v
node --test tests/*.cjs
for script in web/*.js; do node --check "$script"; done
.venv/bin/python scripts/check_repository.py
git diff --check HEAD
