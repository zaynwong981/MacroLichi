# DeepSeek 本地配置

按 2026-09-11 最新需求，当前 Demo **只使用 DeepSeek**，无需创建 OpenAI Key。

用户已经配置并通过真实请求验证。后续更换密钥时，在 Mac「终端」粘贴这一行并回车：

```sh
python3 /Users/zaynwong/Code/MacroEventAgent/scripts/configure_llm.py --provider deepseek
```

出现输入提示后粘贴 DeepSeek API Key，回车。输入时不显示字符或星号是正常的。直接回车保留原值；不要把密钥发到聊天或放进截图。

脚本保存到项目 `.env.local` 的 `DEEPSEEK_API_KEY`，保留 Tushare 和其他配置，权限为仅当前用户读写。也可以通过系统进程环境变量部署；环境变量优先于文件。

检查是否配置（不显示密钥）：

```sh
python3 /Users/zaynwong/Code/MacroEventAgent/scripts/configure_llm.py --check
```

模型调用地址为 `https://api.deepseek.com/chat/completions`。请求保留 `deepseek-v4-flash`；[官方定价说明](https://api-docs.deepseek.com/quick_start/pricing)和本机实测均确认：当前该旧别名由 V4.1 Flash 承接，返回模型名为 `deepseek-flash`。周报会展示实际返回名，不静默宣称仍运行旧模型。

只检查配置存在不等于余额、权限或网络正常。点击「更新本期周报」后会显示真正调用结果；失败时保留已有报告，并明确降级。费用按已核验公开报价估算并记录 Token；实际扣款以 DeepSeek 账单为准，不自动充值。
