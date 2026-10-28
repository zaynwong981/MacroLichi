<div align="center">
  <img src="web/logo.png" width="72" alt="荔观 Logo" />
  <h1>荔观 · MacroLichi</h1>
  <p>把宏观事件与关注资产连接起来的个人研究工作台</p>
  <p>Demo v0.6.2 · 本地优先 · 证券与房产观察 · 来源可追溯</p>
</div>

面对分散的经济日历、政策公告和财经资讯，MacroLichi 从关注组合出发，整理事件、条件传导路径和后续观察点，并保存当时的依据。它帮助组织研究，不承诺预测股价或涨跌幅。

![v0.5.0 工作台：历史与合成演示数据，非当前市场事实](docs/screenshots/v0.5.0-overview.png)

*截图使用独立示例库，包含明确标注的历史／合成资料；不展示真实持仓或付费语料。*

[快速启动](#快速启动) · [能力与边界](#能力与边界) · [文档](docs/README.md) · [版本记录](CHANGELOG.md) · [贡献](CONTRIBUTING.md)

## 一次研究怎么进行

**选择关注组合 → 查看事件日历 → 核对来源与关联主题 → 阅读条件及相反条件 → 保存快照并回看。**

- **事件日历：** 日／周／月切换、日期定位、前三项重点与展开全部、来源详情、术语解释和 Markdown 导出。
- **关注资产：** 市场／自定义选择、代码／名称／行业搜索、仅看已选；最多 50 个证券，未选标的保留在关注池。
- **房产观察：** 国家统计局70城新房／二手房与面积档趋势、1–5个关注城市、个人房产档案、商业房贷静态情景、全国与深圳官方政策样本。房产金额与贷款不进入模型。
- **历史与复盘：** 组合与事件快照、短编号、历史回放；原报告不随新报告覆盖。
- **数据启动台：** 查看本地库存、来源覆盖、质量提示，浏览／搜索记录，导入带来源和时间的 JSON／CSV。
- **模型解读：** DeepSeek 与火山方舟 Agent Plan 可切换，结构化输出验证失败时保留规则观察框架。

保存组合按已有资料重算，不调用模型；「更新本期周报」才联网采集并调用所选模型。暂无自动日更。

房产模块使用独立的「检查官方来源」入口，不调用模型。新安装可执行 `.venv/bin/python scripts/ingest_housing.py` 建立官方本地基线，`--discover-archive` 可重新检索历史链接。2026-10-28验收覆盖2011-01至2026-09共189个月、105,840条记录，169个官方原始缺值保留为空。2006–2010年另存为待官方逐项核验的社区历史档案，仅含总体环比／同比，不混入官方主表。中国货币网公开端点仅提供近一年历史报价。仓库只包含来源链接清单，不附数据库、社区CSV或个人档案。

![v0.6.0 房产观察：官方城市统计，未录入个人金额](docs/screenshots/v0.6.0-housing.png)

## 快速启动

需要 **Python 3.9+**；Node.js 22 用于前端测试，应用本身不需要 Node 或前端构建。

```sh
git clone https://github.com/zaynwong981/MacroLichi.git
cd MacroLichi
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python server.py
```

浏览器打开 [http://127.0.0.1:8765](http://127.0.0.1:8765)。未配置密钥也可体验标明日期的历史样例。仓库当前访问权限由维护者控制；无访问权时使用获得的项目副本。

**完全离线的合成体验**（不读取任何API Key，也不发起外部请求）：安装依赖后执行以下命令，使用全新工作区。内置事件、70城三个月指数均为合成值，可体验阅读、选资产、房产和保存；不是当前研究资料。

```sh
.venv/bin/python server.py --demo --workspace ./data/offline-demo --port 8766
```

Windows可使用 `py -3 -m venv .venv`，其后将命令中的 `.venv/bin/python` 换为 `.venv\Scripts\python.exe`。已补充`tzdata`依赖；本轮验证了Mac全新环境及无系统时区库场景，Windows／Linux以远端CI实际结果为准。`--demo`拒绝复用个人主库和未标记的已有数据库，重启不会重置体验者已保存的输入。

需要真实采集或模型解读时，在本机隐藏输入密钥（不用发到聊天或 Issue）：

```sh
.venv/bin/python scripts/configure_tushare.py
.venv/bin/python scripts/configure_llm.py --provider deepseek
# 也可选择火山方舟；不要求同时配置两个模型
.venv/bin/python scripts/configure_llm.py --provider ark
```

在「系统设置」选择已配置的模型服务，默认火山方舟 Agent Plan，优先使用订阅额度；DeepSeek可手动切换。也支持 `TUSHARE_TOKEN`、`DEEPSEEK_API_KEY`、`ARK_API_KEY` 环境变量。订阅到期后再由维护者确认取消和切换DS，不自动变更外部订阅。API访问权和模型费用由使用者管理，见 [配置指南](docs/LLM配置指南.md)。

Mac 可双击 `scripts/start.command`；端口被占用时用 `--port 8766`。数据写入项目 `data/`。测试可用 `--workspace /tmp/macrolichi-test --port 8766` 隔离数据，模型凭证仍可能来自当前环境，不构成联网沙箱。

若Python连接超时且系统代理已停用，可显式设置`MACROLICHI_NO_SYSTEM_PROXY=1`再启动或采集（Mac/Linux例如`MACROLICHI_NO_SYSTEM_PROXY=1 .venv/bin/python server.py`）；这只让本进程直连，不修改系统代理、不关闭HTTPS证书校验。

## 能力与边界

| 类型 | 已接入范围 | 边界 |
| --- | --- | --- |
| 官方日历 | Fed FOMC、国家统计局、BEA | 不是完整市场日历；BLS 曾返回 403，当前连接结果以来源状态为准 |
| 中国政策 | 人民银行公开市场公告、已批准 Tushare 政策库 | 操作数量不等于利率变化；MLF／SLF／LPR 实际值未全面结构化 |
| 新闻资讯 | Tushare 财联社短讯、新浪财经长篇资讯 | 关键词筛选可能漏召回；缺原文链接时标明接口说明；CCTV 来源停用 |
| 证券日线 | Tushare A 股、港股；Yahoo 公开补充 | 港股未经复权核验的原价不算事件收益；行情可延迟或受限 |
| 汇率 | Fed H.10 USD/CNY | 显示观测日；不是 CNH、人民币中间价或实时行情 |
| 住宅与房贷 | 国家统计局70城月度指数、中国货币网LPR、全国／深圳政策样本 | 城市指数不是单套估价；不由价格推断成交热度；商业房贷情景不模拟银行重定价前还款，公积金／组合贷暂不支持 |
| 条件分析 | 资产标签匹配、机制、相反条件与观察点 | 标签不是已核验公司业务；市场变化不证明单事件因果，暂无验证胜率 |

报告截止、资料可得时间、采集时间与实际观测日期不同；历史回放只使用截止前已留存的资料。接口成功不等于字段正确或当前覆盖完整。[详细使用与历史边界](docs/使用指南.md) · [数据字典](docs/data/数据字典与治理规范.md)。

## 数据与隐私

关注资产、持仓金额、权重、原始响应和报告在本地 SQLite。金额与权重不进入模型请求；证券名称／代码／主题和事件摘要会发往所选模型服务。项目默认只监听 `127.0.0.1`，适合本机单用户使用。

房产别名、估值与贷款仅保存在本机及本地报告快照，不要求门牌地址；房产模块不发送模型请求。Markdown导出包含城市事实及公开来源，省略个人房产别名、估值和贷款余额。外币与未填写金额不自动折算为家庭净资产。

`.env*`（空值示例除外）、`data/` 和虚拟环境不提交 Git。请自行私有备份；不要把数据库、真实持仓、付费语料或密钥提交到仓库。示例文件为合成字段演示，API 权限不代表数据再分发许可。[安全说明](SECURITY.md)。

## 项目结构

```text
macro/          事件规则、模型与来源适配、SQLite、数据治理
web/            原生 JavaScript 页面与荔枝红界面
server.py       本机 HTTP 服务与请求边界
scripts/        配置、采集、回补、迁移和检查脚本
tests/          时间、隐私、事务、HTTP、规则与显示回归
examples/       合成导入示例
docs/           产品、验收、数据口径、研究与迁移记录
data/           私有运行数据与备份（Git 忽略）
```

技术栈：Python 标准库 HTTP 服务、SQLite、BeautifulSoup、原生 HTML／CSS／JavaScript。无需 Docker、云数据库或前端框架。

## 验证与参与

```sh
# 全部本地自动化检查，需要已安装 Node.js
./scripts/check.sh
```

CI 覆盖 Python 3.9／3.12 和 Node 回归；不携带密钥、不抓取收费数据。UI 改动还需独立库浏览器验收。见 [v0.5.0 验收](docs/releases/v0.5.0计划与验收.md)、[持续改进流程](docs/product/持续改进流程.md)及 [贡献指南](CONTRIBUTING.md)。

公开呈现参考 [MiroFish](https://github.com/666ghj/MiroFish)、[OpenStock](https://github.com/Open-Dev-Society/OpenStock)、[a-stock-data](https://github.com/simonlin1212/a-stock-data) 的 README 组织方式，未复制实现代码。[参考记录](docs/research/v0.5.0公开项目呈现参考.md)。

项目正在为后续公开做准备，**尚未授予开源许可证**；代码、品牌与数据权利需在公开前分别确认。[公开发布准备](docs/product/公开发布准备.md)。
