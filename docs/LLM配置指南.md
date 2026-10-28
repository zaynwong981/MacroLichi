# 模型服务配置

2026-10-28按用户要求改为 **火山方舟 Agent Plan 默认**，优先使用现有订阅额度；DeepSeek仍可手动切换。此前2026-10-19的DeepSeek默认策略已被替代。订阅到期后计划取消并切换为唯一DS底层，具体到期日与执行时点待维护者确认，本轮未操作外部订阅。

## 配置或更换密钥

在终端执行，按隐藏输入提示操作，不要把密钥发到聊天或放进截图：

```sh
.venv/bin/python scripts/configure_llm.py --provider deepseek
# 可选：火山方舟订阅服务
.venv/bin/python scripts/configure_llm.py --provider ark
```

脚本将密钥保存在 Git 忽略的 `.env.local`，权限仅当前用户可读写。也可使用 `DEEPSEEK_API_KEY` 或 `ARK_API_KEY` 进程环境变量，环境变量优先；不展示或提交真实密钥。

```sh
.venv/bin/python scripts/configure_llm.py --check
```

上述命令只检查配置是否存在，不代表余额、网络或接口可用。选择哪个服务由「系统设置 → 解读模型服务」保存；改动在下次生成时生效，不重写旧报告。

## 当前 DeepSeek 调用配置

- 地址：`https://api.deepseek.com/chat/completions`。
- 模型：官方推荐名称 `deepseek-flash`。按 [官方模型表](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)，截至 2026-10-19 对应 DeepSeek-V4.1-Flash-1017。这是滚动别名，不是锁定日期的快照 ID；响应若只返回别名，不能独立据此认定具体修订版本。
- 工作台继续显式禁用思考模式，配合 JSON 输出、原有字段与条件解读校验，适合简短卡片；复杂研究是否开启思考需另做任务评测。
- 旧 `deepseek-v4-flash` 是兼容路由，本轮切换为推荐名称。请求名和供应商实际返回名均记录；校验失败时使用规则观察框架。
- 费用继续保守按官方英文页的美元高峰价且所有输入缓存未命中估算：百万输入 $0.30，百万输出 $1.20，核验日期 2026-10-19。不是人民币报价的汇率换算，也不是实际账单。中文人民币价格见官方原表。

火山方舟只允许 `https://ark.cn-beijing.volces.com/api/plan/v3/chat/completions` 订阅端点，请求 `ark-code-latest`，实际模型由订阅工作台选择；不改为标准按量计费端点。

2026-10-28一次真实最小调用通过结构及内容校验，实际返回`deepseek-v4-flash-ga-260731`，共1,483 tokens。这是该次方舟路由返回值，不能据此称为DS-V4.1；切换DS直连时仍使用其已配置的`deepseek-flash`别名，并记录实际响应名。缺Key或模型失败会提示并使用规则框架，不静默调用另一个收费服务。

`--workspace`只隔离数据库；彻底隔离密钥和联网请使用`server.py --demo --workspace <全新目录>`。离线模式不会读取`.env.local`或使用进程中的真实Key。

模型只接收白名单证券资料和事件摘要，不发送金额与权重。研究和本轮验证详见 [1017 更新与接入](research/DeepSeek-V4.1-Flash-1017更新与接入.md)。
