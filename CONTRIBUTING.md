# 参与荔观

先用[离线演示](README.md#快速启动)复现。反馈时说明版本、浏览器、研究对象、日期、操作和期望结果。请使用合成数据，避免上传真实证券清单、房贷、文章正文、接口响应、模型原始文本或日志。安全问题见 [SECURITY.md](SECURITY.md)。

## 本机回归

安装项目依赖后，用 Node.js 22 或更高版本运行前端测试。macOS / Linux 在 Git 工作区根目录执行 `scripts/check.sh`。其他环境可分别运行以下命令，确保 `python` 指向已安装依赖的解释器。

```sh
python -m unittest discover -s tests -v
node --test tests/*.cjs
python scripts/check_repository.py
git diff --check HEAD
```

排序规则改动时运行 `python scripts/ranking_examples.py --write`，同时检查 [算法文档](docs/资讯推荐算法.md) 与指南中的例题。数据库变更应保留旧快照和当时的证据，新增测试覆盖缺字段、延迟到达、重复记录与失败分支。

## 浏览器验证

可选测试需要 Node 版 Playwright 及 Chromium。下面的安装会下载开发依赖和浏览器。测试使用临时 SQLite 库、本机端口和模拟接口，无需付费服务。

```sh
npm install --no-save --package-lock=false playwright
npx playwright install chromium
python tests/browser/run_demo.py
python tests/browser/run_reader.py
python tests/browser/run_sources.py
```

测试覆盖三种桌面宽度、资产选择、住宅图表、双标签页更新、来源逐项开关与保存、全关后本机查阅、联播整理稿、旧报告阅读、周期研究、复盘、离线操作指南和排序算例。若已配置 Chromium，可用 `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` 指向本机可执行文件。页面改动还需手动检查桌面排版、键盘操作、空状态和中文长标题。

## 首页演示

首页动图和完整视频仅使用离线合成资料。v0.10.1 首次补录 v0.10.0 演示，此后只在次版本或大版本发布时更新，例如 v0.11.0、v1.0.0。补丁版沿用当前素材。录制前隐藏本机地址、账号、个人清单及浏览器通知，发布前逐段检查画面与元数据。

## 提交前

- 只暂存本次修改并查看 `git diff --cached`。仓库检查脚本仅做基础扫描，需人工复核截图、二进制和资料授权。
- 将新增依赖和第三方材料的来源、许可与用途写入[第三方说明](THIRD_PARTY_NOTICES.md)。
- 在 PR 说明受影响的页面、测试结果、行为变化和已知限制。贡献代码按仓库的 [MIT 许可](LICENSE) 提交。
