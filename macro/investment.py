"""Local, user-initiated event reviews. Saved reports and the ranking algorithm stay immutable."""
from collections import OrderedDict
import json
import os
import secrets
import threading
import time

from . import core, corpus, governance, investment_evidence as evidence, investment_model as model
from . import briefing, demo, investor_selection, llm, portfolio, sources

CACHE_SECONDS = 15 * 60
PREFIX = "investment_review:"
MAX_RESULTS = 64
STATUSES = ("open", "supported", "rejected", "paused")


class ReportChanged(ValueError):
    """The live snapshot moved. Only the read-only context can be refreshed automatically."""


class Desk:
    def __init__(self, service):
        self.service = service
        self.store = service.store
        self.generating = threading.Lock()
        self.guard = threading.Lock()
        self.results = OrderedDict()
        self.supplements = {}
        self.briefs = OrderedDict()
        self.brief_lock = threading.Lock()

    def _resolve(self, data, *, preview=False):
        event_id, report_id, day = (data.get(k, "") for k in ("event_id", "report_id", "day"))
        if not all(isinstance(v, str) and len(v) <= 150 for v in (event_id, report_id, day)):
            raise ValueError("事件参数无效")
        if not report_id or not event_id:
            raise ValueError("需要本期报告与事件")
        report = self.store.report()
        if report and report_id != report["id"]:
            raise ReportChanged("本期列表已更新，请打开最新资料后再选视角。")
        if not report or (not preview and "历史" in report["mode"]):
            raise ValueError("历史快照保留当时的资料。请回到本期内容再生成。")
        if not preview and (self.store.get("demo_mode") or os.environ.get("MACROLICHI_OFFLINE_DEMO") == "1"):
            raise ValueError("离线体验不连接模型。")
        if core.digest(portfolio.effective(self.store.get("profile"))) != report.get("profile_version"):
            raise ValueError("组合已更新，请刷新本期内容后再试。")
        event = self.service.read_event(report, event_id, day)
        if (not event or governance.is_excluded(event) or bool(event.get("example")) != preview
                or (preview and not event_id.startswith(("synthetic-", "housing-")))
                or (event.get("kind") == "housing" and not (preview or event.get("housing_official")))
                or (event.get("corpus") and event["corpus"].get("key") not in corpus.ACTIVE)
                or core.dt(event["known_at"]) > core.dt(report["cutoff"])
                or (not preview and core.dt(report["cutoff"]) > core.dt(core.now()))):
            raise ValueError("本期没有可供解读的这条资料。")
        if event.get("status") == "conflict" or event.get("conflicting_sources"):
            raise ValueError("来源存在分歧，暂停解读。请先核对原文与统计口径。")
        return report, event

    def context(self, data):
        preview = self.store.get("demo_mode") == demo.MARKER
        report, event = self._resolve(data, preview=preview)
        targets = evidence.targets(report, event)
        route = investor_selection.select(report["profile"], event, targets)
        ids = list(dict.fromkeys(k for order in route["orders"] for k in order["styles"]))
        cards = {k: dict(model.card(k), thinking=model.prompts(k, targets[0], event)) for k in ids}
        if not targets[0]["id"] and len(targets) > 1:
            for k in ids:
                cards[k]["asset_thinking"] = model.prompts(k, targets[1], event)
        styles = [cards[k] for k in route["styles"]]
        route["alternates"] = [cards[k] for k in ids if k not in route["styles"]]
        if preview:
            return dict(targets=targets, styles=styles, route=route, provider="offline", model="",
                        configured=False, preview=demo.examples(event, ids), topic="")
        provider = self.service.llm_provider()
        config = llm.provider_config(provider)
        return dict(targets=targets, styles=styles, route=route,
                    provider=provider, model=config["model"], configured=bool(llm.secret(config["key"])),
                    topic=evidence.public_topic(event) if provider == "openai" else "")

    def _period(self, data, *, preview=False):
        report = self.store.report()
        if not report or data.get("report_id") != report["id"]:
            raise ReportChanged("本期已更新，请重新打开时段研究。")
        if not preview and (self.store.get("demo_mode") or os.environ.get("MACROLICHI_OFFLINE_DEMO") == "1"):
            raise ValueError("离线体验不连接模型。")
        if not preview and ("历史" in report["mode"] or core.dt(report["cutoff"]) > core.dt(core.now())):
            raise ValueError("请先更新资讯，再使用本期研究。")
        if core.digest(portfolio.effective(self.store.get("profile"))) != report.get("profile_version"):
            raise ReportChanged("关注组合有变化，请重新打开时段研究。")
        period, anchor = data.get("period", ""), data.get("anchor", "")
        start, _ = briefing.bounds(period, anchor, core.dt(report["cutoff"]))
        key = (report["id"], period, start, preview)
        # A double click and a second tab share one bounded local scan. Do not hold
        # the paid generation lock for previews; a different event can still open.
        with self.brief_lock:
            prior = self.briefs.get(key)
            if prior and time.monotonic() - prior[0] < CACHE_SECONDS:
                info, route = prior[1:]
            else:
                info, route = briefing.build(self.store, report, period, anchor, preview=preview)
                self.briefs[key] = (time.monotonic(), info, route)
                self.briefs.move_to_end(key)
                if len(self.briefs) > 16:
                    self.briefs.popitem(last=False)
        if self.store.get("current_report_id") != report["id"]:
            raise ReportChanged("本期已更新，请重新打开时段研究。")
        return report, info, route

    def period_context(self, data):
        preview = self.store.get("demo_mode") == demo.MARKER
        report, info, route = self._period(data, preview=preview)
        provider = self.service.llm_provider()
        config = llm.provider_config(provider)
        styles = [dict(model.card(k), thinking=[model.SKILLS[k]["opening"]["overview"],
                       "把这几份材料并排读，哪些线索能互相印证？"]) for k in route["styles"]]
        return dict(report_id=report["id"], brief=info, styles=styles, route=dict(route, orders=[route]),
                    targets=[briefing.target(info)], provider="offline" if preview else provider,
                    configured=False if preview else bool(llm.secret(config["key"])),
                    preview=demo.period_example(info, route["styles"]) if preview else None,
                    model="" if preview else config["model"], topic="")

    def _supplement(self, report, event, key, renew):
        topic = evidence.public_topic(event)
        if not topic:
            raise ValueError("本事件没有适合外部检索的公开关键词。")
        signature = (report["id"], event["id"], topic)
        now = time.monotonic()
        self.supplements = {k: v for k, v in self.supplements.items() if now - v[0] < CACHE_SECONDS}
        if signature in self.supplements and not renew:
            return self.supplements[signature][1], None, ""
        try:
            entry, usage, note = model.search(key, topic)
        except sources.SourceError:
            return None, None, "网页检索暂时不可用，本次只使用本机材料。"
        if entry:
            self.supplements[signature] = (now, entry)
        return entry, usage, note

    def generate(self, data):
        allowed = {"event_id", "report_id", "day", "asset_id", "provider", "style", "web", "renew"}
        if "period" in data:
            allowed = (allowed - {"day"}) | {"period", "anchor"}
        if (set(data) - allowed or type(data.get("web", False)) is not bool
                or not all(isinstance(data.get(k, ""), str) for k in allowed - {"web"})):
            raise ValueError("请从本期事件选择研究对象和方法。")
        style = data.get("style")
        if style not in model.SKILLS:
            raise ValueError("未知的研究方法")
        # Do not queue a second billable run on a double click or a second tab.
        if not self.generating.acquire(False):
            raise ValueError("已有一个视角正在生成，请稍后查看。")
        try:
            brief = None
            if "period" in data:
                if data.get("web") or data.get("asset_id") != "":
                    raise ValueError("跨事件研究仅使用该时段的本机材料。")
                report, brief, route = self._period(data)
                if not brief["ready"] or data.get("event_id") != brief["event_id"]:
                    raise ValueError("资料不足或时段已变更，请重新核对。")
                event = dict(id=brief["event_id"], title=brief["title"], kind="brief")
                target, visible = briefing.target(brief), route["styles"]
            else:
                report, event = self._resolve(data)
                target = next((t for t in evidence.targets(report, event) if t["id"] == data.get("asset_id")), None)
                if not target:
                    raise ValueError("请选择本事件已匹配的资产。")
                visible = model.visible_styles(report["profile"], event, target)
            provider = self.service.llm_provider()
            web = data.get("web", False)
            if data.get("provider") != provider or (web and (provider != "openai" or event.get("kind") == "housing")):
                raise ValueError("服务或检索设置已变更，请重新打开详情。")
            if style not in visible:
                raise ValueError("该视角不在本次列表中，请重新打开事件。")
            signature = (report["id"], event["id"], target["id"], provider, style, web)
            renew = data.get("renew")
            with self.guard:
                old = self.results.get(signature)
                if renew and (not old or old[1]["ticket"] != renew):
                    raise ValueError("上一次解读已更新或过期，请重新打开详情。")
                if not renew and old and time.monotonic() - old[0] < CACHE_SECONDS:
                    return dict(old[1], cached=True, saved=bool(self.store.get(PREFIX + old[1]["ticket"])))
            config = llm.provider_config(provider)
            key = llm.secret(config["key"])
            if not key:
                raise ValueError("未配置 " + config["label"] + " 密钥，请在系统设置查看连接状态。")
            if brief:
                local, stats = brief["rows"], brief["stats"]
            else:
                local, stats = evidence.related(self.store.path.parent, event, target, report["cutoff"])
            external, web_usage, warning = self._supplement(report, event, key, renew) if web else (None, None, "")
            try:
                if brief:
                    answer, run = model.analyze_period(provider, key, model.SKILLS[style], target, brief, report["cutoff"])
                else:
                    answer, run = model.analyze(provider, key, model.SKILLS[style], target, event,
                                                local, external, report["cutoff"])
            except sources.SourceError as exc:
                message = str(exc)
                if message.startswith("HTTP "):
                    message = {"401": "密钥无效，请检查服务配置。", "403": "当前账号无权使用该服务。",
                               "404": "模型不可用，请检查当前账号的模型权限。", "429": "请求受限，请核对额度或稍后重试。"
                               }.get(message[5:], "模型服务未完成请求，请稍后重试。")
                elif "校验" not in message:
                    message = "未收到完整解读，请检查网络或稍后重试。"
                raise ValueError(config["label"] + " · " + message) from None
            run["web_usage"] = web_usage
            # An automatic refresh may have landed during a paid request. Keep the
            # original cutoff and event identity, never attach it to the newer report.
            if (core.digest(portfolio.effective(self.store.get("profile"))) != report.get("profile_version")
                    or self.service.llm_provider() != provider):
                raise ValueError("生成期间组合或服务已变化，请重新打开最新事件。")
            result = dict(ticket=secrets.token_hex(12), cached=False, generated_at=core.now(),
                          event_id=event["id"], report_id=report["id"], cutoff=report["cutoff"],
                          title=event["title"], target=target, style=style, answer=answer, run=run,
                          method=model.card(style),
                          local=local, stats=stats, external=external, web=web, warning=warning)
            if brief:
                result["period"] = {k: brief[k] for k in ("period", "start", "end", "prices")}
            with self.guard:
                self.results[signature] = (time.monotonic(), result)
                self.results.move_to_end(signature)
                if len(self.results) > MAX_RESULTS:
                    self.results.popitem(last=False)
            return result
        finally:
            self.generating.release()

    def save(self, body):
        """Save an accepted result by ticket. Never echo client-supplied prose as AI output."""
        status = body.get("status", "open")
        if (set(body) - {"ticket", "status"} or not isinstance(body.get("ticket"), str)
                or len(body["ticket"]) != 24 or status not in STATUSES):
            raise ValueError("无效的复盘编号")
        ticket = body["ticket"]
        with self.guard:
            existing = self.store.get(PREFIX + ticket)
            if existing:
                return existing
            item = next((r for _, r in self.results.values() if r["ticket"] == ticket), None)
            if item is None:
                raise ValueError("解读已过期，请重新打开事件。")
            at = core.now()
            entry = dict(item, status=status, notes=[dict(status=status, text="首次记录", at=at)],
                         saved_at=at, revision=0)
            self.store.put(PREFIX + ticket, entry)
            return entry

    def reviews(self, page=1):
        if type(page) is not int or not 1 <= page <= 100000:
            raise ValueError("页码无效")
        with self.store.connect() as c:
            pattern = PREFIX + "*"
            total = c.execute("SELECT count(*) FROM kv WHERE key GLOB ?", (pattern,)).fetchone()[0]
            pages = max(1, (total + 9)//10)
            page = min(page, pages)
            rows = c.execute("""SELECT value FROM kv WHERE key GLOB ?
                                ORDER BY rowid DESC LIMIT 10 OFFSET ?""", (pattern, (page-1)*10))
            return dict(page=page, pages=pages, total=total, items=[json.loads(r[0]) for r in rows],
                        styles=model.cards())

    def update(self, data):
        if (set(data) != {"ticket", "status", "note", "revision"}
                or not isinstance(data["ticket"], str) or len(data["ticket"]) != 24
                or data["status"] not in STATUSES
                or type(data["revision"]) is not int
                or not isinstance(data["note"], str) or len(data["note"]) > 600):
            raise ValueError("请选择判断状态，复盘记录限 600 字。")
        key = PREFIX + data["ticket"]
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
            if not row:
                raise ValueError("未找到这条复盘。")
            entry = json.loads(row[0])
            if entry["revision"] != data["revision"]:
                raise ValueError("另一页面已记录新进展，请刷新后再写入。")
            note = data["note"].strip()
            if not note and entry["status"] == data["status"]:
                raise ValueError("请填写核对结果或更改状态。")
            entry["notes"].append(dict(status=data["status"], text=note, at=core.now()))
            entry.update(status=data["status"], revision=entry["revision"]+1)
            c.execute("UPDATE kv SET value=? WHERE key=?", (json.dumps(entry, ensure_ascii=False), key))
        return entry
