# Tushare Token 配置

Tushare 的 API Key 在平台中称为 **Token**。本项目约定配置名为 `TUSHARE_TOKEN`，不是要求平台更改密钥名称。

## 配置步骤

1. 登录 [Tushare](https://tushare.pro/)，在个人中心找到接口 Token，复制完整内容。
2. 在 Mac 的“终端”执行：

```sh
python3 /Users/zaynwong/Code/MacroEventAgent/scripts/configure_tushare.py
```

3. 在提示处粘贴 Token 并回车。输入时不会显示字符，这是正常现象。不要把 Token 发到聊天里。
4. 看到“已保存到项目 .env.local”即完成本地配置；还不代表接口权限验证通过。

脚本仅使用 Python 标准库，无需安装 Tushare SDK。文件保存在项目根目录 `.env.local`，权限为仅当前用户可读写；`.gitignore` 已排除密钥文件。重复运行可以更换 Token，并保留其他配置行。脚本不会调用接口，不会写入 shell 启动文件，也不会修改全局环境变量。

## 后续程序如何读取

`.env.local` 不会被 Python 或 Tushare 自动读取。未来后端需显式加载，再把 Token 传给 SDK。例如安装 `tushare` 和 `python-dotenv` 后：

```python
import os
from dotenv import load_dotenv
import tushare as ts

load_dotenv("/Users/zaynwong/Code/MacroEventAgent/.env.local")
pro = ts.pro_api(os.environ["TUSHARE_TOKEN"])
```

该代码是读取方式说明，当前没有安装依赖或运行接口。不要打印环境变量、Token 或完整请求体。日后验证仅报告接口状态、条数和字段，不展示凭证。

## 用户已确认的付费权限（2026-09-10）

| 数据 | 接口 | 文档 | 接入注意点 |
| --- | --- | --- | --- |
| 国家政策库 | `npr` | [406](https://tushare.pro/document/2?doc_id=406) | `url`、`content_html` 非默认输出，应明确指定；优先沿原始链接核验 |
| 新闻快讯 | `news` | [143](https://tushare.pro/document/2?doc_id=143) | 必填来源 `src` 与起止时间；如财联社为 `cls`；文档未列原文 URL 输出字段 |
| 新闻通讯 | `major_news` | [195](https://tushare.pro/document/2?doc_id=195) | `content` 非默认输出；来源参数示例用“新浪财经”等中文名，与快讯的标识不同 |
| 新闻联播文字稿 | `cctv_news` | [154](https://tushare.pro/document/2?doc_id=154) | 日期为 `YYYYMMDD`；一日多条分段稿，不能误当重复消息 |

当前状态：**2026-09-10 四个接口均通过账户级小样本读取验证，HTTP 200、API code 0，均返回非空数据。** 四类数据作为政策发现与资讯补充的优先路线，不需要重新购买同类数据。它们不自动包含三地行情、复权数据、未来经济日历或市场一致预期权限。

## 账户级验证结果

验证时间：2026-09-10 11:58 北京时间。通过 HTTPS 读取，每个接口仅请求一次；只保存状态、条数、字段完整情况和时间范围，不保存 Token、完整请求或新闻正文。详见 [验证记录](research/tushare-auth-check-2026-09-10.json)。

| 接口 | 验证范围 | 返回条数 | 结果 |
| --- | --- | --- | --- |
| `npr` | 9 月 3–9 日政策 | 7 | 链接、正文、发布时间等所请求字段齐全；1 条主题分类为空 |
| `news` | 财联社 9 月 9 日 09:00–10:00 | 21 | 标题、正文、时间、分类均非空 |
| `major_news` | 新浪财经 9 月 9 日全天 | 454 | 标题、正文、时间、来源均非空 |
| `cctv_news` | 9 月 9 日 | 16 | 日期、标题、正文均非空 |

长篇新闻实返 454 条，超过当前文档的“单次最大 400 行”，已记录为文档与实测差异；不能据此推断无上限或当天数据完整。后续采集应使用时间分段、去重和完整性检查。此次只验证权限、非空返回及字段可得性，没有对正文事实、新闻覆盖率、时区语义或持续稳定性作全面验收。

原政策库链接末尾的中文分号已在此去掉，正确参数是 `doc_id=406`。
