#!/bin/zsh
# ============================================================
# MacroEventAgent → MacroLichi 更名与同步脚本
# 生成日期：2026-09-24
#
# 作用：
#   1. 跑回归测试（可选但建议）
#   2. 提交所有未保存内容（交接包 docs/background、未跟踪文档、本次更名改动）
#   3. 推送到 GitHub
#   4. 更新本地 remote URL 到新仓库地址
#   5. 重命名 GitHub 远端仓库（需 gh CLI；没有则按脚本末尾的网页步骤手动做）
#   6. 重命名本地文件夹
#
# 运行前提：
#   - 本地服务已停止（原终端按 Control+C）
#   - 在 Terminal 中执行:  zsh scripts/rename_to_macrolichi.sh
#   - GitHub 推送需要本机已有凭证（Keychain / GitHub Desktop 登录态）
# ============================================================

set -e

OLD_DIR="/Users/zaynwong/Code/MacroEventAgent"
NEW_DIR="/Users/zaynwong/Code/MacroLichi"
OLD_REMOTE="https://github.com/zaynwong981/MacroEventAgent.git"
NEW_REMOTE="https://github.com/zaynwong981/MacroLichi.git"

echo "==> [0/6] 前置检查"
[ -d "$OLD_DIR" ] || { echo "未找到 $OLD_DIR，退出"; exit 1; }
[ -d "$NEW_DIR" ] && { echo "目标 $NEW_DIR 已存在，请先处理，退出"; exit 1; }
cd "$OLD_DIR"
git status --short --branch

echo ""
echo "==> [1/6] 运行回归测试（更名只改了字符串，预期全部通过）"
if [ -x ".venv/bin/python" ]; then
  .venv/bin/python -m unittest discover -s tests || echo "!! Python 测试有失败项，请先停下来查看，不要继续提交"
  command -v node >/dev/null && node --test tests/test_display.cjs || echo "!! 未找到 Node，展示层测试未执行（如实记录即可）"
else
  echo "!! 未找到 .venv，跳过测试（如实记录）"
fi

echo ""
echo "==> [2/6] 检查并提交未保存内容"
git add -A
echo "--- 以下为将提交的内容，请人工过目：不应出现 .env*、data/、密钥 ---"
git status --short
read "reply?确认以上清单无误并提交? (y/N) "
[[ "$reply" == "y" ]] || { echo "已取消，退出"; exit 1; }
git commit -m "chore: 更名为 MacroLichi

- 本地目录与 GitHub 仓库由 MacroEventAgent 更名为 MacroLichi
- server.py 启动横幅、macro/sources.py User-Agent 同步更名
- docs 下活文档中的绝对路径与仓库地址同步更新
- 保存 2026-09-24 交接包 docs/background 与未跟踪文档
- manifest.json 增加更名修订说明（原 sha256 对应更名前快照）"

echo ""
echo "==> [3/6] 推送到 GitHub（此时仍是旧地址；GitHub 改名后会自动重定向，先后顺序均可）"
git push origin main
git push origin main --tags || echo "!! 标签推送失败（v0.3.1 可能已在远端），不影响主线"

echo ""
echo "==> [4/6] 更新本地 remote URL"
git remote set-url origin "$NEW_REMOTE"
git remote -v

echo ""
echo "==> [5/6] 重命名 GitHub 远端仓库"
if command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then
  gh repo rename MacroLichi --repo zaynwong981/MacroEventAgent --yes
else
  echo "!! 未安装 gh CLI 或未登录，请手动在网页完成（1 分钟）："
  echo "   1. 打开 https://github.com/zaynwong981/MacroEventAgent/settings"
  echo "   2. General → Repository name → 改为 MacroLichi → 点 Rename"
  echo "   3. 完成后回到终端按回车继续"
  read "?GitHub 网页改名完成后按回车继续..."
fi

echo ""
echo "==> [6/6] 重命名本地文件夹"
cd /Users/zaynwong/Code
mv "$OLD_DIR" "$NEW_DIR"
echo "完成。本地与 GitHub 均已更名为 MacroLichi。"

cat <<'NOTE'

⚠️ 改名后注意：
1. .venv 内 pip 等脚本的绝对路径已失效（指向旧文件夹）。
   python 本身仍可用；如需 pip/依赖操作，请重建虚拟环境：
     cd /Users/zaynwong/Code/MacroLichi
     rm -rf .venv && python3 -m venv .venv
     .venv/bin/python -m pip install -r requirements.txt
   （数据库 data/macro.sqlite3 不受改名影响）
2. 数据库与密钥无需任何改动。
3. 正在使用的 GitHub Desktop / IDE 需重新打开新路径。
4. 用新地址验证: git ls-remote origin && 打开 https://github.com/zaynwong981/MacroLichi
5. 本脚本为一次性迁移脚本，用完可删除：rm scripts/rename_to_macrolichi.sh
NOTE
