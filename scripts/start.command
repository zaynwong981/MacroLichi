#!/bin/zsh
cd "$(dirname "$0")/.." || exit 1
if [[ ! -x .venv/bin/python ]]; then
  print '请先按 README 安装 Python 虚拟环境和依赖。'
  read '?按回车退出'
  exit 1
fi
.venv/bin/python server.py
