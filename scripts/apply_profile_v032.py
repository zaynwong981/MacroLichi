"""v0.3.2 需求01：通过业务接口恢复基线六只证券并新增四只关注标的。

在本机项目根目录运行（服务需处于停止状态）：

    .venv/bin/python scripts/apply_profile_v032.py

与页面「保存组合」走完全相同的 Service.save_profile 路径：
- 基线六只沿用 macro/sample.py 中的发行人与暴露标签；
- 新增四只（600519.SH / 601899.SH / 688981.SH / NVDA）覆盖消费、资源、半导体、AI 算力方向；
- 不写入权重，不修改已保存报告（旧报告各自保留组合快照）；
- 幂等：重复运行结果一致。
"""

import copy
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from macro.sample import PROFILE  # noqa: E402
from macro.service import Service  # noqa: E402


def main():
    service = Service(ROOT)
    current = service.store.get("profile")
    print("当前组合（{} 只）：{}".format(len(current["assets"]), "、".join(a["id"] for a in current["assets"])))
    body = copy.deepcopy(PROFILE)
    body["example"] = False  # 用户明确定义的组合，不再保留示例标识
    body["simplified"] = True  # 复用页面保存路径的字段补全逻辑
    saved = service.save_profile(body)
    print("已保存组合（{} 只）：{}".format(len(saved["assets"]), "、".join(a["id"] for a in saved["assets"])))
    print("示例标识 example = {}；权重保持为空。".format(saved["example"]))
    print("旧报告不受影响；下一次「更新本期周报」将应用新组合。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
