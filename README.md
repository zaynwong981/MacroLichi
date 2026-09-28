# 荔观 MacroLichi

宏观事件日历与资产研究工作台 · Demo v0.3.2

本地个人研究 Demo：围绕 A 股、港股和中概股关注列表，查看宏观事件日历、过去一周政策与资产条件传导路径。当前支持 **DeepSeek** 与 **火山引擎方舟 Agent Plan** 双模型服务，可在系统设置切换。

## 启动

要求 Python 3.9+。在项目目录运行：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
python3 scripts/configure_tushare.py
python3 scripts/configure_llm.py --provider deepseek
python3 scripts/configure_llm.py --provider ark
.venv/bin/python server.py
```

已配置过密钥时跳过两个 configure 步骤。打开 http://127.0.0.1:8765 。Mac 也可双击 `scripts/start.command`（需先安装依赖）。端口被占用时用 `--port 8766`。

1. 在「事件日历」切换日／周／月，点击日期查看当日事件，再展开来源与条件解读。可跳转日期或切换月份。
2. 在「关注资产」编辑最多 10 个证券的代码、名称、市场、行业与可选权重。系统自动保留已知证券关联，新增证券按市场给出初始研究假设；不代表已核实的业务暴露。已识别的同公司 A/H/ADR 保持合并；尚未识别的公司可能重复计入。
3. 「更新本期周报」采集资料并调用 DeepSeek，保存不可覆盖的报告快照。日历浏览本身不联网、不调用模型；它读取截至该报告时刻已保存的官方日程、政策与本期精选资讯，不局限于精选的 7 条，也不代表完整市场日历。
4. 「系统设置」保存默认日历视图和术语解释开关。时间统一为北京时间 (GMT+8)，精确时间格式为 YYYY/MM/DD-HH:mm；仅日期的海外日程保留来源当地日期，明确标注时刻未确认。
5. 「历史与复盘」打开原报告或按过去截止时刻回放；「数据启动台」（菜单第 4 位）浏览本地库存并支持人工导入带来源的事件与行情；支持导出 Markdown。
6. CPI / PPI 等虚线词条支持悬停、键盘聚焦和点击释义。右上角使用说明手册先保留入口，正式内容按用户要求暂不撰写。

本次移除了「观察任务」页面及添加入口，已有观察记录仍保存在数据库及原报告中。底层兼容接口保留。页面不再展示 Token / 费用运行文本；后端账单核验记录继续保留。完整语料清洗与自动日更留待后续。

## 接入与边界

- 官方日历：Fed FOMC、国家统计局、BEA；BLS 当前返回 403，报告明确标缺口。
- 中国央行：已回补 2020 年至今的公开市场公告。操作数量不等于利率变化；没有到期量不算净投放。MLF/SLF、LPR 详细结构化公布值未全面自动接入，可带来源导入。
- Tushare：已回补 `npr`、财联社 `news`、新浪财经 `major_news` 的批准范围；原始响应私有保存，关键词筛选进入标准层，不能保证完整召回。财联社实际有效历史从 2025/02/20 左右开始；`cctv_news` 数据已从活动库、报告、备份和旧导出清除，后续直接拒绝入库。无原文 URL 时提供接口说明和本地摘录，不冒充可跳转的原始新闻。
- 行情：A 股 Tushare 日线与复权因子；港股 Tushare 原始日线限频时使用 Yahoo 复权日线；中概股用 Yahoo 公开补充。港股原始价不计算事件收益，避免除权误判。
- 汇率：Fed H.10 USD/CNY，标出观测日期和 5/20 个观测间隔变化；不是 CNH 或人民币中间价。
- DeepSeek：请求 `deepseek-v4-flash`，供应商目前映射为 `deepseek-flash`（V4.1 Flash）；记录实际返回名。费用按 2026-09-11 公开高峰价、输入全部缓存未命中估算上限，美元计价；以账单为准。模型输出校验失败时显示规则观察框架。
- 火山引擎方舟 Agent Plan：仅使用订阅端点 `https://ark.cn-beijing.volces.com/api/plan/v3/chat/completions`（标准按量计费端点 `/api/v3` 会产生额外费用，代码中禁止配置），默认请求 `ark-code-latest`，实际模型由订阅工作台切换；订阅额度内调用，无按 token 费用估算。
- 没有一致预期快照时不计算预期差。事件后实际值、前值修订和冲突支持导入与版本对照，不代表所有官方指标已经自动结构化。

## 数据与密钥

`.env.local` 只在后端读取；也支持进程环境变量 `TUSHARE_TOKEN`、`DEEPSEEK_API_KEY`、`ARK_API_KEY`。不会发给浏览器或写入 Git。远程模型收到证券名称、代码、宏观标签和事件摘要；不发送持仓权重或金额。

运行数据位于忽略提交的 `data/macro.sqlite3`：资产、事件、行情、报告、观察和反馈。`data/llm-batch-*.json` 仅用于本地最近一次模型输出排查。数据目录仅当前用户可访问。请自行备份 `data/` 与凭证；删除该目录会丢失个人记录。

JSON/CSV 导入示例见 `examples/`（**合成字段演示，不是行情或发布事实**）。事件必须有 ID、来源、时间、引用与统计口径；同一 ID 的更新保留旧版本。历史材料的资料可得时间由导入者负责核验。导入后生成当前时间的回放查看，或下一次联网生成时一并使用。

## 验证与项目记录

```sh
.venv/bin/python -m unittest discover -s tests -v
node --test tests/test_display.cjs
```

- [v0.2 修改对照与验收](docs/verification_demand/v0.2修改对照与验收.md)：资源安排、实现范围及本次检查。
- [PRD](PRD.md)：2026-09-10 已批准。
- [评审与验收清单](docs/评审与验收清单.md)：20 个冻结案例和四周价值验证。
- [Demo 验收记录](docs/Demo验收记录.md)：实测结果、覆盖边界与未完成的长期验证。
- [模型配置](docs/LLM配置指南.md) · [数据源探索](docs/数据源探索与接入建议.md)。

本项目是研究工具，不预测个股涨跌幅、不执行交易。CiteCheck 保持归档。当前未部署云服务、未创建日更任务。

## v0.3 数据资产与治理

- [建库与云端备份方案](docs/data/v0.3数据建库方案.md)
- [数据字典与治理规范](docs/data/数据字典与治理规范.md)
- [当前数据库结构分区展示](docs/data/当前数据库结构分区展示.md)
- [真实采集与质量核验](docs/data/v0.3真实采集与质量核验.md)
- [第一阶段全量回补验收](docs/data/第一阶段全量回补验收.md)
- [数据边界清理验收](docs/data/数据边界清理验收.md)
- [版本修改与验收](docs/verification_demand/v0.3修改对照与验收.md)

在项目根目录执行 `.venv/bin/python scripts/ingest_data.py --collect --export`，先备份，再采集／治理与导出；不调用模型。仅导出可去掉 `--collect`。数据库、原始语料、备份和导出保留在本机 `data/`，不会提交 Git；导出默认包含个人配置，应按私有备份管理。

已批准历史范围使用 `.venv/bin/python scripts/backfill_data.py --run` 断点续跑；只读验收使用 `.venv/bin/python scripts/audit_backfill.py`。两者均不调用模型。

边界清理使用 `.venv/bin/python scripts/cleanup_data_boundaries.py --include-backups --vacuum --remove-sidecars`。该命令会修改活动数据库和本地备份，仅在边界规则明确时执行。


### v0.3.1 数据启动台

启动服务后打开 http://127.0.0.1:8765/#catalog ，或点击侧栏「数据启动台」，浏览本地已入库资料。当前基线不自动更新；统计去重规则见 [口径说明](docs/data/v0.3.1数据启动台口径.md)。

### v0.3.2 更名与体验反馈

项目已由 MacroEventAgent 更名为 MacroLichi。v0.3.1 反馈的 6 项修改（关注组合、启动台整合、菜单过渡、火山引擎接入、设置空行、品牌字）实现与验收见 [v0.3.2修改对照与验收](docs/verification_demand/v0.3.2修改对照与验收.md)。首次应用 10 只关注组合需在本机运行：`.venv/bin/python scripts/apply_profile_v032.py`。
