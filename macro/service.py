import copy
import csv
import io
import json
import threading
import time
from datetime import datetime, timedelta
from . import core, llm, sources, governance, portfolio, housing
from .sample import SEED
from .store import Store


class Service:
    def __init__(self, root):
        self.store = Store(root)
        # Migrate only current preferences; historical reports retain their provenance.
        settings = self.settings()
        if self.store.get("settings") != settings:
            self.store.put("settings", settings)
        self.lock = threading.Lock()
        self.job = {"status": "idle", "message": ""}
        if self.store.get("profile") is None:
            self.store.put("profile", portfolio.baseline())
        if not self.store.event_count():
            self.store.upsert_events([core.sanitize_event(e) for e in SEED])
        if not self.store.report():
            self.build("2026-09-09T12:01:00+08:00", False, True)

    @staticmethod
    def display_report(report):
        if not report:
            return report
        return {**report, "events": [governance.display_event(e) for e in report["events"]]}

    def state(self):
        return {
            "profile": self.store.get("profile"),
            "report": self.display_report(self.store.report()),
            "history": self.store.report_summaries(),
            "watches": self.store.watches(),
            "feedback": self.store.feedbacks(),
            "sources": self.store.get("source_status", []),
            "fx": self.store.get("fx"),
            "credentials": {
                "deepseek": bool(sources.secret("DEEPSEEK_API_KEY")),
                "tushare": bool(sources.secret("TUSHARE_TOKEN")),
            },
            "job": dict(self.job),
            "version": core.VERSION,
            "demo_mode": self.store.get('demo_mode'),
            "settings": self.settings(),
            "event_version_count": self.store.event_count(),
        }

    def remember_snapshot(self, key, value, when):
        history = self.store.get(key + "_history", [])
        old = self.store.get(key)
        if not history and old:
            previous = (
                max(x["checked_at"] for x in old)
                if key == "source_status"
                else old["fetched_at"]
            )
            history.append({"at": previous, "value": old})
        history.append({"at": when, "value": value})
        self.store.put(key + "_history", history[-180:])
        self.store.put(key, value)

    def asof_snapshot(self, key, cutoff, default=None):
        history = [
            x
            for x in self.store.get(key + "_history", [])
            if core.dt(x["at"]) <= cutoff
        ]
        if history:
            return max(history, key=lambda x: core.dt(x["at"]))["value"]
        return self.store.get(key, default)

    def settings(self):
        """Normalize legacy model selections without changing reading preferences."""
        return {
            "calendar_view": "week",
            "glossary": True,
            **(self.store.get("settings") or {}),
            "llm_provider": llm.DEFAULT_PROVIDER,
        }

    def llm_provider(self):
        """当前唯一模型服务为 DeepSeek。"""
        return llm.DEFAULT_PROVIDER

    def build(self, cutoff, use_llm=True, replay=False, profile=None, persist=True, housing_profile=None):
        cutoff = core.dt(cutoff)
        profile = portfolio.effective(profile if profile is not None else self.store.get("profile"))
        assets = profile["assets"]
        events = []
        for id, versions in self.store.events().items():
            usable = sorted(
                [e for e in versions if core.dt(e["known_at"]) <= cutoff],
                key=lambda e: core.dt(e["known_at"]),
            )
            if not usable:
                continue
            facts = [v for v in usable if v.get("actual") is not None]
            # A later refresh of a schedule must not erase a released value.
            e = copy.deepcopy((facts or usable)[-1])
            if governance.is_excluded(e):
                continue
            competing = [
                v
                for v in usable
                if v.get("actual") is not None
                and v.get("reference") == e.get("reference")
                and v.get("unit") == e.get("unit")
                and v.get("basis") == e.get("basis")
                and v.get("actual") != e.get("actual")
            ]
            if competing and e.get("actual") is not None:
                if any(
                    v["source_url"] != e["source_url"] for v in competing
                ) and not e.get("revision_confirmed"):
                    e["status"] = "conflict"
                    e["fact_status"] = "来源冲突"
                    e["conflicting_sources"] = [
                        {
                            "source_url": v["source_url"],
                            "source_name": v["source_name"],
                            "quote": v["quote"],
                        }
                        for v in competing
                    ] + [
                        {
                            "source_url": e["source_url"],
                            "source_name": e["source_name"],
                            "quote": e["quote"],
                        }
                    ]
                else:
                    e["fact_status"] = "修订"
            if not core.in_window(e, cutoff):
                continue
            e["quote"] = governance.clean_content(e["quote"])
            score, matches = core.relevance(e, assets)
            if not matches:
                continue
            ranking = core.priority(e, assets, cutoff)
            e.update(score=ranking["total"], ranking=ranking, matches=matches, phase=core.phase(e, cutoff))
            e["related_weight"] = (
                None
                if profile.get("weight_scope") == "watchlist" or any(
                    a.get("weight") is None for a in assets if a["id"] in {m["id"] for m in matches}
                )
                else sum(
                    a.get("weight") or 0
                    for a in assets
                    if a["id"] in {m["id"] for m in matches}
                )
            )
            e["evidence_strength"] = (
                "不足"
                if not all(a["confirmed"] for a in matches)
                or e.get("status") == "conflict"
                else "有限"
            )
            e["evidence_reason"] = (
                "资产标签映射与单一来源机制解释；没有验证过的因果模型或预测胜率"
            )
            if e.get("released_at") and core.dt(e["released_at"]) > cutoff:
                e["actual"] = None
            e["surprise"] = core.surprise(e.get("actual"), e.get("forecast"), e)
            e["versions"] = [
                {
                    "version": v["version"],
                    "known_at": v["known_at"],
                    "quote": v["quote"],
                    "actual": v.get("actual"),
                    "forecast": v.get("forecast"),
                    "fact_status": v.get("fact_status"),
                    "released_at": v.get("released_at"),
                }
                for v in usable
            ]
            e["market_responses"] = []
            for a in matches:
                response = core.market_response(
                    self.store.prices(a["id"], cutoff), e, cutoff
                )
                if response:
                    e["market_responses"].append(dict(response, asset_id=a["id"]))
            events.append(e)
        events.sort(
            key=lambda e: (
                -e["score"],
                0 if e["phase"] == "待公布" else 1,
                e.get("date", ""),
                e["id"],
            )
        )
        # Collapse similar policy/news themes per day. Keep the strongest source first.
        unique = []
        themes = set()
        for e in events:
            topic = (
                (e.get("kind"), e.get("date"), tuple(sorted(e["factors"])))
                if e.get("kind") in ["news", "policy"]
                else e["id"]
            )
            if topic not in themes:
                unique.append(e)
                themes.add(topic)
        selected = unique[:7]
        statuses = [
            s
            for s in self.asof_snapshot("source_status", cutoff, [])
            if core.dt(s["checked_at"]) <= cutoff
        ]
        fx = self.asof_snapshot("fx", cutoff)
        if fx and core.dt(fx["fetched_at"]) > cutoff:
            fx = None
        provider = self.llm_provider()
        housing_snapshot = housing.snapshot(self.store, cutoff.isoformat(), housing_profile)
        key = core.digest(
            {
                "cutoff": cutoff.isoformat(),
                "profile": profile,
                "events": [(e["id"], e["version"]) for e in selected],
                "source_status": statuses,
                "fx": fx,
                "responses": [e["market_responses"] for e in selected],
                "watches": self.store.watches(),
                "llm": provider if use_llm else False,
                "rules": core.RULE_VERSION,
                "housing": housing_snapshot,
            }
        )
        prior = self.store.report(key)
        if prior:
            return prior
        analyses = {}
        run = {"provider": None, "cost_estimate": None, "usage": None}
        mode = "历史示例" if replay else "观察框架"
        warnings = []
        eligible = [e for e in selected if e.get("status") != "conflict"]
        if use_llm and eligible:
            try:
                analyses, run = llm.generate(eligible, provider)
                warnings.extend(run.get("warnings", []))
                mode = "历史回放 · {} 生成".format(run["provider"]) if replay else run["provider"] + " 生成"
                if len(analyses) < len(eligible):
                    mode += " · 部分解释降级"
            except sources.SourceError as e:
                warnings.append(str(e))
                run = getattr(e, "run", run)
        for e in selected:
            if e.get("status") == "conflict":
                e["analysis"] = {
                    "summary": "来源冲突，暂停影响方向判断。请先核对原始发布。",
                    "paths": [],
                    "watch": ["核对冲突的来源与统计口径。"],
                    "evidence_ids": [e["id"]],
                }
            else:
                e["analysis"] = analyses.get(e["id"]) or llm.fallback(e)
            e["card_summary"] = core.brief(e["analysis"]["summary"])
            e["analysis_status"] = (
                "模型草稿，需判断" if e["id"] in analyses else "规则观察框架"
            )
        warnings.extend(
            [
                "未接入市场一致预期；不计算超预期程度。",
                "USD/CNH、最新 SLF 和完整事件召回率尚未核验。",
            ]
        )
        if profile.get("example"):
            warnings.append("当前为示例关注组合；宏观暴露标签需你确认。")
        failed = [s["name"] for s in statuses if s["status"] == "error"]
        if failed:
            warnings.append("本次无法更新：" + "、".join(failed))
        if replay:
            warnings.insert(
                0, "历史样例 / 回放：仅使用当时已有快照，不能代表今天的事件。"
            )
        report = {
            "id": key,
            "created_at": core.now(),
            "cutoff": cutoff.isoformat(),
            "until": (cutoff + timedelta(days=7)).isoformat(),
            "mode": mode,
            "profile": profile,
            "profile_version": core.digest(profile),
            "events": selected,
            "candidate_count": len(unique),
            "warnings": warnings,
            "sources": statuses,
            "fx": fx,
            "selection_note": "按组合覆盖、关联广度、影响机制、来源及可跟进状态综合排序；常规逆回购降权；评分不代表价格预测",
            "run": run,
            "rule_version": core.RULE_VERSION,
            "watches": self.store.watches(),
            "housing": housing_snapshot,
        }
        if persist:
            self.store.save_report(report)
        return report

    def start(self, request):
        if not self.lock.acquire(blocking=False):
            raise ValueError("已有更新任务正在运行")
        historical = request.get("cutoff")
        if historical:
            try:
                if core.dt(historical) > core.dt(core.now()):
                    raise ValueError("不能生成未来时刻的已知事实报告")
            except Exception:
                self.lock.release()
                raise
        self.job = {
            "status": "running",
            "message": "读取已保存的资料" if historical else "连接官方来源与行情",
            "started_at": core.now(),
        }

        def worker():
            start = time.monotonic()
            try:
                if not historical:
                    capture = governance.Capture(self.store)
                    events, prices, fx, statuses = sources.collect(
                        self.store.get("profile")["assets"],
                        lambda msg: self.job.update(message=msg),
                        capture=capture,
                    )
                    capture.ingest(events, prices, fx, statuses)
                    previous = {
                        s["name"]: s for s in self.store.get("source_status", [])
                    }
                    for status in statuses:
                        old = previous.get(status["name"], {})
                        status["last_success_at"] = (
                            status["checked_at"]
                            if status["status"] == "ok"
                            else old.get("last_success_at")
                            or (
                                old.get("checked_at")
                                if old.get("status") == "ok"
                                else None
                            )
                        )
                    self.remember_snapshot("source_status", statuses, core.now())
                    if fx:
                        self.remember_snapshot("fx", fx, fx["fetched_at"])
                self.job.update(
                    message=llm.PROVIDERS[self.llm_provider()]["label"]
                    + " 正在分析资产关联与观察条件"
                )
                report = self.build(
                    historical or core.now(),
                    request.get("use_llm", True),
                    bool(historical),
                )
                self.job.update(
                    status="done",
                    message="报告已保存",
                    report_id=report["id"],
                    elapsed=round(time.monotonic() - start, 1),
                )
            except Exception as e:
                if "capture" in locals():
                    capture.fail(type(e).__name__)
                self.job.update(
                    status="error",
                    message=(
                        str(e)
                        if isinstance(e, (sources.SourceError, ValueError))
                        else "更新失败；已有报告仍可使用。" + type(e).__name__
                    ),
                )
            finally:
                self.lock.release()

        threading.Thread(target=worker, daemon=True).start()
        return self.job

    def import_data(self, body):
        if not self.lock.acquire(blocking=False):
            raise ValueError("已有更新或保存任务正在运行，请完成后再导入")
        try:
            return self._import_data(body)
        finally:
            self.lock.release()

    def _import_data(self, body):
        typ, rows = body.get("type"), body.get("rows")
        if typ not in ["events", "prices"]:
            raise ValueError("仅支持 events 或 prices")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 10000:
            raise ValueError("导入需要 1–10000 条记录")
        capture = governance.Capture(self.store)
        capture.raw("人工导入", "local://manual-import", None, json.dumps(body, ensure_ascii=False))
        try:
            if typ == "events":
                validated = [core.sanitize_event(e) for e in rows]
                if any(core.dt(e["known_at"]) > core.dt(core.now()) for e in validated):
                    raise ValueError("资料可得时间不能在未来")
                for e in validated:
                    e["imported"] = True
                    e["fact_status"] = "人工导入 · " + e["fact_status"]
            else:
                validated = [core.validate_price(p) for p in rows]
            summary = capture.ingest(validated if typ == "events" else [], validated if typ == "prices" else [], None, [])
            # Imported rows have one local batch evidence object, not a remote receipt.
            with self.store.connect() as c:
                c.execute("UPDATE lineage SET source='人工导入' WHERE run_id=?", (capture.id,))
            return {"imported": summary["events_accepted"] if typ == "events" else summary["prices_accepted"], "quality_issues": summary["quality_issues"]}
        except (ValueError, TypeError, KeyError) as error:
            capture.issue("import", "", "invalid_import", str(error))
            capture.fail(type(error).__name__)
            raise

    def save_profile(self, body):
        if not self.lock.acquire(blocking=False):
            raise ValueError("正在更新报告或保存组合，请完成后再保存；本次修改尚未保存")
        try:
            return self._save_profile(body)
        finally:
            self.lock.release()

    def _save_profile(self, body):
        # The simplified form owns visible fields only. Never carry another
        # security's hidden mapping over when the user changes its ticker.
        body = copy.deepcopy(body)
        refresh_report = body.pop('refresh_report', False)
        include_report = body.pop('include_report', False)
        if not isinstance(body.get('assets'),list) or not body['assets']:
            raise ValueError('请保留关注池，至少选择一只证券')
        # Selection changes never delete the local asset universe.
        incoming = {a.get('id') for a in body['assets'] if isinstance(a,dict)}
        body['assets'].extend(copy.deepcopy(a) for a in self.store.get('profile')['assets'] if a['id'] not in incoming)
        body['horizon'] = portfolio.horizon(body.get('horizon'))
        if body.pop("simplified", False):
            known = {(a["id"], a["market"]): a for a in portfolio.baseline()["assets"]}
            known.update(
                {(a["id"], a["market"]): a for a in self.store.get("profile")["assets"]}
            )
            for a in body.get("assets", []):
                previous = known.get((a.get("id"), a.get("market")), {})
                a["currency"] = {"A": "CNY", "HK": "HKD", "US": "USD"}.get(
                    a.get("market"), ""
                )
                a["issuer"] = previous.get("issuer") or a.get("id", "")
                a["factors"] = previous.get("factors") or (
                    ["中国利率", "中国需求", "人民币汇率"]
                    if a.get("market") == "A"
                    else ["美元利率", "风险偏好"] if a.get("market") == "US" else ["美元利率", "中国需求", "人民币汇率"]
                )
                a["confirmed"] = bool(previous.get("confirmed", False))
                a["exposure_basis"] = previous.get(
                    "exposure_basis", "基于市场的初始研究假设，未经公司业务核验"
                )
        profile = core.validate_assets(body)
        # Construct first; a failed refresh must leave both saved objects intact.
        report = self.build(core.now(), use_llm=False, profile=profile, persist=False) if refresh_report else None
        self.store.save_profile_report(profile, report)
        if include_report:
            return {"profile": profile, "report": self.display_report(report)}
        return profile

    def save_settings(self, body):
        if not isinstance(body, dict) or not set(body) <= {
            "calendar_view",
            "glossary",
            "llm_provider",
        }:
            raise ValueError("设置无效，请选择日、周或月视图")
        # 兼容只提交阅读偏好的旧客户端，旧模型选择统一迁移。
        merged = self.settings()
        merged.update(body)
        if merged.get("llm_provider") != llm.DEFAULT_PROVIDER:
            raise ValueError("当前仅支持 DeepSeek 模型服务")
        if (
            merged.get("calendar_view") not in ["day", "week", "month"]
            or type(merged.get("glossary")) is not bool
        ):
            raise ValueError("设置无效，请选择日、周或月视图")
        self.store.put("settings", merged)
        return merged

    def housing_overview(self, city='深圳', market='second', area='all'):
        result=housing.overview(self.store,city,market,area)
        result['totals']=housing.asset_totals(self.store,financial=portfolio.effective(self.store.get('profile')))
        return result

    def save_housing(self, body):
        if not self.lock.acquire(blocking=False):
            raise ValueError('已有更新任务，请完成后再保存；房产草稿仍保留')
        try:
            conf=housing.validate_profile(body)
            report=self.build(core.now(),False,persist=False,housing_profile=conf)
            history=self.store.get('housing_profile_history',[])
            history.append({'at':core.now(),'value':conf})
            with self.store.connect() as c:
                for key,value in [('housing_profile',conf),('housing_profile_history',history),('current_report_id',report['id'])]:
                    c.execute('INSERT OR REPLACE INTO kv VALUES (?,?)',(key,json.dumps(value,ensure_ascii=False)))
                c.execute('INSERT OR IGNORE INTO reports VALUES (?,?,?)',(report['id'],report['created_at'],json.dumps(report,ensure_ascii=False)))
            return {'profile':conf,'report':self.display_report(report)}
        finally:
            self.lock.release()

    def collect_housing(self, body):
        if not self.lock.acquire(blocking=False):raise ValueError('已有更新任务正在运行')
        self.job={'status':'running','kind':'housing','message':'连接官方房产来源','started_at':core.now()}
        def worker():
            try:
                from .housing_collect import collect, collect_documents
                result=collect(self.store,lambda m:self.job.update(message=m),refresh=body.get('refresh',False) is True)
                documents_result=collect_documents(self.store)
                r=self.build(core.now(),False)
                self.job.update(status='done',message=f"房产来源已检查：{len(result.get('missing',[]))} 个缺月，{len(result.get('errors',[]))} 项公报失败，{len(documents_result['errors'])} 项政策/LPR来源未更新；本地周报已保存",report_id=r['id'])
            except Exception as e:
                self.job.update(status='error',message='房产采集未完成，已有基线保留：'+(str(e) if isinstance(e,(ValueError,sources.SourceError)) else type(e).__name__))
            finally:self.lock.release()
        threading.Thread(target=worker,daemon=True).start()
        return dict(self.job)

    def calendar(self, report_id, start, end):
        """Read saved schedules as of this report, including non-featured events.

        Navigation never collects new data or invokes a model. Date-only foreign
        schedules retain their source calendar date; they are not midnight UTC.
        """
        r = self.store.report(report_id)
        if not r:
            raise ValueError("报告不存在")
        first, last = (
            datetime.strptime(start, "%Y-%m-%d").date(),
            datetime.strptime(end, "%Y-%m-%d").date(),
        )
        if not 0 <= (last - first).days <= 42:
            raise ValueError("日历范围需为 1–43 天")
        cutoff = core.dt(r["cutoff"])
        featured = {e["id"]: e for e in r["events"]}
        result = []
        bounds = {"first": None, "last": None}
        for id, versions in self.store.events().items():
            usable = sorted(
                [e for e in versions if core.dt(e["known_at"]) <= cutoff],
                key=lambda e: core.dt(e["known_at"]),
            )
            if not usable:
                continue
            facts = [e for e in usable if e.get("actual") is not None]
            e = copy.deepcopy(featured.get(id) or (facts or usable)[-1])
            if governance.is_excluded(e):
                continue
            # Keep raw news as research input, not as a calendar entry. Featured
            # news is still available alongside official schedules and policies.
            if e.get("kind") == "news" and id not in featured:
                continue
            stamp = e.get("released_at") or e.get("scheduled_at")
            day = (
                core.dt(stamp).astimezone(core.CN).date().isoformat()
                if stamp
                else e.get("date")
            )
            if not day:
                continue
            span_start = day if stamp else (e.get("start_date") or day)
            bounds["first"] = min(bounds["first"] or span_start, span_start)
            bounds["last"] = max(bounds["last"] or day, day)
            if day < start or span_start > end:
                continue
            e["calendar_date"], e["calendar_start"] = day, span_start
            e["date_note"] = (
                "北京时间 (GMT+8)"
                if stamp
                else "仅公布日期，时刻未确认"
                + ("；美国事件沿用来源当地日期" if e.get("country") == "US" else "")
            )
            if id not in featured:
                competing = [
                    v
                    for v in usable
                    if v.get("actual") is not None
                    and v.get("reference") == e.get("reference")
                    and v.get("unit") == e.get("unit")
                    and v.get("basis") == e.get("basis")
                    and v.get("actual") != e.get("actual")
                    and v["source_url"] != e["source_url"]
                ]
                if competing and not e.get("revision_confirmed"):
                    e["status"] = "conflict"
                    e["fact_status"] = "来源冲突"
                    e["conflicting_sources"] = [
                        {
                            "source_url": v["source_url"],
                            "source_name": v["source_name"],
                            "quote": v["quote"],
                        }
                        for v in competing + [e]
                    ]
                score, matches = core.relevance(e, r["profile"]["assets"])
                e.update(
                    score=score,
                    matches=matches,
                    phase=core.phase(e, cutoff),
                    versions=usable,
                    market_responses=[],
                    related_weight=None,
                    surprise=core.surprise(e.get("actual"), e.get("forecast"), e),
                    analysis_status="日历资料 · 未生成专项解读",
                    evidence_strength="不足",
                )
                e["analysis"] = {
                    "summary": (
                        "已保存的宏观事件日程。此条未入选该期周报，尚无专项影响解读；请结合来源与关注资产核验。"
                        if e.get("status") != "conflict"
                        else "来源存在冲突，请先核对原始发布，暂停影响方向判断。"
                    ),
                    "paths": [],
                    "watch": [],
                    "evidence_ids": [id],
                }
            result.append(governance.display_event(e))
        # Housing publications have one event per month and never consume the
        # seven equity interpretation slots or include personal loan amounts.
        if r.get('housing'):
            for e in housing.calendar_events(self.store,r['cutoff'],r['housing']['profile']['cities']):
                day=e['calendar_date']
                bounds['first']=min(bounds['first'] or day,day)
                bounds['last']=max(bounds['last'] or day,day)
                if start<=day<=end:result.append(governance.display_event(e))
        return {
            "report_id": r["id"],
            "cutoff": r["cutoff"],
            "start": start,
            "end": end,
            "bounds": bounds,
            "events": sorted(
                result,
                key=lambda e: (
                    e["calendar_date"],
                    (
                        core.dt(e.get("released_at") or e["scheduled_at"]).timestamp()
                        if e.get("released_at") or e.get("scheduled_at")
                        else float("inf")
                    ),
                    e["id"],
                ),
            ),
        }

    def feedback(self, body):
        if (
            not body.get("report_id")
            or not self.store.report(body.get("report_id"))
            or body.get("rating")
            not in [
                "useful",
                "irrelevant",
                "wrong",
            ]
        ):
            raise ValueError("请选择有效报告与评价")
        if (
            not isinstance(body.get("note", ""), str)
            or len(body.get("note", "")) > 2000
        ):
            raise ValueError("反馈过长")
        if body.get("event_id") and body["event_id"] not in {
            e["id"] for e in self.store.report(body["report_id"])["events"]
        }:
            raise ValueError("评价需关联报告中的事件")
        body = dict(body, created_at=core.now())
        self.store.put("feedback:" + core.digest(body), body)
        return {"saved": True}

    def watch(self, body):
        event_id = body.get("event_id")
        text = body.get("text", "")
        status = body.get("status", "open")
        if status not in ["open", "done", "paused"]:
            raise ValueError("观察状态无效")
        if (
            not isinstance(text, str)
            or not 1 <= len(text) <= 600
            or event_id not in self.store.events()
        ):
            raise ValueError("观察项需关联已有事件并包含文字")
        id = body.get("id") or core.digest([event_id, text])
        existing = next((w for w in self.store.watches() if w["id"] == id), None)
        note = body.get("note", (existing or {}).get("note", ""))
        if not isinstance(note, str) or len(note) > 2000:
            raise ValueError("观察笔记需小于 2000 字")
        w = {
            "note": note,
            "id": id,
            "event_id": event_id,
            "text": text,
            "status": status,
            "updated_at": core.now(),
            "created_at": existing["created_at"] if existing else core.now(),
        }
        self.store.save_watch(w)
        return w


def markdown(r):
    def safe(text):
        return (
            str(text)
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace("[", "\\[")
            .replace("]", "\\]")
        )

    out = [
        "# 荔观 MacroLichi · 宏观事件周报",
        f"\n截止：{r['cutoff']} · 至 {r['until']}",
        f"生成：{r['created_at']} · 模式：{r['mode']}",
        f"组合版本：{r['profile_version']} · 规则：{r['rule_version']}",
        "\n## 数据范围与缺口",
    ]
    out.extend("- " + safe(w) for w in r["warnings"])
    out.append("\n## 关注资产快照")
    for a in r["profile"]["assets"]:
        out.append(
            "- "
            + safe(a["name"])
            + " · "
            + safe(a["id"])
            + " · "
            + safe(a["currency"])
            + " · 发行人 "
            + safe(a["issuer"])
            + " · 标签"
            + ("已确认" if a.get("confirmed") else "待核验")
            + "："
            + safe("、".join(a["factors"]))
        )
    fx = r.get("fx")
    if fx:
        out.extend(["\n## 汇率背景", fx["source_url"], safe(fx["note"])])
        for n in [5, 20]:
            rows = fx["series"]
            if len(rows) > n:
                a, b = rows[-1 - n], rows[-1]
                v = core.fx_change(a["value"], b["value"])
                out.append(
                    f"- USD/CNY {n} 个观测间隔：{a['date']} ({a['value']}) → {b['date']} ({b['value']})，变化 {v['change']:+.2%}；人民币{v['cny_direction']}。"
                )
    for e in r["events"]:
        out.extend(
            [
                "\n## " + safe(e["title"]),
                f"\n{e.get('date','时间待定')} · {e['phase']} · {e['fact_status']}",
                "\n- 日程原时间："
                + safe(e.get("scheduled_at") or e.get("date") or "待定"),
                "- 时间精度：" + safe(e.get("precision")),
                "- 公布时间：" + safe(e.get("released_at") or "未提供"),
                "- 资料可得时间：" + safe(e["known_at"]),
                "- 统计期 / 口径："
                + safe(e.get("reference"))
                + " / "
                + safe(e.get("basis") or "未提供"),
                "- 实际值："
                + safe(e.get("actual") if e.get("actual") is not None else "未提供")
                + " "
                + safe(e.get("unit") or ""),
                "- 预期快照："
                + safe(json.dumps(e.get("forecast"), ensure_ascii=False)),
                "- 实际与预期差："
                + safe(
                    e.get("surprise") if e.get("surprise") is not None else "不可计算"
                ),
                "\n事实摘录：" + safe(e["quote"]),
                "\n来源：" + e["source_url"],
                "\n解读（"
                + safe(e["analysis_status"])
                + "）："
                + safe(e["analysis"]["summary"]),
            ]
        )
        for source in e.get("conflicting_sources", []):
            out.extend(["\n冲突来源：" + source["source_url"], safe(source["quote"])])
        for p in e["analysis"]["paths"]:
            out.extend(
                [
                    "\n- 关联证券：" + safe("、".join(p["asset_ids"])),
                    "- 路径：" + safe(p["mechanism"]),
                    "- 相反条件：" + safe(p["counter"]),
                ]
            )
        out.append("\n观察：")
        out.extend("- " + safe(w) for w in e["analysis"]["watch"])
        out.append("\n公布后市场观察：")
        for m in e["market_responses"]:
            out.append(
                f"- {safe(m['asset_id'])}：{m['from']} → {m['to']}，{m['change']:+.2%}（{m['adjustment']}）。{safe(m['note'])} 来源：{m.get('source_url','见本地快照')}"
            )
        if not e["market_responses"]:
            out.append("- 等待截止时刻前可得、口径一致的事件前后收盘价。")
        out.append("\n事件版本：")
        for v in e["versions"]:
            out.append(
                "- "
                + safe(v["version"])
                + " · "
                + safe(v["known_at"])
                + " · "
                + safe(v["fact_status"])
            )
    out.append("\n## 保存时的观察任务")
    out.append('\n## 房产观察快照')
    h=r.get('housing')
    if not h:
        out.append('该快照尚未包含房产模块。')
    else:
        out.append('统计期：'+safe(h.get('month') or '尚无可得公报')+'；'+safe(h['note']))
        for f in h['facts']:
            out.append(f"- {safe(f['city'])} · {housing.TYPES[f['market']]}：环比 {housing.change_text(f['mom'])}，同比 {housing.change_text(f['yoy'])}。")
        if h.get('release'):
            out.append('来源：'+h['release']['source_url']+'；本机可得：'+h['release']['known_at'])
        for d in h['documents']:
            out.append('- '+safe(d['title'])+' · '+d['source_url'])
        out.append('个人房产估值、贷款余额与别名未包含在此导出中。')
    out.extend(
        "- " + safe(w["text"]) + " · " + w["status"] + " · " + safe(w.get("note", ""))
        for w in r["watches"]
    )
    out.append("\n## 数据源读取记录")
    for s in r["sources"]:
        out.append(
            "- "
            + safe(s["name"])
            + " · "
            + safe(s["status"])
            + " · "
            + safe(s["checked_at"])
            + " · "
            + safe(s["detail"])
        )
    out.append("\n## 运行记录\n" + safe(json.dumps(r["run"], ensure_ascii=False)))
    return "\n".join(out) + "\n"
