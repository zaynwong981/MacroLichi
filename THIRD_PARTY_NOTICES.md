# 第三方材料与数据

## 研究方法

[Investor Skills](https://github.com/questflowai/investorskills/tree/2844d7809a73c01e769c8c1c7ae8189788db4d9e) 采用 MIT 许可，版权属于 Bob Xu。项目参考其中的投资研究方法，整理为 [十二组方法配置](resources/investor_skills.json)，用于选取关注重点、表达方式和验证条件。保留[上游完整许可](docs/research/investorskills-LICENSE.txt)。

所列人物、机构与职衔用来识别研究方法和背景。模拟文字由应用生成，不能作为本人发言或机构观点。公开版使用方法图标，无需人物肖像。

## 数据与模型

[国家统计局](https://www.stats.gov.cn/)、[中国人民银行](https://www.pbc.gov.cn/)、[美联储](https://www.federalreserve.gov/) 等发布机构的链接用于原文核对。[BLS 公共 API](https://www.bls.gov/developers/) 提供统计序列，[SEC EDGAR](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) 提供公司申报索引。自动访问须遵守各机构的使用规则和频率限制。[AKShare](https://github.com/akfamily/akshare) 仅用于可选探测，不随源码分发。上游网站与接口库的许可分别适用。

[住宅公报索引](resources/housing_sources.json) 提供定位信息。历史示例含公开日程和短摘，日期与来源可查。

没有随仓库提供 Tushare 订阅、付费新闻库、行情库、个人房产或账户资料。合成演示里的数字和事件仅供体验，证券标识、城市名称和投资人名称用于说明功能。各数据提供方对访问、存储、模型处理与再分发可能另有要求。

Tushare、OpenAI、DeepSeek 以及其他在线服务分别受提供方的服务条件和计费规则约束。项目自身的 [MIT 许可](LICENSE) 不授予第三方数据、商标、肖像或外部服务的使用权。

## 运行依赖

[requirements.txt](requirements.txt) 固定 Python 依赖版本。Beautiful Soup、Soup Sieve、typing_extensions 和 tzdata 通过依赖安装获取，各自的许可随对应发行包提供。Node.js 与 Playwright 仅用于可选开发测试。
