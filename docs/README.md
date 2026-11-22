# 文档导航

| 要找什么 | 当前入口 |
| --- | --- |
| 产品范围与历次批准 | [PRD](../PRD.md)、[版本记录](../CHANGELOG.md) |
| 启动与使用、来源边界 | [使用指南](使用指南.md)、[模型配置](LLM配置指南.md)、[Tushare 配置](Tushare配置指南.md) |
| 本轮改动与验证 | [DeepSeek 单一模型服务](releases/2026-11-21DeepSeek单一模型服务.md)；[2026-11-21视觉精修](releases/2026-11-21视觉精修.md)；[v0.6.2执行与验收](releases/v0.6.2执行与验收.md)；[v0.6.0 房产模块合同与验收](releases/v0.6.0房产模块合同与验收.md)；[v0.5.0](releases/v0.5.0计划与验收.md) |
| 用户反馈及旧验收 | [反馈表](verification_demand/产品优化反馈模板.md)、`verification_demand/` |
| 建库、准入、去重及覆盖 | [数据字典](data/数据字典与治理规范.md)、`data/` |
| 迭代方法与开源准备 | [一周排期](product/项目进度与一周迭代排期-2026-10-28.md)、[体验数据与免费部署](product/体验数据边界与免费部署方案.md)、[持续改进](product/持续改进流程.md)、[公开发布准备](product/公开发布准备.md) |
| 参考项目与采样研究 | `research/`；采样结果不是来源持续可用承诺 |
| 跨平台恢复 | `background/` 原迁移包，配合 [v0.5.0](background/07-v0.5.0增量说明.md) 与 [v0.6.0增量](background/08-v0.6.0增量说明.md) |

`background/source_docs/` 是 v0.3.1 时点的不可变迁移快照，保留作历史证据；不要把其中旧 PRD／README 当当前运行说明。最新代码在仓库根目录，最新验收在 releases 与 verification_demand。旧文档中的双模型或方舟默认策略已于 2026-11-21 停用；当前仅保留 DeepSeek，配置以本目录的《LLM配置指南》为准。

本地运行空间：`data/macro.sqlite3` 主库、`data/backups/` 恢复备份、`data/releases/` 私有验收材料、`data/governance/` 治理审计、`data/archive/` 旧测试库／日志／临时文件、`data/acceptance-v050/` 本輪隔离测试。均不提交 Git。本轮整理只移动旧验收副本、日志和临时文件，没有删除主库或备份，亦未重写历史报告。
