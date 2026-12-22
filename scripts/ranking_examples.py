#!/usr/bin/env python3
"""Reproduce the handbook using public rule definitions and fictional events only."""
import argparse
from datetime import timedelta
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from macro import core, feed, release_facts, signals

OUTPUT = ROOT / "web" / "ranking-data.js"
HANDBOOK = ROOT / "docs" / "资讯推荐算法.md"
START = core.dt("2026-12-01T12:00:00+08:00")
SCENARIOS = [
    ("watch", "只关注", None, 0, False),
    ("held", "持有 20%", 20, 0, False),
    ("later", "再过 10 小时", 20, 10, False),
    ("conflict", "出现数值冲突", 20, 0, True),
]


def example(weight, hours, conflict):
    """Feed the same prequalified events through the production scoring and reranking."""
    cutoff = START + timedelta(hours=hours)
    profile = dict(selection_mode="custom", topic="中国利率", assets=[
        dict(id="SAMPLE-A", name="星河电池", market="A", issuer="star", currency="CNY",
             factors=["中国利率"], confirmed=True, position="watch" if weight is None else "held", weight=weight),
        dict(id="SAMPLE-B", name="青松银行", market="A", issuer="pine", currency="CNY",
             factors=["中国利率"], confirmed=True, position="watch"),
    ])
    rows = []
    for key, title, age, outlet, url in [
        ("A", "星河电池订单增长20%", 0, "示例财经", "https://example.org/orders"),
        ("B", "星河电池新产线投产", 1, "示例财经", "https://example.org/supply"),
        ("C", "青松银行净利润增长8%", 3, "示例财经", "https://example.org/profit"),
        ("D", "贷款市场报价利率 LPR 公布日程", -9, "示例日历", "https://www.chinamoney.com.cn/"),
        ("B2", "星河电池新产线投产", 1, "示例转载", "https://tushare.pro/document/2?doc_id=143"),
    ]:
        moment = START - timedelta(hours=age)
        event = dict(id=key, title=title, quote=title, date=moment.date().isoformat(), source_url=url,
                     source_name=outlet, kind="news", factors=[], fact_status="媒体报道")
        if key == "D":
            event.update(kind="calendar", scheduled_at=moment.isoformat(), factors=["中国利率"],
                         fact_status="示例日程")
        else:
            event.update(released_at=moment.isoformat(), corpus={"key": "news-sina"})
        if key == "A" and conflict:
            event.update(status="conflict", fact_status="来源冲突")
        matches = feed.associations(event, profile["assets"])
        ranking = feed.rank(event, profile, matches, cutoff)
        rows.append(dict(event, ranking=ranking, score=ranking["total"]))
    return [dict(id=e["id"], title=e["title"], parts=list(e["ranking"]["parts"].values()),
                 base=e["ranking"]["base_score"], penalty=e["ranking"]["diversity_penalty"],
                 final=e["ranking"]["total"], conflict=e.get("status") == "conflict")
            for e in feed.shortlist(rows)]


def data():
    patterns = {}
    for module in (signals, feed, release_facts):
        patterns[module.__name__.split(".")[-1]] = {
            k: ("(?i)" if v.flags & re.I else "") + v.pattern
            for k, v in vars(module).items() if k.isupper() and isinstance(v, re.Pattern)}
    return dict(version=core.RULE_VERSION,
                cases=[dict(id=key, label=label, rows=example(weight, hours, conflict))
                       for key, label, weight, hours, conflict in SCENARIOS],
                aliases=signals.ALIASES, industries=signals.INDUSTRIES,
                generic=sorted(signals.GENERIC), patterns=patterns)


def javascript():
    return ("// Generated from the local ranking code by scripts/ranking_examples.py --write.\n"
            "const RankingData = " + json.dumps(data(), ensure_ascii=False, indent=2) + ";\n")


def handbook():
    """Render a GitHub-readable counterpart of the offline guide, from one text source."""
    from bs4 import BeautifulSoup

    guide = BeautifulSoup(OUTPUT.with_name("guide.html").read_text(encoding="utf-8"), "html.parser")
    panel = guide.select_one('[data-guide-panel="ranking"]')
    rules = data()
    blocks = ["# 荔观资讯推荐算法",
              "<!-- 由 scripts/ranking_examples.py --write 生成。请在 web/guide.html 修改规则说明。 -->",
              f"规则版本 `{rules['version']}` · [使用指南](使用指南.md) · "
              "[操作指南](../web/guide.html#ranking)（下载项目后用浏览器打开）",
              "工作台右上角打开「操作指南 → 资讯推荐算法」。查看单条资讯的实际分数，"
              "请打开「更多资料 → 推荐分解」。以下算例使用虚构公司和消息。"]
    equations = iter([
        r"R=\max_i\min(35,A_i+H_i+W_i)",
        r"T=\operatorname{round}\left(15\times2^{-\frac{|t|}{h}},2\right)",
        r"D=\min(32,11n)+7\max(0,c-2)+16a+35u",
    ])

    def table(header, rows):
        def row(cells):
            return "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"
        blocks.append("\n".join([row(header), row(["---"] * len(header)), *(row(r) for r in rows)]))

    def samples():
        for case in rules["cases"]:
            blocks.append("### " + case["label"])
            table(["顺序", "事件", "关联", "重要性", "来源", "时效", "偏好", "基础分", "扣分", "最终分"],
                  [[i, item["title"] + ("（冲突）" if item["conflict"] else ""),
                    *item["parts"], item["base"], item["penalty"], item["final"]]
                   for i, item in enumerate(case["rows"], 1)])

    def terms():
        blocks.append("行业字段排除的泛词包括 " + "、".join(rules["generic"]) + "。代码自带的行业词仍有效。")
        codes = sorted(set(rules["aliases"]) | set(rules["industries"]))
        table(["证券", "额外别名", "行业词"],
              [[c, "、".join(rules["aliases"].get(c, ())) or "—",
                "、".join(rules["industries"].get(c, ())) or "—"] for c in codes])
        for module, patterns in rules["patterns"].items():
            text = "\n\n".join(f"{key}\n{pattern}" for key, pattern in patterns.items())
            blocks.append(f"<details>\n<summary>{module}.py · {len(patterns)} 组命名表达式</summary>"
                          f"\n\n```text\n{text}\n```\n\n</details>")

    def render(node, level=2):
        for el in node.find_all(recursive=False):
            classes = el.get("class", ())
            if "guide-meta" in classes or "guide-links" in classes or el.has_attr("data-example"):
                continue
            if "guide-formula" in classes:
                table(["分项", "代号", "上限"], [[s.find(string=True), k, s.b.text]
                                             for k, s in zip("RISTP", el.select(".guide-sum span"))])
                blocks.extend([r"$$B=R+I+S+T+P,\qquad F=\max(0,B-D)$$", el.p.text])
            elif "guide-flow" in classes:
                blocks.append(" → ".join(s.text for s in el.find_all("span")))
            elif "guide-scenarios" in classes:
                samples()
            elif el.has_attr("data-terms"):
                terms()
            elif el.name == "details":
                blocks.append("#" * (level + 1) + " " + el.summary.text.strip())
                render(el, level + 1)
            elif el.name in ("h2", "h3"):
                blocks.append("## " + el.text.strip())
            elif el.name == "p":
                blocks.append(el.get_text().strip())
            elif el.name == "math":
                blocks.append("$$" + next(equations) + "$$")
            elif el.name == "table":
                table([c.text for c in el.thead.find_all("th")],
                      [[c.text for c in r.find_all(["td","th"])] for r in el.tbody.find_all("tr")])
            elif el.name in ("ul", "ol"):
                blocks.append("\n".join((f"{i}. " if el.name == "ol" else "- ") + li.text.strip()
                                        for i, li in enumerate(el.find_all("li"), 1)))
            elif el.name == "dl":
                table(["参数", "计算口径"], [[d.dt.text, d.dd.text] for d in el.find_all("div")])
            elif el.name == "div":
                render(el, level)
    render(panel)
    return "\n\n".join(blocks) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Rebuild offline examples, dictionary and Markdown")
    args = parser.parse_args()
    if args.write:
        OUTPUT.write_text(javascript(), encoding="utf-8")
        HANDBOOK.write_text(handbook(), encoding="utf-8")
    else:
        for scenario in data()["cases"]:
            print(scenario["label"])
            for row in scenario["rows"]:
                print(row["id"], row["title"], row["parts"], row["base"], "-", row["penalty"], "=", row["final"])
