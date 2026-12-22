#!/bin/zsh
# Keep existing Finder aliases and bookmarks working after moving the project.
cd "${0:A:h:h}" || exit 1
if [[ ! -x .venv/bin/python ]]; then
  print '尚未安装当前项目的 Python 环境。请按 README 的「快速启动」完成安装。'
  print -r -- "项目位置  $PWD"
  [[ -t 0 ]] && read '?按回车退出'
  exit 1
fi
exec .venv/bin/python server.py --open-browser "$@"
