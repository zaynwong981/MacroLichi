# MacroLichi 项目结构

[使用指南](docs/使用指南.md) · [版本记录](CHANGELOG.md) · [贡献](CONTRIBUTING.md)

项目聚焦个人投资研究。用户从关注清单出发，核对一条消息或一段时期里的变化，保存自己的判断，之后再补证据。界面优先适配桌面浏览器。

## 从哪里读代码

| 问题 | 起点 |
| --- | --- |
| 本机服务如何启动、限制请求和区分演示库 | [server.py](server.py) · [demo.py](macro/demo.py) |
| 事件版本、源本和报告如何保存 | [store.py](macro/store.py) · [governance.py](macro/governance.py) · [service.py](macro/service.py) |
| 怎样选择来源、加载美国官方数据和联播整理稿 | [channels.py](macro/channels.py) · [official.py](macro/official.py) · [broadcast.py](macro/broadcast.py) · [来源说明](docs/数据来源与AKShare评估.md) |
| 数据何时更新，哪些资料可进入工作台 | [refresh.py](macro/refresh.py) · [corpus.py](macro/corpus.py) · [reading.py](macro/reading.py) |
| 相关资讯如何打分和去重 | [算法与例题](docs/资讯推荐算法.md) · [signals.py](macro/signals.py) · [feed.py](macro/feed.py) · [release_facts.py](macro/release_facts.py) |
| 日、月、年如何取样与计算行情 | [briefing.py](macro/briefing.py) · [briefing.js](web/briefing.js) |
| 证券、市场与投资人方法如何匹配 | [portfolio.py](macro/portfolio.py) · [investor_selection.py](macro/investor_selection.py) · [研究方法](resources/investor_skills.json) |
| 怎样限制模型输入、检查证据和保存复盘 | [investment.py](macro/investment.py) · [investment_evidence.py](macro/investment_evidence.py) · [investment_model.py](macro/investment_model.py) |
| 表格与住宅统计如何呈现 | [article_layout.py](macro/article_layout.py) · [article.js](web/article.js) · [housing.py](macro/housing.py) |
| 主页交互与独立指南 | [index.html](web/index.html) · [app.js](web/app.js) · [操作指南](web/guide.html) |

## 数据流

```text
官方资料 / 授权接口 / 人工导入
           ↓
本机源本、取得时间与版本索引 ──→ 数据启动台
           ↓
可用材料 + 当前关注清单
           ├──→ 相关资讯排序与事件日历 ──→ 单条研究
           └──→ 时段抽样与可比行情 ─────→ 市场或组合研究
                                              ↓
                         核对证据 → 选择方法 → 记录判断 → 追加复盘
```

推荐流与周期研究分开选材。日度市场不代入个人组合。月度和年度以现在的清单回看，同一时期若资料只集中在一段会限制生成。新闻联播原始响应独立归档。工作台按播出日查整理稿，正文从已核验的源页按需重建。无法可靠分条的快讯合辑只供查阅。

界面使用原生 HTML、CSS 和 JavaScript。日常启动不需要前端构建、Node、云数据库或托管账号。Python 服务与浏览器通过本机回环地址通信。模型请求只从服务端发出。

## 发布边界

| 可随源码分发 | 由使用者自行保管 |
| --- | --- |
| 代码、静态指南、方法图标、荔观矢量标识、上游许可 | 私有肖像及参考照片、访谈记录、个人截图 |
| 合成演示生成器、测试夹具、公开来源链接与导入格式 | 数据库、订阅语料、源页、缓存、行情、授权材料 |
| 空变量模板、配置工具、测试脚本 | 密钥、环境文件、实际组合、住宅档案、导出和复盘 |

MIT 许可和数据权限分别适用，详见[第三方说明](THIRD_PARTY_NOTICES.md)。使用正式数据时请独立评估授权和可用性。

## 后续改进方向

优先验证三件事。用户能否分辨直接证据与宏观关联，能否找到改变判断的反例，以及能否在下一次数据发布时读懂此前保留的条件。欢迎用虚构案例提交可复现的问题。
