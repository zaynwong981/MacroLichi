import copy
import csv
import io
import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from . import core, demo, llm, sources, governance, portfolio, housing, feed, housing_archive, housing_prices, reading, refresh, official
from .sample import SEED
from .store import Store
from .investment import Desk
from . import broadcast, channels, corpus


class Service:
    def __init__(self, root):
        self.store = Store(root)
        self.investment = Desk(self)
        # Migrate only current preferences; historical reports retain their provenance.
        settings = self.settings()
        if self.store.get("settings") != settings:
            self.store.put("settings", settings)
        if not self.store.get("provider_choice_v070"):
            self.store.put("provider_choice_v070", True)
        self.lock = threading.Lock()
        self.job_lock = threading.Lock()
        self.job = {"status": "idle", "message": ""}
        if self.store.get("profile") is None:
            self.store.seed_profile(dict(portfolio.baseline(), selection_mode="general"))
        if not self.store.event_count():
            self.store.upsert_events(governance.normalize_events(self.store, SEED))
        elif self.store.get("demo_mode"):
            # Older offline workspaces saved events without a catalog index.
            with self.store.connect() as db:
                rows = db.execute("SELECT body FROM events WHERE id LIKE 'synthetic-%' "
                                  "AND id NOT IN (SELECT event_id FROM event_records)").fetchall()
            if rows:
                import json
                governance.normalize_events(self.store, [json.loads(r["body"]) for r in rows])
        current = self.store.report()
        if not current:
            self.build(demo.CUTOFF, False, True)
        elif (current.get("rule_version") != core.RULE_VERSION or
              current.get("profile_version") != core.digest(portfolio.effective(self.store.get("profile")))):
            # Recover split saves from older clients at their original evidence cutoff.
            recovered = self.build(current["cutoff"], False, "历史" in current["mode"],
                                   persist=False, housing_profile=housing.profile(self.store))
            self.store.save_report(recovered)

    @staticmethod
    def display_report(report):
        if not report:
            return report
        events = [governance.display_event(e) for e in report["events"] if not governance.is_excluded(e)]
        if len(events) == len(report["events"]):
            feed.explain_order(events)
        return {**report, "events": events}

    def state(self):
        demo_mode = self.store.get("demo_mode")
        profile, report, history = self.store.workspace()
        assets = portfolio.selected(profile)
        token = not demo_mode and bool(sources.secret("TUSHARE_TOKEN"))
        contact = not demo_mode and official.valid_contact(sources.secret("SEC_CONTACT"))
        try:
            edition = None if demo_mode else broadcast.inventory(self.store.path.parent)
        except (sqlite3.DatabaseError, corpus.ArchiveError):
            edition = {"error": "联播整理索引暂不可用"}
        return {
            "profile": profile,
            "report": self.display_report(report),
            "history": history,
            "watches": self.store.watches(),
            "feedback": self.store.feedbacks(),
            "sources": self.store.get("source_status", []),
            "free_sources": os.environ.get("MACROLICHI_FREE_SOURCES") == "1",
            "source_options": channels.options(self.store, token, contact, assets),
            "broadcast": edition,
            "us_symbols": len(official.symbols(assets)),
            "official": [] if demo_mode else official.recent(self.store, assets, core.dt(core.now())),
            "fx": self.store.get("fx"),
            "credentials": {
                "openai": not demo_mode and bool(sources.secret("OPENAI_API_KEY")),
                "deepseek": not demo_mode and bool(sources.secret("DEEPSEEK_API_KEY")),
                "tushare": token,
                "sec": contact,
            },
            "job": dict(self.job),
            "auto_refresh": self.store.get("auto_refresh", True) and not bool(demo_mode),
            "version": core.VERSION,
            "demo_mode": demo_mode,
            "settings": self.settings(),
            "china_listings": sorted(portfolio.CHINA_LISTINGS),
            "models": {name: c["model"] for name, c in llm.PROVIDERS.items()},
            "event_version_count": self.store.event_count(),
        }

    def remember_snapshot(self, key, value, when):
        self.store.record_observation(key, value, when)

    def asof_snapshot(self, key, cutoff, default=None):
        return self.store.observation_at(key, cutoff, default)

    def settings(self):
        """Normalize legacy model selections without changing reading preferences."""
        saved = self.store.get("settings") or {}
        provider = saved.get("llm_provider") if self.store.get("provider_choice_v070") else None
        return {"calendar_view": saved.get("calendar_view", "week"), "glossary": saved.get("glossary", True),
                "llm_provider": provider if provider in llm.PROVIDERS else llm.DEFAULT_PROVIDER}

    def llm_provider(self):
        return self.settings()["llm_provider"]

    def build(self, cutoff, use_llm=True, replay=False, profile=None, persist=True, housing_profile=None, provider=None):
        cutoff = core.dt(cutoff)
        # Explicit inputs are what-if snapshots. Only save_profile/save_housing
        # can publish them together with the matching user configuration.
        activate = profile is None and housing_profile is None
        profile = portfolio.effective(profile if profile is not None else self.store.get("profile"))
        unique, candidate_stats = reading.ranked(self.store, profile, cutoff)
        selected = []
        price_cache = {}
        for e in unique:
            if len(selected) == 10:
                break
            if e.get("corpus"):
                reading.expand(self.store.path.parent, e)
            if e.get("broadcast"):
                try:
                    cleaned = broadcast.detail(self.store.path.parent, e["broadcast"])
                except (corpus.ArchiveError, sqlite3.DatabaseError, ValueError):
                    if broadcast.LABEL not in candidate_stats["unavailable"]:
                        candidate_stats["unavailable"].append(broadcast.LABEL)
                    continue  # An unreadable story cannot block all other sources.
                e["quote"] = cleaned["content"][:12000]
                e["broadcast_truncated"] = len(cleaned["content"]) > 12000
                e["versions"][0]["quote"] = e["quote"]
            selected.append(e)
            for a in e['matches']:
                if a['id'] not in price_cache:
                    price_cache[a['id']] = self.store.prices(a['id'], cutoff)
                response = core.market_response(price_cache[a['id']], e, cutoff)
                if response:
                    e['market_responses'].append(dict(response, asset_id=a['id']))
        statuses = [
            s
            for s in self.asof_snapshot("source_status", cutoff, [])
            if core.dt(s["checked_at"]) <= cutoff
        ]
        fx = self.asof_snapshot("fx", cutoff)
        if fx and core.dt(fx["fetched_at"]) > cutoff:
            fx = None
        provider = provider or self.llm_provider()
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
                "llm": (provider, llm.provider_config(provider)["model"]) if use_llm else False,
                "rules": core.RULE_VERSION,
                "housing": housing_snapshot,
            }
        )
        prior = self.store.report(key)
        if prior:
            if persist:
                self.store.save_report(prior, activate=activate)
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
                e["analysis"] = analyses.get(e["id"]) or feed.observation(e)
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
        pending = [s for s in statuses if s.get("pending_close")]
        if pending:
            warnings.append(f"{len(pending)} 只证券的来源尚未提供最近收盘价，保留有效观测。日期见数据启动台。")
        if any(s.get("alternate") for s in statuses):
            warnings.append("BLS 主日历暂不可读，美国就业和 CPI 日程取自纽约联储。仅包含已列明的月份与时刻。")
        if candidate_stats.get("unavailable"):
            warnings.append("本次无法读取语料索引：" + "、".join(candidate_stats["unavailable"]))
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
            "reading": candidate_stats,
            "warnings": warnings,
            "sources": statuses,
            "fx": fx,
            "selection_note": "按资产关联、重要性、来源、时效和主题排序，合并转载并减少重复话题",
            "run": run,
            "rule_version": core.RULE_VERSION,
            "watches": self.store.watches(),
            "housing": housing_snapshot,
        }
        if persist:
            return self.store.save_report(report, activate=activate)
        return report

    def start(self, request):
        """Visible-page checks, explicit refresh and historical replay have distinct effects."""
        automatic = request.get("automatic") is True
        historical = request.get("cutoff")
        if self.store.get("demo_mode") and not historical:
            return {"status": "idle", "message": "合成演示不连接真实数据源"}
        if automatic and not self.store.get("auto_refresh", True):
            return {"status": "idle", "message": ""}
        if historical and (not isinstance(historical, str) or core.dt(historical) > core.dt(core.now())):
            raise ValueError("不能生成未来时刻的已知事实报告")
        if not self.job_lock.acquire(blocking=False):
            if automatic:
                return dict(self.job)
            raise ValueError("已有更新任务正在运行")
        try:
            assets = portfolio.selected(self.store.get("profile"))
            planned = [] if historical else refresh.due(
                self.store, assets, core.dt(core.now()), force=request.get("force") is True and not automatic)
            if automatic and not planned:
                self.job_lock.release()
                return {"status": "idle", "message": ""}
            provider = self.llm_provider()
        except Exception:
            self.job_lock.release()
            raise
        use_llm = not (automatic or historical or self.store.get("demo_mode")) and request.get("use_llm", True) is True
        kind = "replay" if historical else "automatic" if automatic else "generate" if use_llm else "refresh"
        self.job = {"status": "running", "kind": kind, "started_at": core.now(),
                    "message": "读取本地历史资料" if historical else "正在检查资讯和数据" if planned else "正在读取本地资料"}

        def worker():
            start = time.monotonic()
            try:
                results = []
                if planned:
                    statuses, fx, results = refresh.collect(
                        self.store, assets, planned, lambda msg: self.job.update(message=msg))
                    self.remember_snapshot("source_status", statuses, core.now())
                    if fx:
                        self.remember_snapshot("fx", fx, fx["fetched_at"])
                failures = sum(s["status"] == "error" for s in results)
                added = sum(s["count"] for s in results if s["name"] in refresh.INFORMATION
                            or s["name"] in official.CHANNELS or s["name"] == broadcast.CHANNEL)
                self.job.update(checked=len(results), errors=failures, added=added)
                if results and failures == len(results) and not use_llm:
                    self.job.update(status="error", message="来源暂时不可用，保留上次内容。可到数据启动台查看详情。")
                    return
                self.job.update(message=llm.PROVIDERS[provider]["label"] + " 正在生成解读"
                                if use_llm else "按最新关注组合整理事件")
                # Reading from slow providers must not lock the user's portfolio editor.
                with self.lock:
                    at = historical or (self.store.report()["cutoff"] if self.store.get("demo_mode") else core.now())
                    report = self.build(at, use_llm, bool(historical or self.store.get("demo_mode")),
                                        persist=False, provider=provider)
                    previous = self.store.report()
                    if not historical and previous and previous["events"] and not report["events"] and failures:
                        self.job.update(status="error", message="部分来源未更新，暂时保留上次有内容的报告。")
                        return
                    if automatic and refresh.unchanged(previous, report, results):
                        self.job.update(status="done", message="已检查，当前阅读内容没有变化",
                                        report_id=previous["id"], unchanged=True,
                                        elapsed=round(time.monotonic() - start, 1))
                        return
                    self.store.save_report(report, activate=not historical, automatic=automatic)
                if historical:
                    message = "历史回放已保存"
                elif use_llm:
                    message = "AI 周报已保存" if report["run"].get("validated_events") else "未取得模型解读，已保存本地分析"
                else:
                    message = f"新增 {added} 条资讯，已按组合重排" if added else "已核对最新数据，暂无新增资讯"
                    if not results:
                        message = "已按本机资料重排，当前没有可检查的来源"
                if failures:
                    message += f" · {failures} 路未更新"
                self.job.update(status="done", message=message, report_id=report["id"],
                                elapsed=round(time.monotonic() - start, 1))
            except Exception as exc:
                self.job.update(status="error", message=str(exc) if isinstance(exc, (ValueError, sources.SourceError))
                                else "更新失败，保留已有内容。" + type(exc).__name__)
            finally:
                self.job_lock.release()

        threading.Thread(target=worker, daemon=True).start()
        return dict(self.job)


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
        if typ == "events" and any(isinstance(r, dict) and governance.is_excluded(r) for r in rows):
            raise ValueError("此来源仅可独立归档，不能导入工作台")
        capture = governance.Capture(self.store)
        capture.raw("人工导入", "local://manual-import", None, json.dumps(body, ensure_ascii=False))
        try:
            if typ == "events":
                validated = [core.sanitize_event(e) for e in rows]
                if any(core.dt(e["known_at"]) > core.dt(core.now()) for e in validated):
                    raise ValueError("资料可得时间不能在未来")
                for e in validated:
                    if e["id"].startswith(("us-fed-", "us-sec-", "tv-story-")):
                        raise ValueError("此编号保留给官方数据源，请更换导入编号")
                    for field in ("corpus", "repo_changes", "_matches", "_facts", "lpr_check",
                                  "sec_tickers", "issuer_cik", "accepted_at", "fed_statement", "broadcast"):
                        e.pop(field, None)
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
        body.pop('refresh_report', None)  # Legacy clients may omit or disable this flag.
        include_report = body.pop('include_report', False)
        if not isinstance(body.get('assets'),list) or (not body['assets'] and body.get('selection_mode') not in ['cash','general']):
            raise ValueError('请保留关注池，至少选择一只证券')
        # Only explicit deletions change the universe. Older clients send partial lists.
        removed = body.pop('removed_ids', [])
        if not isinstance(removed, list) or any(not isinstance(i, str) for i in removed):
            raise ValueError('删除证券列表无效')
        incoming = {a.get('id') for a in body['assets'] if isinstance(a,dict)}
        body['assets'].extend(copy.deepcopy(a) for a in self.store.get('profile')['assets'] if a['id'] not in incoming and a['id'] not in removed)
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
        current = self.store.report()
        offline = self.store.get("demo_mode") == demo.MARKER
        historical = bool(current and "历史" in current["mode"])
        cutoff = demo.CUTOFF if offline else (current["cutoff"] if historical else core.now())
        report = self.build(cutoff, use_llm=False, replay=offline or historical, profile=profile,
                            persist=False, housing_profile=housing.profile(self.store))
        report = self.store.save_report(report, profile=profile)
        if include_report:
            return {"profile": profile, "report": self.display_report(report)}
        return profile

    def save_settings(self, body):
        if not isinstance(body, dict) or not set(body) <= {
            "calendar_view",
            "glossary",
            "llm_provider", "auto_refresh",
        }:
            raise ValueError("设置无效，请选择日、周或月视图")
        # Older clients may submit reading preferences without the provider.
        merged = self.settings()
        merged.update(body)
        auto = merged.pop("auto_refresh", self.store.get("auto_refresh", True))
        if type(auto) is not bool:
            raise ValueError("更新偏好无效")
        if merged.get("llm_provider") not in llm.PROVIDERS:
            raise ValueError("请选择 OpenAI 或 DeepSeek 模型服务")
        if (
            merged.get("calendar_view") not in ["day", "week", "month"]
            or type(merged.get("glossary")) is not bool
        ):
            raise ValueError("设置无效，请选择日、周或月视图")
        self.store.put("settings", merged)
        self.store.put("auto_refresh", auto)
        return merged

    def save_sources(self, body):
        with self.lock:
            preferences = channels.validate(body, self.store)
            self.store.put("source_preferences", preferences)
        return preferences

    def housing_overview(self, city='深圳', market='second', area='all'):
        result=housing.overview(self.store,city,market,area)
        result['sample_prices'] = housing_prices.history(self.store, city, market) if area == 'all' else []
        if area == 'all':
            archive = housing_archive.overview(self.store, city, market)
            early = [dict(row, community=True, source_url=archive['source_url'], known_at=archive['known_at'])
                     for row in archive['history'] if row['month'] < '2011-01']
            result['history'] = early + result['history']
        result['totals']=housing.asset_totals(self.store,financial=portfolio.effective(self.store.get('profile')))
        return result

    def save_housing(self, body):
        if not self.lock.acquire(blocking=False):
            raise ValueError('已有更新任务，请完成后再保存；房产草稿仍保留')
        try:
            conf=housing.validate_profile(body)
            offline = self.store.get("demo_mode") == demo.MARKER
            report = self.build(demo.CUTOFF if offline else core.now(), False,
                                replay=offline, persist=False, housing_profile=conf)
            report = self.store.save_report(report, housing_profile=conf)
            return {'profile':conf,'report':self.display_report(report)}
        finally:
            self.lock.release()

    def collect_housing(self, body):
        if self.store.get("demo_mode"):
            raise ValueError("合成演示不连接真实数据源")
        selected = channels.preferences(self.store)
        kinds = {kind for name, kind in channels.DOCS.items() if selected[name]}
        if not kinds and not selected[channels.HOUSE]:
            raise ValueError("房价与贷款来源已关闭，请在「设置与数据 → 数据来源」启用")
        if not self.job_lock.acquire(blocking=False):
            raise ValueError("已有更新任务正在运行")
        if not self.lock.acquire(blocking=False):
            self.job_lock.release()
            raise ValueError("请等待组合保存完成")
        self.job={'status':'running','kind':'housing','message':'连接官方房产来源','started_at':core.now()}
        def worker():
            try:
                from .housing_collect import collect, collect_documents
                result=(collect(self.store,lambda m:self.job.update(message=m),refresh=body.get('refresh',False) is True)
                        if selected[channels.HOUSE] else {})
                documents_result=collect_documents(self.store,kinds) if kinds else {}
                r=self.build(core.now(),False)
                note = f"70 城缺 {len(result['missing'])} 个月" if result else "70 城采集已关闭"
                self.job.update(status='done',message=f"{note}，{len(result.get('errors',[]))+len(documents_result.get('errors',[]))} 项未更新，本地周报已保存",report_id=r['id'])
            except Exception as e:
                self.job.update(status='error',message='房产采集未完成，已有基线保留：'+(str(e) if isinstance(e,(ValueError,sources.SourceError)) else type(e).__name__))
            finally:
                self.lock.release()
                self.job_lock.release()
        threading.Thread(target=worker,daemon=True).start()
        return dict(self.job)

    def read_event(self, report, event_id, day=""):
        """Resolve a reader selection inside the saved snapshot, without a free-form URL."""
        if not isinstance(event_id, str) or not event_id or len(event_id) > 150:
            raise ValueError("事件参数无效")
        event = next((e for e in report["events"] if e["id"] == event_id), None)
        if event and event.get("kind") == "housing":
            return None  # Only typed calendar facts can establish a housing publication.
        if event is None and day:
            entries = self.calendar(report["id"], day, day, only=event_id)["events"]
            return next((e for e in entries if e["id"] == event_id), None)
        return event

    def calendar(self, report_id, start, end, *, only=None):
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
        calendars = self.store.events(cutoff=cutoff, calendar=True, event_id=only)
        statements = {v["date"] for versions in calendars.values() for v in versions
                      if v.get("fed_statement") and core.dt(v["known_at"]) <= cutoff
                      and core.dt(v["released_at"]) <= cutoff}
        for event_id, e in featured.items():
            if (not only or only == event_id) and (e.get("kind") == "news" or e.get("corpus")):
                calendars[event_id] = [e]
        for id, versions in calendars.items():
            usable = sorted(
                [e for e in versions if core.dt(e["known_at"]) <= cutoff],
                key=lambda e: core.dt(e["known_at"]),
            )
            if not usable:
                continue
            facts = [e for e in usable if e.get("actual") is not None]
            e = copy.deepcopy(featured.get(id) or (facts or usable)[-1])
            if governance.is_excluded(e) or e.get("kind") == "housing":
                continue
            # Keep raw news as research input, not as a calendar entry. Featured
            # news is still available alongside official schedules and policies.
            if e.get("kind") == "news" and id not in featured:
                continue
            if e.get("sec_tickers") and not feed.associations(e, r["profile"]["assets"]):
                continue
            stamp = e.get("released_at") or e.get("accepted_at") or e.get("scheduled_at")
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
                if e.get("sec_tickers"):
                    matches = feed.associations(e, r["profile"]["assets"])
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
            if id.startswith("fed-fomc-") and e.get("date") in statements and e.get("phase") == "等待数据":
                e["phase"] = "已有声明"
            result.append(governance.display_event(e))
        # Housing publications have one event per month and never consume the
        # seven equity interpretation slots or include personal loan amounts.
        if r.get('housing') and (not only or only.startswith("housing-")):
            releases = []
            for publication in housing.release_rows(self.store, r["cutoff"]):
                if only and only != "housing-" + publication["month"]:
                    continue
                day = publication["published_at"][:10]
                bounds["first"] = min(bounds["first"] or day, day)
                bounds["last"] = max(bounds["last"] or day, day)
                if start <= day <= end:
                    releases.append(publication)
            entries = housing.calendar_events(self.store, r["cutoff"], r["housing"]["profile"]["cities"],
                                              releases=releases)
            result.extend(governance.display_event(e) for e in entries)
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
                        core.dt(e.get("released_at") or e.get("accepted_at") or e["scheduled_at"]).timestamp()
                        if e.get("released_at") or e.get("accepted_at") or e.get("scheduled_at")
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
                "known",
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
            or not isinstance(event_id, str)
            or not (self.store.events(event_id=event_id) or any(
                e["id"] == event_id for e in (self.store.report() or {}).get("events", [])))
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
                ("- EDGAR 受理时间：" + safe(e["accepted_at"]) if e.get("accepted_at")
                 else "- 公布时间：" + safe(e.get("released_at") or "未提供")),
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
        if e.get("also_reported_by"):
            out.append("- 同题报道 · " + safe("、".join(e["also_reported_by"])))
        if e.get("lpr_check"):
            proof = e["lpr_check"]
            out.append("- 两档报价与中国货币网一致 · " + safe(proof["quote"]) +
                       " · 本机取得 " + safe(proof["known_at"]) + " · " + proof["source_url"])
        for comparison in e.get("repo_changes", []):
            out.append(f"- {comparison['term']}逆回购{comparison['basis']} · "
                       f"{comparison['prior_rate']}% → {comparison['rate']}%（{comparison['bp']:+g} 个基点）"
                       f" · {comparison['prior_date']} 对照公告 {comparison['prior_url']}")
        if e.get("ranking", {}).get("why"):
            out.extend(["推荐依据 · " + safe(e["ranking"]["why"]), safe(e["ranking"]["path"])])
        if e.get("analysis", {}).get("counter"):
            out.append("- 相反条件 · " + safe(e["analysis"]["counter"]))
        for source in e.get("conflicting_sources", []):
            out.extend(["\n冲突来源 · " + safe(source["source_name"]) + " · " + source["source_url"],
                        safe(source["quote"])])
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
