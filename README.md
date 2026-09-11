# 宏观事件周报 Agent

本地个人研究 Demo：围绕 A 股、港股和中概股关注列表，整理未来 7 天日历、过去一周政策、条件传导路径及跨周观察任务。当前仅使用 **DeepSeek**。

## 启动

要求 Python 3.9+。在项目目录运行：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
python3 scripts/configure_tushare.py
python3 scripts/configure_llm.py --provider deepseek
.venv/bin/python server.py
```

已配置过密钥时跳过两个 configure 步骤。打开 http://127.0.0.1:8765 。Mac 也可双击 `scripts/start.command`（需先安装依赖）。端口被占用时用 `--port 8766`。

1. 在「关注资产」编辑最多 10 个证券、发行人和宏观暴露；默认六只证券为示例，非真实持仓。相同发行人的 A/H/ADR 使用同一发行人标识。
2. 「更新本期周报」会采集资料并调用 DeepSeek；报告保存为不可覆盖的快照。网页显示当前缺口、模型、耗时、Token 和费用估算。
3. 展开事件，核对事实来源与条件路径，加入观察；任务跨周保留，可完成、暂停或恢复。
4. 「历史与复盘」打开原报告；按过去截止时刻回放时，只读取当时已保存的资料。
5. 导出 Markdown，在 Obsidian 打开或放入自己的 Vault。数据缺口、来源、口径与版本一起保存。

## 接入与边界

- 官方日历：Fed FOMC、国家统计局、BEA；BLS 当前返回 403，报告明确标缺口。
- 中国央行：最近公开市场公告。操作数量不等于利率变化；没有到期量不算净投放。MLF/SLF、LPR 详细结构化公布值未全面自动接入，可带来源导入。
- Tushare：`npr`、`news`、`major_news`、`cctv_news` 付费语料。当前采用有限时间窗口与关键词筛选，不能保证完整召回。无原文 URL 时提供接口说明和本地摘录，不冒充可跳转的原始新闻。
- 行情：A 股 Tushare 日线与复权因子；港股 Tushare 原始日线限频时使用 Yahoo 复权日线；中概股用 Yahoo 公开补充。港股原始价不计算事件收益，避免除权误判。
- 汇率：Fed H.10 USD/CNY，标出观测日期和 5/20 个观测间隔变化；不是 CNH 或人民币中间价。
- DeepSeek：请求 `deepseek-v4-flash`，供应商目前映射为 `deepseek-flash`（V4.1 Flash）；记录实际返回名。费用按 2026-09-11 公开高峰价、输入全部缓存未命中估算上限，美元计价；以账单为准。模型输出校验失败时显示规则观察框架。
- 没有一致预期快照时不计算预期差。事件后实际值、前值修订和冲突支持导入与版本对照，不代表所有官方指标已经自动结构化。

## 数据与密钥

`.env.local` 只在后端读取；也支持进程环境变量 `TUSHARE_TOKEN`、`DEEPSEEK_API_KEY`。不会发给浏览器或写入 Git。远程模型收到证券名称、代码、宏观标签和事件摘要；不发送持仓权重或金额。

运行数据位于忽略提交的 `data/macro.sqlite3`：资产、事件、行情、报告、观察和反馈。`data/llm-batch-*.json` 仅用于本地最近一次模型输出排查。数据目录仅当前用户可访问。请自行备份 `data/` 与凭证；删除该目录会丢失个人记录。

JSON/CSV 导入示例见 `examples/`（**合成字段演示，不是行情或发布事实**）。事件必须有 ID、来源、时间、引用与统计口径；同一 ID 的更新保留旧版本。历史材料的资料可得时间由导入者负责核验。导入后生成当前时间的回放查看，或下一次联网生成时一并使用。

## 验证与项目记录

```sh
.venv/bin/python -m unittest discover -s tests -v
```

- [PRD](PRD.md)：2026-09-10 已批准。
- [评审与验收清单](docs/评审与验收清单.md)：20 个冻结案例和四周价值验证。
- [Demo 验收记录](docs/Demo验收记录.md)：实测结果、覆盖边界与未完成的长期验证。
- [模型配置](docs/LLM配置指南.md) · [数据源探索](docs/数据源探索与接入建议.md)。

本项目是研究工具，不预测个股涨跌幅、不执行交易。CiteCheck 保持归档。当前未部署云服务、未创建日更任务。
