#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
.venv/bin/python -m unittest discover -s tests -v
node --test tests/*.cjs
node --check web/app.js
node --check web/catalog.js
.venv/bin/python scripts/check_repository.py
git diff --check HEAD
