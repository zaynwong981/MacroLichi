"use strict";
const $ = (s) => document.querySelector(s),
  esc = (v) =>
    String(v ?? "").replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
const names = {
  housing: "房产观察",
  catalog: "数据启动台",
  sources: "数据来源",
  report: "研究工作台",
  assets: "我的资产",
  settings: "设置与数据",
  history: "历史与复盘",
};
let state,
  report,
  view = Object.hasOwn(names,location.hash.slice(1)) ? location.hash.slice(1) : "report",
  draft,
  selectedEvent,
  timer,
  toastTimer;
const expandedAssets = new WeakSet(), newAssets = new WeakSet();
// Editing a new ticker must not toggle a saved card with the same temporary code.
const checkedAssets = new WeakMap();
let expandedCalendar = null;
let homeSection = "feed";
function sectionNav() {
  const area = {housing:"assets",catalog:"settings",sources:"settings"}[view] || view;
  const tabs = {assets:[["assets","证券与现金"],["housing","房产观察"]],
    settings:[["settings","系统设置"],["sources","数据来源"],["catalog","数据启动台"]]}[area];
  if (!tabs) return "";
  return `<nav class="section-nav" aria-label="${names[area]}分区">${tabs.map(([id,name])=>
    `<button data-view="${id}" ${view===id?'aria-current="page"':""}>${name}</button>`).join("")}</nav>`;
}
function homeNav() {
  return `<div class="section-nav home-nav" role="group" aria-label="工作台资料">
    ${[["feed","相关资讯"],...(!state.demo_mode && !historyPinned && report.id === state.report.id ? [["official","来源动态"]] : []),["calendar","事件日历"],["portfolio","资产与汇率"]].map(([id,name])=>
      `<button data-section="${id}" aria-pressed="${homeSection===id}">${name}</button>`).join("")}
    <a class="algorithm-link" href="/guide.html#ranking" target="_blank" rel="noopener">排序规则 ${UI.icon("right")}</a></div>`;
}
let savingAssets = false, showAllPriorities = false, assetQuery = '', onlySelected = false, pollFailures = 0;
function shortSummary(text) {
  const chars=Array.from(String(text||'').replace(/\s+/g,' ').trim());
  return chars.length<=80?chars.join(''):chars.slice(0,79).join('')+'…';
}
const date = Display.date;
let calendarMode,
  calendarAnchor,
  calendarSelection,
  calendarReportId,
  calendarKey,
  calendarData,
  calendarError,
  calendarLoading;
const changeText = (delta, label) => `<span class="${Display.changeClass(delta)}">${esc(label)}</span>`;
const pct = (v) => (v >= 0 ? "+" : "") + (v * 100).toFixed(2) + "%";
const tags = (a) =>
  `<div class="tagrow">${a.map((x) => `<span class="tag">${esc(x)}</span>`).join("")}</div>`;
const pill = (s, c = "") => `<span class="pill ${{"已公布":"phase-published", "等待数据":"phase-waiting", "待公布":"phase-upcoming"}[s] || c}">${esc(s)}</span>`;
const link = (url, label) =>
  /^https?:\/\/example\.(?:com|org|net)\//.test(url) ? '<span class="small muted">合成示例</span>' :
  `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" class="inline-link">${esc(label)} ↗</a>`;
function toast(msg) {
  $("#toast").textContent = msg;
  $("#toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("#toast").classList.remove("show"), 4500);
}
async function api(path, body) {
  return Net.json('/api/' + path, body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Macro-Token': state.csrf},
    body: JSON.stringify(body)
  });
}

let stateRequest = 0;
async function refresh(reset = true) {
  const request = ++stateRequest;
  const latest = await api("state");
  if (request !== stateRequest) return state;
  state = latest;
  // Settings, feedback and imports can reveal a job started in another tab.
  if (state.job.status === "running") watchJob(0);
  if (reset) report = state.report;
  if (!calendarMode) calendarMode = state.settings?.calendar_view || "week";
  return state;
}
function head(title, sub, actions = "") {
  return `<div class="pagehead"><div><h1>${title}</h1><div class="muted small">${sub}</div></div><div class="actions">${actions}</div></div>`;
}
function generateButton() {
  const busy = state.job.status === 'running';
  if (historyPinned || report?.id !== state.report?.id) return `<a class="button" href="/api/export?id=${esc(report.id)}">导出 Markdown</a><button class="primary" data-view="report">回到最新内容</button>`;
  return `<details class="report-actions"><summary>本期周报 ${UI.icon("down")}</summary>
    <div><a class="button" href="/api/export?id=${esc(report.id)}">导出 Markdown</a>
    ${state.demo_mode ? "" : `<button data-action="generate" title="调用所选模型解读本期事件，可能计费" ${busy ? 'disabled' : ''}>生成 AI 周报</button>`}</div></details>
    ${state.demo_mode ? "" : `<button class="primary" data-action="refresh-data" ${busy ? 'disabled' : ''}>${busy ? '正在更新…' : '更新资讯'}</button>`}`;
}
function resetCalendar() {
  showAllPriorities = false;
  expandedCalendar = null;
  calendarAnchor = Display.dayKey(report.cutoff);
  calendarSelection = null;
  calendarReportId = report.id;
  calendarLoading = false;
  calendarKey = null;
  calendarData = null;
  calendarError = null;
}
function calendarDays() {
  return Display.range(calendarAnchor, calendarMode);
}
function calendarEvents() {
  return calendarData?.events || [];
}
async function loadCalendar() {
  const days = calendarDays();
  const key = [report.id, days[0], days.at(-1)].join("|");
  if (calendarKey === key) return;
  calendarKey = key;
  calendarLoading = true;
  calendarError = null;
  calendarData = null;
  const query = new URLSearchParams({
    report_id: report.id,
    start: days[0],
    end: days.at(-1),
  });
  try {
    const data = await api("calendar?" + query);
    if (calendarKey !== key) return;
    calendarData = data;
  } catch (e) {
    if (calendarKey !== key) return;
    calendarError = e.message;
  }
  if (calendarKey === key) {
    calendarLoading = false;
    paintCalendar();
  }
}
function paintCalendar() {
  if (view === "report") {
    const panel=$('[data-section-panel="calendar"]');
    if (!panel) return;
    const focus=document.activeElement;
    const data=panel.contains(focus) ? JSON.stringify(focus.dataset) : null;
    panel.innerHTML=calendarView()+diary();
    present(panel);
    UI.enhanceSelects(panel);
    if(data && !panel.hidden && !$("dialog[open]")) {
      [...panel.querySelectorAll("button,input")].find(b=>b.id===focus.id && JSON.stringify(b.dataset)===data)?.focus({preventScroll:true});
    }
  }
}
function updateCalendar() {
  // Show the busy state before the first lazy fetch completes. A slow
  // database must not briefly show an empty day as a finished result.
  void loadCalendar();
  paintCalendar();
}
function calendarView() {
  const days = calendarDays(),
    today = Display.dayKey(new Date()),
    events = calendarEvents();
  const label =
    calendarMode === "month"
      ? calendarAnchor.slice(0, 7).replace("-", "/") + "/01 — " + Display.shiftDay(Display.shiftMonth(calendarAnchor.slice(0, 7) + "-01", 1), -1).replaceAll("-", "/")
      : days[0].replaceAll("-", "/") +
        (days.length > 1 ? " — " + days.at(-1).replaceAll("-", "/") : "");
  return `<section class="calendar panel" aria-label="宏观事件日历"><div class="calendar-toolbar"><div><h2>宏观事件日历</h2><p class="small muted">${esc(label)}</p></div><div class="calendar-controls"><label class="date-jump">跳转日期<input type="date" id="calendar-jump" value="${calendarAnchor}"></label><div class="segmented" role="group" aria-label="日历视图">${[
    ["day", "日"],
    ["week", "周"],
    ["month", "月"],
  ]
    .map(
      ([v, n]) =>
        `<button data-calendar-mode="${v}" aria-pressed="${calendarMode === v}">${n}</button>`,
    )
    .join(
      "",
    )}</div><div class="actions"><button data-calendar-bound="first" aria-label="最早记录日" title="最早记录日" ${!calendarData?.bounds?.first ? "disabled" : ""}>${UI.icon("first")}</button><button data-calendar-step="-1" aria-label="上一${{ day: "天", week: "周", month: "月" }[calendarMode]}" title="上一${{ day: "天", week: "周", month: "月" }[calendarMode]}">${UI.icon("left")}</button><button data-action="calendar-today">今天</button><button data-calendar-step="1" aria-label="下一${{ day: "天", week: "周", month: "月" }[calendarMode]}" title="下一${{ day: "天", week: "周", month: "月" }[calendarMode]}">${UI.icon("right")}</button><button data-calendar-bound="last" aria-label="最晚记录日" title="最晚记录日" ${!calendarData?.bounds?.last ? "disabled" : ""}>${UI.icon("last")}</button></div></div></div>
    <div class="calendar-grid ${calendarMode}">${calendarMode !== "day" ? ["一", "二", "三", "四", "五", "六", "日"].map((x) => `<div class="weekday">周${x}</div>`).join("") : ""}${days
      .map((key) => {
        const rows = events.filter((e) => Display.onDay(e, key))
          .sort((a,b) => Number(a.kind==='news') - Number(b.kind==='news'));
        const previews = rows.slice(0, calendarMode === "month" ? 1 : 2)
          .map(e => Display.normalize(e.calendar_summary || e.title));
        const preview = previews.length ? "。" + esc(previews.join("。")) : "";
        return `<button class="calendar-cell ${key === today ? "today" : ""} ${calendarMode === "month" && key.slice(0, 7) !== calendarAnchor.slice(0, 7) ? "outside" : ""}" data-calendar-day="${key}" aria-pressed="${calendarSelection === key}" ${key === today ? 'aria-current="date"' : ""} aria-label="${key.replaceAll("-", "/")}，${calendarLoading ? "正在读取" : rows.length + " 个已保存事件" + preview}" ${calendarLoading || calendarError ? "disabled" : ""}><span class="day-number">${calendarMode === "day" ? key.replaceAll("-", "/") : Number(key.slice(8))}${key === today ? "<small>今天</small>" : ""}</span><span class="day-count">${calendarLoading ? "…" : rows.length ? rows.length + " 项" : "—"}</span><span class="day-preview">${previews
          .map(text => `<span title="${esc(text)}">${esc(text)}</span>`)
          .join("")}</span></button>`;
      })
      .join(
        "",
      )}</div><div class="calendar-caption"><span>${calendarError ? esc(calendarError) + ' <button class="textbutton" data-action="calendar-retry">重新读取</button>' : calendarLoading ? "正在读取已保存日程…" : "点击日期查看当日日程和入选资讯"}</span><span>北京时间 · 仅标日期的美国日程沿用当地日期</span></div></section>`;
}
function eventRows(events) {
  return events.map((e) => {
    const time = e.released_at || e.accepted_at || e.scheduled_at;
    const day = (Display.eventDay(e) || "待定").replaceAll("-", "/");
    const period = e.start_date && !time && e.start_date!==e.date
      ? e.start_date.slice(5).replace('-', '/') + " – " + day.slice(5) : day;
    return `<article class="eventrow">
      <div class="eventdate">${esc(period)}<small>${time ? esc(date(time).slice(11,16)) : e.country==='US'?'美国当地日期':'时刻未确认'}</small></div>
      <div><h3>${esc(e.title)}</h3><p>${esc([e.display_phase || e.phase,e.source_name].filter(Boolean).join(' · '))}</p></div>
      <button class="textbutton" data-event="${esc(e.id)}">查看详情 ${UI.icon("right")}</button>
    </article>`;
  }).join("");
}
function diaryKey() {
  return [calendarReportId, calendarMode, calendarAnchor, calendarSelection].join('|');
}
function diary() {
  const selected = calendarSelection || (calendarMode==='day' ? calendarAnchor : null);
  // Already ranked news is available on its own day, not listed twice by default.
  const rows = calendarEvents().filter((e) => selected ? Display.onDay(e, selected) : e.kind!=='news');
  const expanded = expandedCalendar===diaryKey();
  const visible = expanded ? rows : rows.slice(0,5);
  const heading = selected ? selected.replaceAll('-', '/') + ' 的事件' : '日程与公告';
  const status = calendarLoading ? '正在读取日程…' : calendarError ? '读取失败，请在日历下方重试。'
    : !rows.length ? (selected ? '这一天暂无已保存事件。' : '当前范围暂无已保存的日程和公告。') : '';
  return `<section id="day-events" tabindex="-1">
    <div class="sectionhead"><h2>${esc(heading)}</h2>
      <div class="actions"><span class="small muted">${calendarLoading ? '读取中' : rows.length+' 项'}</span>
      ${calendarSelection && calendarMode!=='day' ? '<button class="textbutton" data-action="calendar-clear">查看当前范围</button>' : ''}</div>
    </div>
    <div class="panel">${status ? `<p class="empty-text">${esc(status)}</p>` : eventRows(visible)}
    ${rows.length>5 ? `<button class="textbutton feed-more" data-action="toggle-diary" aria-expanded="${expanded}">${expanded?'收起':'查看其余 '+(rows.length-5)+' 项'} ${UI.icon(expanded?'up':'down')}</button>` : ''}</div>
  </section>`;
}
function conciseTime(s) {
  if (!s) return '待确认';
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s.slice(5).replace('-', '/') + ' · 时刻待定';
  return date(s).slice(5, 16).replace('-', ' ');
}
function readingLabel(r) {
  return ({all:'全部资产',A:'A 股组合',HK:'港股组合',US:'美股组合',custom:'自定义组合',
    general:'市场概览',cash:'现金观望'}[r.profile.selection_mode || 'all'] || '关注组合');
}
function recommendationFeed(events) {
  const rows = events.slice(0, showAllPriorities ? 10 : 5);
  const latest = events.map(e=>e.released_at || e.accepted_at).filter(t=>t && Date.parse(t)<=Date.parse(report.cutoff))
    .sort((a,b)=>Date.parse(b)-Date.parse(a))[0];
  const freshness = latest ? `入选事件的最近发布或受理时间为 ${date(latest)}` : '';
  const history = historyPinned || report.id !== state.report.id;
  return `<section class="recommendations" aria-labelledby="feed-title"><div class="sectionhead">
    <div class="feed-heading"><h2 id="feed-title" class="feed-label">与你相关的事件</h2>
      <span class="small muted" title="${esc(freshness)}">${esc(readingLabel(report))} · ${history ? '历史快照' : '按相关性排序'}${latest ? ' · 入选最新 ' + esc(conciseTime(latest)) : ''}</span>
    </div><button class="textbutton" data-view="assets">调整关注 ${UI.icon('right')}</button></div>
    <div class="panel feed-list">${rows.map((e, i) => {
      const r = e.ranking || {};
      const summary = e.analysis_status?.startsWith('模型') && r.basis !== '现金观察' ? e.card_summary : r.path || e.card_summary;
      const fact = e.actual != null ? [e.metric_name || e.reference, e.actual, e.unit].filter(x=>x!=null).join(' ')
        : e.id.startsWith('pboc-omo-') && e.calendar_summary !== e.title ? e.calendar_summary : '';
      const status = e.status === 'conflict' ? '来源冲突' : e.lpr_check ? '两档报价与官网一致'
        : e.broadcast ? "联播整理稿" : e.kind === 'news' ? r.story || '媒体报道' : e.display_phase || e.phase;
      const also = e.also_reported_by || [];
      const label = r.why || (e.matches || []).map(a => a.name).join('、') || '市场概览';
      return `<article class="feed-row"><span class="feed-index" aria-label="第 ${i+1} 条">${String(i+1).padStart(2,'0')}</span>
        <div class="feed-content">
          <div class="feed-meta"><span class="feed-why">${esc(label)}</span><span class="divider-dot" aria-hidden="true">·</span>
          <span>${esc(status)}</span><span class="byline">${esc(e.source_name)}${also.length ? `<span title="${esc(also.join('、'))}"> 等 ${also.length+1} 家</span>` : ''} · ${esc(e.broadcast ? e.date.slice(5).replace("-","/")+" 播出" : conciseTime(e.released_at || e.accepted_at || e.scheduled_at || e.date))}</span></div>
          <h3><button class="feed-title" data-event="${esc(e.id)}">${esc(e.title)}${fact ? `<span> · ${esc(shortSummary(fact))}</span>` : ''}</button></h3>
          <p>${esc(summary)}</p>
        </div><button class="feed-open textbutton" data-event="${esc(e.id)}" aria-label="查看第 ${i+1} 条详情">${Investment.available(e, report, state, historyPinned) ? '投资赋能' : '详情'} ${UI.icon("right")}</button>
      </article>`;
    }).join('') || '<div class="feed-empty"><p>暂无与当前关注条件相关的资料。</p><button data-view="assets">调整关注</button></div>'}
    ${events.length > 5 ? `<button class="textbutton feed-more" data-action="toggle-priorities" aria-expanded="${showAllPriorities}">${showAllPriorities ? '收起' : '再看 ' + (Math.min(10,events.length)-5) + ' 条'} ${UI.icon(showAllPriorities ? 'up' : 'down')}</button>` : ''}</div></section>`;
}

function reportView() {
  const r = report;
  if (!r) return head("研究工作台", "从你的关注资产出发", generateButton());
  if (calendarReportId !== r.id) resetCalendar();
  const events = r.events.filter((e) => !e.display_excluded);
  const pinned = historyPinned || r.id !== state.report.id;
  if (homeSection==="official" && (pinned || state.demo_mode)) homeSection="feed";
  return (
    head(
      pinned ? "历史快照" : "研究工作台",
      `${esc(readingLabel(r))}${r.profile.assets.length ? ' · ' + r.profile.assets.length + ' 只证券' : ''} · ${esc(conciseTime(r.cutoff))} 截止 · <span id="refresh-state">${esc(historyPinned || r.id !== state.report.id ? '历史快照' : r.mode.includes('历史') ? r.mode : r.run?.validated_events ? r.mode : (state.auto_refresh ? '按来源自动更新' : '手动更新'))}</span>`,
      generateButton(),
    ) +
    (state.job.status === "running" && state.job.kind !== 'automatic'
      ? `<div class="banner job" role="status">${esc(state.job.message)}</div>`
      : "") +
    (pinned ? "" : !state.demo_mode && r.mode.includes("历史") ?
      '<div class="panel first-research"><h2>从第一份本机资料开始</h2><p>目前显示历史样例。保存关注资产并更新资讯后，就能按日、月、年研究。</p><button data-view="assets">选择关注资产</button> <a href="/guide.html#start" target="_blank" rel="noopener">查看操作指南</a></div>'
      : '<section id="briefing" data-raw class="panel" aria-label="跨事件研究"></section>') +
    homeNav() +
    `<div data-section-panel="feed" ${homeSection==="feed"?"":"hidden"}>${recommendationFeed(events)}</div>
    ${!pinned && !state.demo_mode ? `<div data-section-panel="official" ${homeSection==="official"?"":"hidden"}>${Official.view()}</div>` : ""}
    <div data-section-panel="calendar" ${homeSection==="calendar"?"":"hidden"}>${calendarView()}${diary()}</div>
    <div data-section-panel="portfolio" ${homeSection==="portfolio"?"":"hidden"}><section id="report-assets" aria-labelledby="report-assets-title"><div class="sectionhead"><h2 id="report-assets-title">本期关注资产</h2><span class="small muted">证券与房产 · 保存时的关注快照</span></div><div class="columns"><section><div class="sectionhead"><h2>本期关注资产组合</h2><button class="textbutton" data-view="assets">编辑关注资产 →</button></div><div class="panel asset-summary">${r.profile.assets.map((a) => `<div class="assetmini"><div>${esc(a.name)}<small>${esc(a.id)} · ${esc(a.currency)}</small></div><span class="small muted">${esc({ A: "A 股", HK: "港股", US: "美股" }[a.market])}</span></div>`).join("") || `<p class="small muted empty-assets">${r.profile.selection_mode==='cash'?'当前关注续存利息、购买力和换汇成本。':'当前浏览市场概览，可随时添加关注证券。'}</p>`}</div>${Housing.reportPanel(r.housing)}<div class="feedback"><span>这份周报对你有帮助吗？</span><button data-rating="useful">有用</button><button data-rating="irrelevant">关联偏弱</button><button data-rating="wrong">有事实错误</button></div></section><aside><div class="sectionhead"><h2>汇率背景</h2>${pill("延迟数据", "gray")}</div>${fxPanel(r.fx)}</aside></div></section>
  </div><details class="boundary"><summary>数据范围与缺口</summary><ul>${r.warnings.map((w) => `<li>${esc(w.replace("当前为示例关注组合；宏观暴露标签需你确认。", "当前为示例关注组合；资产关联为初步研究假设。"))}</li>`).join("")}</ul></details>`
  );
}
function fxPanel(fx) {
  if (!fx)
    return '<div class="panel muted small">当前报告没有截止时刻前可得的 USD/CNY 快照。USD/CNH 未接入。</div>';
  const a = fx.series,
    last = a[a.length - 1];
  return `<div class="panel"><div class="small muted">USD / CNY · 美元兑人民币</div><div class="fxnumber">${last.value.toFixed(4)}</div><div class="small muted">最新观测 ${esc(last.date.replaceAll("-", "/"))}</div>${UI.fxChart(fx, report.cutoff)}<div class="fxgrid">${[
    5, 20,
  ]
    .map((n) => {
      const first = a[a.length - 1 - n];
      return first
        ? `<div><strong>${changeText(last.value / first.value - 1,pct(last.value / first.value - 1))}</strong><small>${n} 个观测间隔</small><small>${esc(first.date.replaceAll("-", "/"))} → ${esc(last.date.replaceAll("-", "/"))}</small><small>${changeText(first.value-last.value,'人民币'+(last.value > first.value ? '贬值' : last.value < first.value ? '升值' : '持平'))}</small></div>`
        : "";
    })
    .join(
      "",
    )}</div><div class="small muted">${esc((fx.note || "").replace("不是 CNH，也不是人民币中间价；今日读取不代表今日报价。", ""))}</div><div class="divider"></div><div class="small">汇率变化对经营、美元估值和人民币记账的影响需分别判断。</div><div class="small muted">CNY 回报 = (1 + USD 回报) × (期末汇率 / 期初汇率) − 1</div><p class="small">${link(fx.source_url, fx.source_name)}</p></div>`;
}
function selectedAsset(a) {
  const mode=draft.selection_mode || 'all';
  return mode==='all'||mode===a.market||(mode==='custom'&&(checkedAssets.get(a) ?? (draft.selected_ids||[]).includes(a.id)));
}
function assetsView() {
  if (!draft) draft = structuredClone(state.profile);
  draft.selection_mode ||= 'all';
  draft.selected_ids ||= [];
  const horizons=[['lt30','< 30 天'],['30_90','30-90 天'],['90_180','90-180 天'],['gt180','> 180 天']];
  const oldHorizon={'1–4 周':'lt30','1–3 个月':'30_90','长期关注':'gt180'};
  draft.horizon=oldHorizon[draft.horizon]||draft.horizon||'lt30';
  const custom=draft.selection_mode==='custom';
  const selected=draft.assets.filter(selectedAsset).length;
  return head('关注组合','选择本期要看的证券。金额和权重保存在本机。',
    `<button data-action="add-asset" ${savingAssets?'disabled':''}>＋ 添加证券</button><button class="primary" data-action="save-assets" ${savingAssets?'disabled aria-busy="true"':''}>${savingAssets?'正在保存并刷新…':'保存组合'}</button>`) +
    `<section class="panel portfolio-controls"><div class="sectionhead"><h2>自定义关注组合</h2><span class="small muted" id="selection-count">已选 ${selected} / ${draft.assets.length} 只</span></div><div class="formgrid">
    <label>记账币种<select id="base_currency">${['CNY','HKD','USD'].map(x=>`<option ${draft.base_currency===x?'selected':''}>${x}</option>`).join('')}</select></label>
    <label>关注期限<select id="horizon">${horizons.map(([v,n])=>`<option value="${v}" ${draft.horizon===v?'selected':''}>${esc(n)}</option>`).join('')}</select></label>
    <label>资产组合<select id="selection-mode">${[['all','全部资产'],['A','A股市场'],['HK','港股市场'],['US','美股市场'],['custom','自定义组合'],['cash','现金观望'],['general','市场概览']].map(([v,n])=>`<option value="${v}" ${draft.selection_mode===v?'selected':''}>${n}</option>`).join('')}</select></label>
    <label>优先主题（选填）<select id="feed-topic">${['','中国利率','中国需求','美元利率','人民币汇率','风险偏好'].map(x=>`<option value="${x}" ${draft.topic===x?'selected':''}>${x||'暂无偏好'}</option>`).join('')}</select></label></div>
    <p class="small muted">${['cash','general'].includes(draft.selection_mode)?'当前按此视角阅读，无需选择证券。':custom?'勾选下方标的加入本期组合，至少选择一只。':'按所选市场自动选入；切换自定义组合可逐只勾选。'}编辑美股可指定主要经营市场。保存后按本地资料重排，未选证券保留在关注池。</p></section>`+
    `<section class="panel asset-list" aria-label="关注池"><div class="asset-filters"><label>查找关注资产<input id="asset-query" value="${esc(assetQuery)}" placeholder="证券代码、名称、市场或行业" maxlength="140"></label><label class="asset-check"><input id="asset-only-selected" type="checkbox" ${onlySelected?'checked':''}> 仅看已选</label><span class="small muted" id="asset-filter-count" role="status"></span></div>`+
    draft.assets.map((a,i)=>`<section class="panel assetedit ${selectedAsset(a)?'':'asset-unselected'}" data-asset-index="${i}"><div class="assethead"><div class="asset-label"><h2>${esc(a.name||'新证券')}</h2><span class="small muted">${esc(a.id)} · ${esc(a.position==='held' || (!a.position && (a.holding || a.weight))?'持有':'关注')}</span><span class="small muted">${esc([a.industry,a.holding!=null?Number(a.holding).toLocaleString('zh-CN')+' '+a.currency:null,a.weight!=null?a.weight+'%':null].filter(Boolean).join(' · '))}</span></div><label class="asset-check"><input type="checkbox" data-select-asset="${i}" aria-label="纳入组合：${esc(a.name||a.id||'新证券')}" ${selectedAsset(a)?'checked':''} ${custom?'':'disabled'}> 纳入组合</label><button class="textbutton" data-edit-asset="${i}" aria-controls="asset-fields-${i}" aria-expanded="${expandedAssets.has(a)}">${expandedAssets.has(a)?'收起':'编辑'}</button></div><div class="formgrid" id="asset-fields-${i}" ${expandedAssets.has(a)?'':'hidden'}>
    ${[['id','证券代码'],['name','名称'],['industry','行业（选填）']].map(([k,n])=>`<label>${n}<input data-field="${k}" value="${esc(a[k])}" maxlength="${k==='industry'?1000:149}" ${k==='id'&&!newAssets.has(a)?'readonly':''}></label>`).join('')}
    <label>市场<select data-field="market">${[['A','A股'],['HK','港股'],['US','美股']].map(([v,n])=>`<option value="${v}" ${a.market===v?'selected':''}>${n}</option>`).join('')}</select></label>
    ${a.market==='US'?`<label>主要经营市场<select data-field="business_market" aria-label="主要经营市场">
      <option value="">自动判断${(state.china_listings || []).includes(a.id)?' · 中概股':''}</option>
      <option value="CN" ${a.business_market==='CN'?'selected':''}>中国为主 · 中外各 3 位</option>
      <option value="other" ${a.business_market==='other'?'selected':''}>其他 · 按上市地</option></select></label>`:''}
    <label>资产关系<select data-field="position">${[['watch','仅关注'],['held','实际持有']].map(([v,n])=>`<option value="${v}" ${(a.position || (a.holding || a.weight ? 'held' : 'watch'))===v?'selected':''}>${n}</option>`).join('')}</select></label>
    <label>持仓金额（选填）<span class="unit-input"><input type="number" min="0" step="0.01" data-field="holding" value="${a.holding??''}" aria-label="${esc(a.name||'新证券')}持仓金额"><span data-holding-currency>${{A:'CNY',HK:'HKD',US:'USD'}[a.market]}</span></span></label>
    <label>权重（选填）<span class="unit-input"><input type="number" min="0" max="100" step="0.1" data-field="weight" value="${a.weight??''}" aria-label="${esc(a.name||'新证券')}权重"><span>%</span></span></label>
    </div><button class="remove-asset" data-remove-asset="${i}" aria-label="删除${esc(a.name || '新证券')}">删除</button></section>`).join('') + '</section>';
}
function filterAssets() {
  let visible = 0;
  document.querySelectorAll('[data-asset-index]').forEach(el => {
    const a = draft.assets[Number(el.dataset.assetIndex)];
    const haystack = [a.id,a.name,a.market, {A:'A股',HK:'港股',US:'美股'}[a.market],a.industry].join(' ').toLowerCase();
    el.hidden = (onlySelected && !selectedAsset(a)) || !haystack.includes(assetQuery.trim().toLowerCase());
    if (!el.hidden) visible++;
  });
  $('#asset-filter-count').textContent = `显示 ${visible} / ${draft.assets.length} 只；筛选不改变组合`;
}
document.addEventListener('input', e => {
  if (e.target.matches('[data-field][aria-invalid]')) e.target.removeAttribute('aria-invalid');
  if (e.target.id === 'asset-query') { assetQuery = e.target.value; filterAssets(); }
});
function readDraft() {
  draft.base_currency=$('#base_currency').value;
  draft.horizon=$('#horizon').value;
  draft.topic=$('#feed-topic').value;
  draft.selection_mode=$('#selection-mode').value;
  draft.example=false;
  draft.weight_scope='partial';
  const selected=[];
  document.querySelectorAll('[data-asset-index]').forEach(el=>{
    const a=draft.assets[Number(el.dataset.assetIndex)];
    el.querySelectorAll('[data-field]').forEach(input=>{
      a[input.dataset.field]=['weight','holding'].includes(input.dataset.field)?(input.value===''?null:Number(input.value)):input.value.trim();
    });
    a.id = a.id.toUpperCase();
    if (a.market !== 'US' || !a.business_market) delete a.business_market;
    a.currency={A:'CNY',HK:'HKD',US:'USD'}[a.market];
    checkedAssets.set(a, el.querySelector('[data-select-asset]').checked);
    if(checkedAssets.get(a)) selected.push(a.id);
  });
  draft.selected_ids=draft.selection_mode==='custom'?selected:[];
}
function validPortfolio() {
  const inputError = [...document.querySelectorAll('#main [data-field]:invalid')].find(field => field.validity.badInput);
  let issue = Display.portfolioIssue(draft.assets,draft.selection_mode,draft.selected_ids);
  if (inputError) {
    issue = {index:Number(inputError.closest('[data-asset-index]').dataset.assetIndex),
             field:inputError.dataset.field, message:'请填写完整数字，或清空此项'};
  }
  if (!issue) return true;
  let index = issue.index;
  if (index === undefined) {
    $('#selection-mode + .select-trigger')?.focus();
    toast(issue.message);
    return false;
  }
  if (issue.previous != null && !newAssets.has(draft.assets[index])) index = issue.previous;
  const asset = draft.assets[index];
  const card = $(`[data-asset-index="${index}"]`);
  if (card.hidden) {
    assetQuery = $('#asset-query').value = '';
    onlySelected = $('#asset-only-selected').checked = false;
    filterAssets();
  }
  expandedAssets.add(asset);
  $(`#asset-fields-${index}`).hidden = false;
  const toggle = card.querySelector('[data-edit-asset]');
  toggle.setAttribute('aria-expanded','true');
  toggle.textContent = '收起';
  let field = card.querySelector(`[data-field="${issue.field}"]`);
  if (field.readOnly) field = card.querySelector('[data-field=market] + .select-trigger');
  field.setAttribute('aria-invalid','true');
  field.focus();
  toast((asset.name || '新证券')+' · '+issue.message);
  return false;
}
function settingsView() {
  const settings = state.settings || { calendar_view: "week", glossary: true, llm_provider: "openai" };
  return (
    head(
      "系统设置",
      "按你的阅读习惯调整工作台。",
      '<button class="primary" data-action="save-settings">保存设置</button>',
    ) +
    `<div class="settings-grid"><section class="panel"><h2>阅读偏好</h2><label>默认日历视图<select id="setting-calendar">${[
      ["day", "日"],
      ["week", "周"],
      ["month", "月"],
    ]
      .map(
        ([v, n]) =>
          `<option value="${v}" ${settings.calendar_view === v ? "selected" : ""}>${n}视图</option>`,
      )
      .join(
        "",
      )}</select></label><div class="setting-gap" role="presentation"></div><label class="setting-check"><input type="checkbox" id="setting-glossary" ${settings.glossary ? "checked" : ""}> 术语解释：悬停、聚焦或点击虚线词条查看释义</label><p class="small muted">设置保存在本机，重新打开后继续生效。</p></section><section class="panel"><h2>时间与外观</h2><dl><dt>系统时区</dt><dd>北京时间 (GMT+8)</dd><dt>时间格式</dt><dd>YYYY/MM/DD-HH:mm</dd><dt>界面主题</dt><dd>浅灰白 · 荔枝红</dd></dl></section><section class="panel"><h2>服务连接</h2><label>解读模型<select id="setting-provider">${[['openai','OpenAI · '+state.models.openai],['deepseek','DeepSeek · '+state.models.deepseek]].map(([v,n])=>`<option value="${v}" ${settings.llm_provider===v?'selected':''}>${n}</option>`).join('')}</select></label><dl><dt>OpenAI 密钥</dt><dd>${state.credentials.openai ? "已配置" : "未配置"}</dd><dt>DeepSeek 密钥</dt><dd>${state.credentials.deepseek ? "已配置" : "未配置"}</dd><dt>Tushare</dt><dd>${state.free_sources ? "免费模式 · 已暂停" : state.credentials.tushare ? "已配置" : "未配置"}</dd></dl><p class="small muted">保存后，下次生成使用所选服务。配置状态不代表接口可用或余额充足。密钥仅由本机后端读取，页面不展示密钥。</p></section><section class="panel"><h2>数据与隐私</h2><p>研究资料与关注资产保存在本机。生成解读时会向所选服务发送相关证券名称、关联主题和事件摘录。持有状态、金额、权重和复盘笔记仅保存在本机。投资赋能可选 OpenAI 网页检索，只按公开标题提取的关键词搜索。</p><div class="small muted"><label class="setting-check"><input id="setting-auto" type="checkbox" ${state.auto_refresh ? "checked" : ""} ${state.demo_mode ? "disabled" : ""}> 首页在前台时按来源自动更新</label>在「数据来源」逐项选择。日程和行情按发布时段检查。切到后台或关闭页面后暂停，自动更新不调用模型。</div></section></div>`
  );
}
function snapshotRows() {
  return state.history.map((r) => `<div class="historyrow"><div><h3>${esc(Display.dayKey(r.cutoff).replaceAll("-", "/"))} 周报</h3><span class="small muted">${esc(r.mode)} · ${r.event_count} 项 · 保存 ${date(r.created_at)} · ${esc(r.id.slice(0,8))}</span><p class="small muted">${esc(({all:'全部资产',A:'A股',HK:'港股',US:'美股',custom:'自定义组合',general:'市场概览',cash:'现金观望'})[r.selection_mode] || '组合快照')} · ${(r.asset_names || []).length} 只：${esc((r.asset_names || []).join('、'))}</p></div><div class="actions"><button data-report="${esc(r.id)}">打开快照</button><a href="/api/export?id=${esc(r.id)}">Markdown ↓</a></div></div>`).join("");
}
function historyView() {
  return (
    head(
      "留住当时的判断",
      "在复盘里跟踪自己的判断，打开快照可查看当时的资料和组合。",
    ) +
    `<div id="investment-reviews" data-raw></div><div class="sectionhead"><h2>周报快照</h2><span class="small muted">每天保留一条自动快照入口，手动保存的记录逐条展示</span></div><div class="panel snapshot-panel"><details class="replay-opening"><summary>按截止时间回放</summary><div class="actions replay-controls"><label>回放截止时间（北京时间）<input id="replay-cutoff" type="datetime-local"></label><button data-action="replay" ${state.job.status==='running' ? 'disabled' : ''}>${state.job.kind==='replay' && state.job.status==='running' ? '正在生成…' : '生成历史回放'}</button></div><p class="notice">已保存 ${state.feedback?.length || 0} 条评价。回放沿用当前组合，只读取当时已取得的资料，不调用模型。</p></details><div id="snapshot-list">${snapshotRows()}</div></div>`
  );
}
function refreshSnapshots() {
  // Updating the report list must leave review drafts, expanded rows and
  // the datetime input alone, even if this tab did not start the check.
  const list = $("#snapshot-list"), replay = $('[data-action="replay"]');
  if (!list || !replay) return;
  replay.disabled = state.job.status === "running";
  replay.textContent = replay.disabled && state.job.kind === "replay" ? "正在生成…" : "生成历史回放";
  const id = document.activeElement?.dataset.report;
  list.innerHTML = snapshotRows();
  present(list);
  if (id) [...list.querySelectorAll("[data-report]")].find(b => b.dataset.report === id)?.focus({preventScroll:true});
}
function render(channelStart = "") {
  hideTooltip();
  if (view === "report" && report) {
    if (calendarReportId !== report.id) resetCalendar();
    if (homeSection==="calendar") void loadCalendar();
  }
  document
    .querySelectorAll(".nav")
    .forEach((b) => {
      const current = b.dataset.view === ({housing:"assets",catalog:"settings",sources:"settings"}[view] || view);
      b.classList.toggle("active", current);
      if (current) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    });
  $("#breadcrumb").textContent = names[view];
  $("#app-version").textContent = '荔观 MacroLichi · v' + state.version;
  document.title = names[view] + ' · 荔观 MacroLichi';
  $("#main").innerHTML = sectionNav() + ({
    housing: ()=>Housing.view(!!state.demo_mode),
    catalog: ()=>Catalog.view(!!state.demo_mode),
    sources: Official.settings,
    report: reportView,
    assets: assetsView,
    settings: settingsView,
    history: historyView,
  }[view]());
  if (state.demo_mode) {
    const banner = document.createElement('p');
    banner.className = 'notice';
    banner.setAttribute('role', 'status');
    banner.textContent = '离线体验 · 2026 年 9 月合成样例。所有数据均为演示，不联网，请使用虚构金额。';
    $('#main').prepend(banner);
  }
  present($("#main"));
  UI.enhanceSelects($("#main"));
  if (view === "report") void Briefing.mount($("#briefing"), report, !!state.demo_mode);
  if (view === "catalog") Catalog.mount($("#main"), channelStart);
  if (view === "sources") Official.mount();
  if (view === "housing") Housing.mount($("#main"),api,async (saved)=>{
    if(saved) {state.report=report=saved.report;}
    await refresh(true);
  },toast);
  if (view === "assets") filterAssets();
  if (view === "history") Investment.history($("#investment-reviews"));
}
function field(label, value) {
  return `<div><span>${label}</span><strong>${esc(value ?? "未提供")}</strong></div>`;
}
function detail(e) {
  selectedEvent = e;
  hideTooltip();
  const interactive = Investment.available(e, report, state, historyPinned);
  const source = e.broadcast ? "新闻联播栏目页 · Tushare 供稿，荔观整理" : e.source_is_documentation ? e.source_name + ' · 接口说明' : e.source_name;
  $("#detail-body").innerHTML = `
    <div class="dialoghead"><div><div class="small muted">${esc(e.display_phase || e.phase)} · ${esc(e.fact_status)}</div><h2 id="detail-title">${esc(e.title)}</h2><div class="reader-sync" role="status" data-raw hidden></div></div>${Reader.menu(e)}</div>
    <div class="dialogcontent"><div class="reader-primary"><section class="detail-source"><p>${link(e.source_url,source)}${e.corpus ? ' · 经 Tushare 转引' : ''}${e.corpus?.flags?.includes('derived_title') ? ' · 标题取自正文' : ''}</p><div class="source-layout">${Investment.quote(e.quote_clean || e.quote, interactive)}</div>${e.corpus?.truncated || e.broadcast_truncated ? '<p class="small muted">此处为正文节选，完整资料保存在本地。</p>' : ''}${e.also_reported_by?.length ? `<p class="small muted">同题报道 · ${esc(e.also_reported_by.join('、'))}</p>` : ''}</section>
    <div class="facts detail-times">${e.accepted_at ? field("EDGAR 受理时间", date(e.accepted_at)) : e.broadcast ? field("播出日", e.date) : field("公布时间", e.released_at ? date(e.released_at) : e.phase==='已公布' && e.date ? date(e.date) : '暂无公布记录')}${field("资料可得时间",date(e.known_at))}</div>
    ${(e.repo_changes || []).map(change => `<p>${esc(change.term)}逆回购${esc(change.basis)} · ${esc(change.prior_rate)}% → ${esc(change.rate)}%（${change.bp>0?'+':''}${esc(change.bp)} 个基点） · ${link(change.prior_url,change.prior_date+' 对照公告')}</p>`).join('')}
    ${e.lpr_check ? `<p class="lpr-check">两档报价与${link(e.lpr_check.source_url,e.lpr_check.source_name)}一致 · ${esc(e.lpr_check.quote)}<br><span class="small muted">本机取得官方报价 · ${esc(date(e.lpr_check.known_at))}</span></p>` : ''}
    ${(e.conflicting_sources || []).map(s => `<p>冲突来源 · ${link(s.source_url,s.source_name)} · ${esc(s.quote)}</p>`).join('')}
    ${interactive ? '<section id="investment" data-raw aria-label="投资赋能"></section>' :
      `<p class="reader-note">${esc(Reader.reason(e, report, state, historyPinned))}</p>`}
    </div><div class="reader-supplement" hidden></div></div>`;
  present($("#detail-body"));
  $("#detail").classList.toggle('has-investment', interactive);
  if (!$("#detail").open) $("#detail").showModal();
  $("#detail").scrollTop = 0;
  Reader.mount($("#detail"), e, report);
  Article.mount($("#detail .source-layout"), report, e);
  if (interactive) {
    const root = $("#investment");
    Investment.mount(root, report, e, readerChanged).then(() => {
      // A prior read-only context request may have finished after a refresh.
      if (root.isConnected && root.querySelector(".method-grid") && root.dataset.archived)
        void reconcileReader();
    });
  }
}
let starting = false, checking = false, historyPinned = false, lastAutoAttempt = 0;

// Keep the chosen date, expanded list and the visible article anchored while
// replacing a live list. An explicitly opened history entry never follows it.
function renderInPlace() {
  const focus = document.activeElement;
  const focusedEvent = focus?.dataset.event;
  const calendarFocus = focus?.closest(".calendar") && focus;
  const anchor = [...document.querySelectorAll(".feed-row,.calendar,#day-events,#report-assets")]
    .find(el => el.getBoundingClientRect().bottom > 85 && el.getBoundingClientRect().top < innerHeight);
  const top = anchor?.getBoundingClientRect().top;
  const id = anchor?.querySelector(".feed-title")?.dataset.event;
  const selector = anchor?.id ? "#" + anchor.id : anchor?.matches(".calendar") ? ".calendar" : null;
  render();
  const findEvent = key => [...document.querySelectorAll("#main [data-event]")].find(b => b.dataset.event === key);
  if (anchor) {
    const replacement = id ? findEvent(id)?.closest(".feed-row") : selector && $(selector);
    if (replacement) window.scrollBy({top:replacement.getBoundingClientRect().top - top, behavior:"instant"});
  }
  if ($("dialog[open]")) return;
  if (focusedEvent) {
    const candidates = [...document.querySelectorAll("#main [data-event]")];
    const match = candidates.find(b => b.dataset.event === focusedEvent && b.className === focus.className);
    (match || findEvent(focusedEvent))?.focus({preventScroll:true});
  } else if (calendarFocus) {
    const match = [...document.querySelectorAll(".calendar button,.calendar input")].find(b =>
      b.id === calendarFocus.id && JSON.stringify(b.dataset) === JSON.stringify(calendarFocus.dataset));
    match?.focus({preventScroll:true});
  }
}

function applyLatest() {
  if (historyPinned || view !== "report" || !report || report.id === state.report.id) return false;
  const oldDay = Display.dayKey(report.cutoff);
  const expanded = expandedCalendar === diaryKey();
  report = state.report;
  if (!calendarSelection && calendarAnchor === oldDay) calendarAnchor = Display.dayKey(report.cutoff);
  calendarReportId = report.id;
  expandedCalendar = expanded ? diaryKey() : null;
  calendarKey = null;
  renderInPlace();
  return true;
}

// Do not replace a source, a paid answer or an unsaved choice under the reader.
// If the same event is still available, offer that exact ID, never its old rank.
async function reconcileReader(opening = false) {
  const dialog = $("#detail");
  if (!dialog.open || historyPinned || view !== "report") return false;
  const notice = dialog.querySelector(".reader-sync");
  const latest = state.report, original = selectedEvent;
  if (!notice || report.id === latest.id || !original) return false;
  const active = () => notice.isConnected && dialog.open && state.report.id === latest.id &&
    !historyPinned && view === "report" && original === selectedEvent;
  const root = $("#investment");
  if (root) Investment.freeze(root);
  let next = latest.events.find(e => e.id === original.id);
  notice.hidden = false;
  notice.textContent = "列表已更新，关闭详情后自动切换。";
  if (!next && original.calendar_date) {
    const day = original.calendar_date;
    try {
      const entries = await api("calendar?" + new URLSearchParams({report_id:latest.id,start:day,end:day}));
      next = entries.events.find(e => e.id === original.id);
    } catch { /* Keep this dated event intact until the user returns to the calendar. */ }
  }
  if (!active()) return false;
  if (!next) {
    notice.textContent = "这条资料已不在最新列表中，暂停新解读。关闭详情后自动切换。";
    if (opening && root) root.innerHTML = '<p class="reader-note">已保留原文和当时的资料，本条暂停生成。</p>';
    return true;
  }
  function reopen() {
    if (!active()) return;
    applyLatest();
    detail(next);
    const message = dialog.querySelector(".reader-sync");
    message.hidden = false;
    message.textContent = "已对齐本期同一事件 · " + conciseTime(report.cutoff) + " 截止";
  }
  if (opening && !dialog.querySelector(".reader-primary").hidden) {
    reopen();
    return true;
  }
  if (root && Investment.available(next, latest, state) && Reader.unchanged(report, latest, original, next)) {
    try {
      if (await Investment.follow(root, latest, next, active) && active()) {
        notice.textContent = "本条内容未变，选卡按 " + conciseTime(latest.cutoff) + " 的资料解读。关闭后列表自动更新。";
        return true;
      }
    } catch { /* No retry or model call. The current text stays readable. */ }
  }
  if (active()) {
    notice.textContent = "已保留当前内容。新解读需切到本期，关闭后列表自动更新。";
    const button = document.createElement("button");
    button.className = "textbutton";
    button.textContent = "打开本期同一事件";
    button.onclick = reopen;
    notice.append(button);
  }
  return true;
}

async function readerChanged(root, opening = false) {
  try {
    await refresh(false);
    if (!root.isConnected || !$("#detail").open || historyPinned) {
      syncVisibleReport();
      return false;
    }
    return await reconcileReader(opening);
  } catch { return false; }
}

function syncVisibleReport() {
  if (view !== "report" || historyPinned || report.id === state.report.id) return false;
  if ($("#period-detail").open) Briefing.stale();
  else if ($("#detail").open) void reconcileReader();
  else applyLatest();
  return true;
}
$("#period-detail").addEventListener("close", () => {
  if ($("#period-detail").open) return;
  $("#period-detail").replaceChildren();
  applyLatest();
  void checkUpdates(true);
});
$("#detail").addEventListener("close", () => {
  if ($("#detail").open) return;
  selectedEvent = null;
  applyLatest();
  void checkUpdates(true);
});
function automaticBusy(value) {
  if (view !== 'report') return;
  const update = $('[data-action="refresh-data"]');
  const generate = $('[data-action="generate"]');
  if (update) {
    update.disabled = value;
    update.textContent = value ? '正在更新…' : '更新资讯';
  }
  if (generate) generate.disabled = value;
}
// One outstanding timer or read, regardless of how the job was discovered.
function watchJob(delay) {
  if (timer == null) timer = setTimeout(polling, delay);
}
async function polling() {
  let retry = false;
  try {
    const active = await api('job');
    state.job = active;
    pollFailures = 0;
    const banner = $('.banner.job');
    if (banner) banner.textContent = active.message;
    if (active.status === 'running') return;
    await refresh(false);
    // Another window may already have started the next update.
    if (state.job.status === 'running') { automaticBusy(true); return; }
    if (active.kind === 'automatic') automaticBusy(false);
    if (active.kind === 'replay' && active.status === 'done' && view === 'history') {
      const replay = await api('report?id=' + encodeURIComponent(active.report_id));
      if (view === 'history') {
        historyPinned = true;
        report = replay;
        view = 'report';
        history.replaceState(null,'',location.pathname);
        window.scrollTo({top:0, behavior:'instant'});
      }
    } else if (view === 'report') {
      const replaced = syncVisibleReport();
      if (!replaced && active.kind === "automatic") Official.update();
      if ((!replaced || $("#detail").open) && active.kind !== 'automatic') renderInPlace();
      if (active.kind !== 'automatic' || active.status === 'error') toast(active.message);
      return;
    }
    if (view === 'report') render();
    else if (view === 'history') refreshSnapshots();
    if (active.kind !== 'automatic' || active.status === 'error') toast(active.message);
  } catch (e) {
    pollFailures++;
    if (pollFailures === 1) toast('连接中断，正在重新读取更新状态');
    const banner = $('.banner.job');
    if (banner) banner.textContent = '连接暂时中断，自动重试中';
    retry = true;
  } finally {
    timer = null;
    if (retry) watchJob(Math.min(15000, 2000 * pollFailures));
    else if (state.job.status === 'running') watchJob(1600);
  }
}
async function start(body = {}, path = 'generate') {
  if (starting || state.job.status === 'running') {
    if (!body.automatic) toast('正在更新资料，请稍后再试');
    return;
  }
  starting = true;
  try {
    const job = await api(path, body);
    if (job.status === 'idle') {
      const b = $('#refresh-state');
      if (body.automatic && b?.textContent.startsWith('暂时离线')) b.textContent = '按来源自动更新';
      return;
    }
    state.job = job;
    if (job.kind === 'automatic') automaticBusy(true);
    if (!body.automatic && ['report','history'].includes(view)) render();
    watchJob(1200);
  } finally { starting = false; }
}
async function checkUpdates(localOnly = false) {
  if (!state || state.demo_mode || document.hidden || view !== 'report' || historyPinned ||
      savingAssets || starting || checking || state.job.status === 'running') return;
  checking = true;
  try {
    // Other windows can edit the portfolio or finish a job while this tab is hidden.
    // Reading the pointer never contacts a provider, even with auto-refresh off.
    const current = await api('current');
    if (historyPinned || view !== 'report' || savingAssets || starting || state.job.status === 'running') return;
    if ((current.report_id && current.report_id !== state.report.id) ||
        current.auto_refresh !== state.auto_refresh) {
      const changedPreference = current.auto_refresh !== state.auto_refresh;
      await refresh(false);
      if (!syncVisibleReport() && changedPreference && view === "report" && !historyPinned)
        renderInPlace();
      if (historyPinned || view !== 'report' || savingAssets || starting) return;
    }
    if (current.job.status === 'running' || state.job.status === 'running') {
      state.job = state.job.status === 'running' ? state.job : current.job;
      automaticBusy(true);
      watchJob(0);
      return;
    }
    if (!localOnly && state.auto_refresh && !document.hidden && !$("#detail").open && !$("#period-detail").open &&
        Date.now() - lastAutoAttempt >= 40000) {
      lastAutoAttempt = Date.now();
      await start({automatic:true}, 'refresh');
    }
  } catch {
    const b = $('#refresh-state');
    if (b) b.textContent = '暂时离线 · 显示已保存内容';
  } finally { checking = false; }
}
window.setInterval(checkUpdates, 60000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) void checkUpdates(); });
window.addEventListener('online', () => { lastAutoAttempt = 0; void checkUpdates(); });

document.addEventListener("keydown", (ev) => {
  if (ev.key !== "Escape") return;
  const actions = $(".report-actions[open]");
  if (actions) {
    actions.open = false;
    actions.querySelector("summary").focus();
  }
});
document.addEventListener("click", async (ev) => {
  const actions = $(".report-actions[open]");
  if (actions && (!actions.contains(ev.target) || ev.target.closest("button,a"))) actions.open = false;
  const b = ev.target.closest("button,[data-view],[data-term]");
  if (!b) return;
  try {
    if (savingAssets) { toast('正在保存组合并刷新首页，请稍候'); return; }
    if (b.hasAttribute('data-edit-asset')) {
      const fields = document.getElementById(b.getAttribute('aria-controls'));
      fields.hidden = !fields.hidden;
      const asset = draft.assets[Number(b.dataset.editAsset)];
      if (fields.hidden) expandedAssets.delete(asset);
      else expandedAssets.add(asset);
      b.setAttribute('aria-expanded', String(!fields.hidden));
      b.textContent = fields.hidden ? '编辑' : '收起';
      return;
    }
    if (b.hasAttribute('data-remove-asset')) {
      readDraft();
      const [removed] = draft.assets.splice(Number(b.dataset.removeAsset), 1);
      if (!newAssets.has(removed) && state.profile.assets.some(a=>a.id===removed.id)) {
        draft.removed_ids = [...new Set([...(draft.removed_ids || []), removed.id])];
      }
      draft.selected_ids = draft.selected_ids.filter(id=>id!==removed.id);
      if (!draft.assets.some(selectedAsset)) draft.selection_mode = 'general';
      render();
      toast('已从草稿移除，保存组合后生效');
      return;
    }
    if (b.dataset.term) {
      if (!b.closest("#detail")) showTerm(b.dataset.term);
      return;
    }
    if (b.dataset.calendarMode || b.dataset.calendarDay || b.dataset.calendarStep ||
        b.dataset.calendarBound || b.dataset.action?.startsWith("calendar-")) expandedCalendar = null;
    if (b.dataset.calendarMode) {
      if (calendarSelection) calendarAnchor = calendarSelection;
      calendarMode = b.dataset.calendarMode;
      calendarSelection = null;
      updateCalendar();
      return;
    }
    if (b.dataset.calendarBound) {
      const target = calendarData?.bounds?.[b.dataset.calendarBound];
      if (target) {
        calendarAnchor = target;
        calendarSelection = target;
        updateCalendar();
      }
      return;
    }
    if (b.dataset.calendarStep) {
      const n = Number(b.dataset.calendarStep);
      calendarAnchor =
        calendarMode === "month"
          ? Display.shiftMonth(calendarAnchor, n)
          : Display.shiftDay(
              calendarAnchor,
              n * (calendarMode === "week" ? 7 : 1),
            );
      calendarSelection = null;
      updateCalendar();
      return;
    }
    if (b.dataset.calendarDay) {
      calendarSelection = b.dataset.calendarDay;
      updateCalendar();
      $("#day-events").focus({ preventScroll: true });
      $("#day-events").scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }
    if (b.dataset.section) {
      homeSection=b.dataset.section;
      if (homeSection==="calendar") updateCalendar();
      document.querySelectorAll("[data-section]").forEach(el=>el.setAttribute("aria-pressed",String(el===b)));
      document.querySelectorAll("[data-section-panel]").forEach(el=>{el.hidden=el.dataset.sectionPanel!==homeSection;});
      return;
    }
    if (b.dataset.view) {
      if (!state) { toast("正在读取本地资料，请稍候"); return; }
      if (view === "assets") readDraft();
      view = b.dataset.view;
      history.replaceState(null,'', view==='report' ? location.pathname : '#'+view);
      if (view === "report") { report = state.report; historyPinned = false; homeSection="feed"; void checkUpdates(); }
      render(b.dataset.channelStart || "");
      window.scrollTo({top:0, behavior:'instant'});
      $('#main').focus({preventScroll:true});
      return;
    }
    if (b.dataset.event) {
      detail(
        report.events.find((e) => e.id === b.dataset.event) ||
          calendarEvents().find((e) => e.id === b.dataset.event),
      );
      return;
    }
    if (b.dataset.report) {
      report = await api("report?id=" + encodeURIComponent(b.dataset.report));
      // Opening a snapshot is explicit even if it happens to still be current.
      historyPinned = true;
      homeSection = "feed";
      history.replaceState(null,'', location.pathname);
      view = "report";
      render();
      window.scrollTo({top:0, behavior:'instant'});
      $('#main').focus({preventScroll:true});
      return;
    }
    if (b.dataset.rating) {
      await api("feedback", {
        report_id: report.id,
        rating: b.dataset.rating,
        event_id: b.dataset.feedbackEvent || null,
      });
      await refresh(false);
      syncVisibleReport();
      toast("评价已保存，用于四周使用复盘");
      return;
    }
    switch (b.dataset.action) {
      case "retry-load":
        await refresh(); render(); void checkUpdates();
        break;
      case "toggle-diary":
        expandedCalendar = expandedCalendar === diaryKey() ? null : diaryKey();
        updateCalendar();
        $('[data-action="toggle-diary"]')?.focus({preventScroll:true});
        if (!expandedCalendar) $("#day-events").scrollIntoView({block:'start'});
        break;
      case "toggle-priorities":
        showAllPriorities = !showAllPriorities; render();
        $('[data-action="toggle-priorities"]')?.focus({preventScroll:true});
        break;
      case "close-glossary":
        $("#glossary-dialog").close();
        break;
      case "calendar-today":
        calendarAnchor = Display.dayKey(new Date());
        calendarSelection = null;
        updateCalendar();
        break;
      case "calendar-clear":
        calendarSelection = null;
        updateCalendar();
        break;
      case "calendar-retry":
        calendarKey = null;
        updateCalendar();
        break;
      case "save-sources":
        await Official.save();
        break;
      case "save-settings": {
        await api("settings", {
          calendar_view: $("#setting-calendar").value,
          glossary: $("#setting-glossary").checked,
          llm_provider: $("#setting-provider").value,
          auto_refresh: $("#setting-auto").checked,
        });
        await refresh(false);
        calendarMode = state.settings.calendar_view;
        render();
        toast("设置已保存");
        break;
      }
      case "close":
        $("#detail").close();
        break;
      case "refresh-data":
        if (state.job.status === 'running') { toast('已有更新正在进行'); break; }
        await start({}, 'refresh');
        break;
      case "generate":
        await start();
        break;
      case "add-asset":
        readDraft();
        if (draft.assets.some(a=>!a.id)) { validPortfolio(); break; }
        assetQuery = ''; onlySelected = false;
        if (draft.assets.length >= 50) throw Error("最多 50 个证券");
        draft.selected_ids=draft.assets.filter(selectedAsset).map(a=>a.id);
        draft.selection_mode="custom";
        draft.assets.unshift({
          id: "",
          name: "",
          issuer: "",
          market: "A",
          currency: "CNY",
          factors: [],
          weight: null,
          holding: null,
          confirmed: false,
        });
        checkedAssets.set(draft.assets[0],true);
        newAssets.add(draft.assets[0]);
        expandedAssets.add(draft.assets[0]);
        render();
        $('.assetedit input[data-field="id"]')?.focus();
        break;
      case "save-assets": {
        if (savingAssets) break;
        readDraft();
        if (!validPortfolio()) break;
        savingAssets = true;
        // Freeze the form until the exact submitted portfolio/report returns.
        const controls = [...document.querySelectorAll('#main input, #main select, #main button')];
        const disabled = controls.map(control => control.disabled);
        controls.forEach(control => { control.disabled = true; });
        b.textContent = '正在保存并刷新…';
        b.setAttribute('aria-busy', 'true');
        try {
          const saved = await api("profile", { ...draft, simplified: true, refresh_report: true, include_report: true });
          stateRequest++;
          state.profile = saved.profile;
          state.report = report = saved.report;
          state.history = [{id:report.id,created_at:report.created_at,cutoff:report.cutoff,mode:report.mode,event_count:report.events.length,selection_mode:report.profile.selection_mode,asset_names:report.profile.assets.map(a=>a.name)}, ...state.history.filter(r => r.id!==report.id)];
          draft = structuredClone(saved.profile);
          view = 'report';
          homeSection = 'feed';
          historyPinned = false;
          history.replaceState(null,'',location.pathname);
          render();
          window.scrollTo({top:0, behavior:'instant'});
          $('#main').focus({preventScroll:true});
          toast(`组合已保存，已按${readingLabel(report)}重排`);
        } finally {
          savingAssets = false;
          controls.forEach((control,i) => { control.disabled = disabled[i]; });
          b.textContent = '保存组合';
          b.removeAttribute('aria-busy');
        }
        break;
      }
      case "replay": {
        const value = $("#replay-cutoff").value;
        if (!value) throw Error("请先选择截止时间");
        await start({ cutoff: value + ":00+08:00", use_llm:false });
        break;
      }
      case "import": {
        const f = $("#import-file").files[0];
        if (!f) throw Error("请先选择 JSON 或 CSV 文件");
        if (f.size > 2000000) throw Error("文件需小于 2 MB");
        const text = await f.text(),
          type = $("#import-type").value;
        const data = f.name.endsWith(".csv")
          ? { type, csv: text }
          : { type, rows: JSON.parse(text) };
        const result = await api("import", data);
        toast("已导入 " + result.imported + " 条，历史版本保留");
        await refresh(false);
        if (view === "catalog") render();
        break;
      }
    }
  } catch (e) {
    toast(e.message);
  }
});
refresh()
  .then(() => {
    render();
    void checkUpdates();
  })
  .catch((e) => {
    $('#main').innerHTML = `<div class="panel"><p>无法读取本地服务：${esc(e.message)}</p><button data-action="retry-load">重新连接</button></div>`;
  });

window.addEventListener('hashchange',()=>{
  if(!state)return;
  if(view==='assets')readDraft();
  view=Object.hasOwn(names,location.hash.slice(1))?location.hash.slice(1):'report';
  if(view==='report'){ report=state.report; historyPinned=false; void checkUpdates(); }
  render();
});

if (document.modelContext?.registerTool) {
  const lifecycle = new AbortController();
  window.addEventListener("pagehide", () => lifecycle.abort(), { once: true });
  Promise.resolve(
    document.modelContext.registerTool(
      {
        name: "open_macro_report",
        title: "打开已保存周报",
        description: "读取并打开指定的本地报告快照；不调用外部模型。",
        inputSchema: {
          type: "object",
          properties: { report_id: { type: "string" } },
          required: ["report_id"],
          additionalProperties: false,
        },
        annotations: { readOnlyHint: true, untrustedContentHint: true },
        async execute(input) {
          if (!input || typeof input.report_id !== "string" || !input.report_id)
            throw Error("需要 report_id");
          const r = await api(
            "report?id=" + encodeURIComponent(input.report_id),
          );
          report = r;
          historyPinned = true;
          view = "report";
          render();
          return {
            id: r.id,
            cutoff: r.cutoff,
            mode: r.mode,
            events: r.events.map((e) => ({ id: e.id, title: e.title })),
          };
        },
      },
      { signal: lifecycle.signal },
    ),
  ).catch(() => {});
}

function present(root) {
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walk.nextNode()) nodes.push(walk.currentNode);
  for (const node of nodes) {
    if (
      node.parentElement.closest(
        "[data-raw],input,textarea,select,script,style,pre,code,svg,.term",
      )
    )
      continue;
    const value = node.parentElement.closest("[data-source-text],.feed-title,#detail-title") ? node.nodeValue : Display.normalize(node.nodeValue);
    node.nodeValue = value;
    if (
      !state.settings?.glossary ||
      node.parentElement.closest("button,a,label,summary")
    )
      continue;
    const regex = /\b(CPI|PPI|GDP|PMI|PCE|FOMC|MLF|SLF|LPR|CNY|CNH|ADR)\b/g;
    if (!regex.test(value)) continue;
    regex.lastIndex = 0;
    const fragment = document.createDocumentFragment();
    let end = 0;
    for (const m of value.matchAll(regex)) {
      fragment.append(document.createTextNode(value.slice(end, m.index)));
      const term = document.createElement("span");
      term.className = "term";
      term.tabIndex = root.closest("#detail") ? -1 : 0;
      if (!root.closest("#detail")) term.setAttribute("role", "button");
      term.dataset.term = m[0];
      term.textContent = m[0];
      term.setAttribute("aria-label", m[0] + "：" + Display.glossary[m[0]][0]);
      fragment.append(term);
      end = m.index + m[0].length;
    }
    fragment.append(document.createTextNode(value.slice(end)));
    node.replaceWith(fragment);
  }
}
function showTerm(key) {
  const entry = Display.glossary[key];
  if (!entry) return;
  hideTooltip();
  $("#glossary-title").textContent = key + " · " + entry[0];
  $("#glossary-body").innerHTML =
    `<p class="muted">${esc(entry[1])}</p><p>${esc(entry[2])}</p>`;
  $("#glossary-dialog").showModal();
}
function hideTooltip() {
  $("#term-tooltip").hidden = true;
  document
    .querySelectorAll(".term[aria-describedby]")
    .forEach((x) => x.removeAttribute("aria-describedby"));
}
function showTooltip(el) {
  const key = el.dataset.term,
    entry = Display.glossary[key];
  if (!entry) return;
  const tip = $("#term-tooltip");
  (el.closest("dialog") || document.body).appendChild(tip);
  tip.textContent = key + " · " + entry[0] + "\n" + entry[1] + "\n" + entry[2];
  tip.hidden = false;
  const bounds = el.getBoundingClientRect();
  tip.style.left =
    Math.max(
      12,
      Math.min(bounds.left, window.innerWidth - tip.offsetWidth - 12),
    ) + "px";
  tip.style.top =
    Math.max(
      12,
      Math.min(bounds.bottom + 8, window.innerHeight - tip.offsetHeight - 12),
    ) + "px";
  el.setAttribute("aria-describedby", "term-tooltip");
}
document.addEventListener("mouseover", (e) => {
  const el = e.target.closest(".term");
  if (el) showTooltip(el);
});
document.addEventListener("mouseout", (e) => {
  if (e.target.closest(".term")) hideTooltip();
});
document.addEventListener("focusin", (e) => {
  const el = e.target.closest(".term");
  if (el && !el.closest("#detail")) showTooltip(el);
});
document.addEventListener("focusout", hideTooltip);
document.addEventListener("scroll", hideTooltip, true);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") hideTooltip();
  const el = e.target.closest(".term");
  if (el && !el.closest("#detail") && ["Enter", " "].includes(e.key)) {
    e.preventDefault();
    showTerm(el.dataset.term);
  }
});
document.addEventListener("change", (e) => {
  if (view==='assets' && (e.target.id==='selection-mode' || e.target.hasAttribute('data-select-asset') || e.target.dataset.field==='market')) {
    readDraft();
    const focusIndex=e.target.dataset.selectAsset;
    render();
    if (focusIndex !== undefined) document.querySelector(`[data-select-asset="${focusIndex}"]`)?.focus({preventScroll:true});
  }
  if (e.target.id==='asset-only-selected') { onlySelected=e.target.checked; filterAssets(); }

  if (
    e.target.id === "calendar-jump" &&
    /^\d{4}-\d{2}-\d{2}$/.test(e.target.value)
  ) {
    calendarAnchor = e.target.value;
    calendarSelection = null;
    updateCalendar();
  }
});
