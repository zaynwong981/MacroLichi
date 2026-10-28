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
  report: "事件日历",
  assets: "关注资产",
  settings: "系统设置",
  history: "历史与复盘",
};
let state,
  report,
  view = ['catalog','housing'].includes(location.hash.slice(1)) ? location.hash.slice(1) : "report",
  draft,
  selectedEvent,
  timer,
  toastTimer;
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
const pct = (v) => (v >= 0 ? "+" : "") + (v * 100).toFixed(2) + "%";
const tags = (a) =>
  `<div class="tagrow">${a.map((x) => `<span class="tag">${esc(x)}</span>`).join("")}</div>`;
const pill = (s, c = "") => `<span class="pill ${{"已公布":"phase-published", "等待数据":"phase-waiting", "待公布":"phase-upcoming"}[s] || c}">${esc(s)}</span>`;
const link = (url, label) =>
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

async function refresh(reset = true) {
  state = await api("state");
  if (reset) report = state.report;
  if (!calendarMode) calendarMode = state.settings?.calendar_view || "week";
  return state;
}
function head(title, sub, actions = "") {
  return `<div class="pagehead"><div><h1>${title}</h1><div class="muted small">${sub}</div></div><div class="actions">${actions}</div></div>`;
}
function generateButton() {
  return `<button class="primary" data-action="generate" ${state.job.status === "running" ? "disabled" : ""}>↻ ${state.job.status === "running" ? "正在更新…" : "更新本期周报"}</button>`;
}
function resetCalendar() {
  calendarAnchor = Display.dayKey(report.cutoff);
  calendarSelection = null;
  calendarReportId = report.id;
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
    if (view === "report") render();
  }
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
        const rows = events.filter((e) => Display.onDay(e, key));
        return `<button class="calendar-cell ${key === today ? "today" : ""} ${calendarMode === "month" && key.slice(0, 7) !== calendarAnchor.slice(0, 7) ? "outside" : ""}" data-calendar-day="${key}" aria-pressed="${calendarSelection === key}" ${key === today ? 'aria-current="date"' : ""} aria-label="${key.replaceAll("-", "/")}，${calendarLoading ? "正在读取" : rows.length + " 个已保存事件"}" ${calendarLoading || calendarError ? "disabled" : ""}><span class="day-number">${calendarMode === "day" ? key.replaceAll("-", "/") : Number(key.slice(8))}${key === today ? "<small>今天</small>" : ""}</span><span class="day-count">${calendarLoading ? "…" : rows.length ? rows.length + " 项" : "—"}</span><span class="day-preview">${rows
          .slice(0, calendarMode === "month" ? 1 : 2)
          .map((e) => `<span>${esc(Display.normalize(e.calendar_summary || e.title))}</span>`)
          .join("")}</span></button>`;
      })
      .join(
        "",
      )}</div><div class="calendar-caption"><span>${calendarError ? esc(calendarError) + ' <button class="textbutton" data-action="calendar-retry">重新读取</button>' : calendarLoading ? "正在读取已保存日程…" : "点击日期查看当日事件 · 空白日期表示没有已保存事件"}</span><span>资料截至 ${date(report.cutoff)}</span></div><p class="small muted calendar-note">展示官方日程、政策与本期精选资讯。精确时刻统一为 GMT+8；仅日期的美国日程沿用来源日期。切换日历不会联网更新。</p></section>`;
}
function eventRows(events) {
  return events
    .map(
      (e) =>
        `<article class="eventrow"><div class="eventdate">${esc(e.start_date && !e.scheduled_at && !e.released_at ? e.start_date.replaceAll("-", "/") + " — " + e.date.slice(5).replace("-", "/") : (Display.eventDay(e) || "待定").replaceAll("-", "/"))}<small>${
          e.released_at || e.scheduled_at
            ? esc(
                date(e.released_at || e.scheduled_at)
                  .split("-")
                  .slice(1)
                  .join("-"),
              )
            : "时刻未确认"
        }</small></div><div><div class="tagrow">${pill(UI.country(e.country), "gray")}${pill(e.display_phase || e.phase, e.phase === "待公布" ? "" : "gray")}</div><h3>${esc(e.title)}</h3><p>${esc(e.source_name)}${e.date_note ? " · " + esc(e.date_note) : ""}</p></div><button data-event="${esc(e.id)}">查看详情</button></article>`,
    )
    .join("");
}
function reportView() {
  const r = report;
  if (!r) return head("事件日历", "从你的关注资产出发", generateButton());
  if (calendarReportId !== r.id) resetCalendar();
  const events = r.events.filter((e) => !e.display_excluded);
  const selected =
    calendarSelection || (calendarMode === "day" ? calendarAnchor : null);
  const list = selected
    ? calendarEvents().filter((e) => Display.onDay(e, selected))
    : calendarEvents();
  return (
    head(
      "从事件，看见关联",
      `报告截止 ${date(r.cutoff)} · ${{all:'全部资产',A:'A 股组合',HK:'港股组合',US:'美股组合',custom:'自定义组合'}[r.profile.selection_mode || 'all']} · ${r.profile.assets.length} 只资产 · ${esc(r.mode)}`,
      `${r.mode.includes("历史") ? pill(r.mode.includes("回放") ? "历史回放" : "历史样例", "amber") : r.id !== state.report?.id ? pill("历史快照", "amber") : ""}<a class="button" href="/api/export?id=${esc(r.id)}">导出 Markdown</a>${generateButton()}`,
    ) +
    (state.job.status === "running"
      ? `<div class="banner job" role="status">${esc(state.job.message)} · 已保存的报告仍可阅读</div>`
      : "") +
    calendarView() +
    `<section id="day-events" tabindex="-1"><div class="sectionhead"><h2>${selected ? selected.replaceAll("-", "/") + " 的事件" : "当前日历事件"}</h2><div class="actions"><span class="small muted">${calendarLoading ? "读取中" : list.length + " 项"}</span>${calendarSelection ? '<button class="textbutton" data-action="calendar-clear">查看当前范围</button>' : ""}</div></div><div class="panel">${calendarLoading ? '<p class="muted">正在读取日程…</p>' : calendarError ? '<p class="muted">日历暂未读取成功，请重试。</p>' : list.length ? eventRows(list) : '<p class="empty-text">该日期范围没有已保存事件，不代表没有宏观事件发生。</p>'}</div></section>
  <div class="sectionhead"><h2>本期重点解读</h2><div class="actions"><span class="small muted">显示 ${showAllPriorities ? events.length : Math.min(3,events.length)} / ${events.length} 项 · 按关注资产关联排序</span>${events.length > 3 ? `<button class="textbutton" data-action="toggle-priorities" aria-expanded="${showAllPriorities}">${showAllPriorities ? '收起' : '展开全部'}</button>` : ''}</div></div>
  <div class="priorities">${events
    .slice(0, showAllPriorities ? events.length : 3)
    .map(
      (e) =>
        `<article class="priority"><div>${pill(UI.country(e.country), "gray")} ${pill(e.display_phase || e.phase)}</div><h3>${esc(e.title)}</h3><p>${esc(e.card_summary || shortSummary(e.analysis.summary))}</p><p class="small muted">关联主题（标签匹配）：${esc([...new Set((e.matches || []).flatMap(a => a.factors || []))].join('、') || '暂无明确主题')}</p><div class="card-bottom">${tags([...new Set(e.matches.map((a) => a.name))])}<button class="textbutton" data-event="${esc(e.id)}">传导路径与证据 →</button></div></article>`,
    )
    .join("") || '<div class="panel"><p class="empty-text">该报告窗口暂无与组合匹配的已保存事件。可切换日期浏览已有资料，或更新本期周报。</p></div>'}</div>
  <section id="report-assets" aria-labelledby="report-assets-title"><div class="sectionhead"><h2 id="report-assets-title">本期关注资产</h2><span class="small muted">证券与房产 · 保存时的关注快照</span></div><div class="columns"><section><div class="sectionhead"><h2>本期关注资产组合</h2><button class="textbutton" data-view="assets">编辑关注资产 →</button></div><div class="panel">${r.profile.assets.map((a) => `<div class="assetmini"><div>${esc(a.name)}<small>${esc(a.id)} · ${esc(a.currency)}</small></div><span class="small muted">${esc({ A: "A 股", HK: "港股", US: "美股" }[a.market])}</span></div>`).join("")}</div>${Housing.reportPanel(r.housing)}<div class="feedback"><span>这份周报对你有帮助吗？</span><button data-rating="useful">有用</button><button data-rating="irrelevant">关联偏弱</button><button data-rating="wrong">有事实错误</button></div></section><aside><div class="sectionhead"><h2>汇率背景</h2>${pill("延迟数据", "gray")}</div>${fxPanel(r.fx)}</aside></div></section>
  <section class="banner boundary"><h2>数据边界</h2><ul>${r.warnings.map((w) => `<li>${esc(w.replace("当前为示例关注组合；宏观暴露标签需你确认。", "当前为示例关注组合；资产关联为初步研究假设。"))}</li>`).join("")}</ul><p>日历读取本地已保存资料，覆盖范围有限；资产关联属于研究假设，不代表经核实的公司业务暴露。</p></section>`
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
        ? `<div><strong>${pct(last.value / first.value - 1)}</strong><small>${n} 个观测间隔</small><small>${esc(first.date.replaceAll("-", "/"))} → ${esc(last.date.replaceAll("-", "/"))}</small><small>人民币${last.value > first.value ? "贬值" : last.value < first.value ? "升值" : "持平"}</small></div>`
        : "";
    })
    .join(
      "",
    )}</div><div class="small muted">${esc((fx.note || "").replace("不是 CNH，也不是人民币中间价；今日读取不代表今日报价。", ""))}</div><div class="divider"></div><div class="small">汇率变化对经营、美元估值和人民币记账的影响需分别判断。</div><div class="small muted">CNY 回报 = (1 + USD 回报) × (期末汇率 / 期初汇率) − 1</div><p class="small">${link(fx.source_url, fx.source_name)}</p></div>`;
}
function selectedAsset(a) {
  const mode=draft.selection_mode || 'all';
  return mode==='all'||mode===a.market||(mode==='custom'&&(draft.selected_ids||[]).includes(a.id));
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
  return head('你的关注资产','管理关注池并选择本期组合；持仓金额和权重仅保存在本机。',
    `<button data-action="add-asset" ${savingAssets?'disabled':''}>＋ 添加证券</button><button class="primary" data-action="save-assets" ${savingAssets?'disabled aria-busy="true"':''}>${savingAssets?'正在保存并刷新…':'保存组合'}</button>`) +
    `<section class="panel"><div class="sectionhead"><h2>自定义关注组合</h2><span class="small muted" id="selection-count">已选 ${selected} / ${draft.assets.length} 只</span></div><div class="formgrid">
    <label>记账币种<select id="base_currency">${['CNY','HKD','USD'].map(x=>`<option ${draft.base_currency===x?'selected':''}>${x}</option>`).join('')}</select></label>
    <label>关注期限<select id="horizon">${horizons.map(([v,n])=>`<option value="${v}" ${draft.horizon===v?'selected':''}>${esc(n)}</option>`).join('')}</select></label>
    <label>资产组合<select id="selection-mode">${[['all','全部资产'],['A','A股市场'],['HK','港股市场'],['US','美股市场'],['custom','自定义组合']].map(([v,n])=>`<option value="${v}" ${draft.selection_mode===v?'selected':''}>${n}</option>`).join('')}</select></label></div>
    <p class="small muted">${custom?'勾选下方标的加入本期组合，至少选择一只。':'按所选市场自动选入；切换自定义组合可逐只勾选。'}未选标的仍保留在关注池。保存后刷新本地重点解读；更新周报可生成模型解读。</p></section>`+
    `<section class="panel asset-filters"><label>查找关注资产<input id="asset-query" value="${esc(assetQuery)}" placeholder="证券代码、名称、市场或行业" maxlength="140"></label><label class="asset-check"><input id="asset-only-selected" type="checkbox" ${onlySelected?'checked':''}> 仅看已选</label><span class="small muted" id="asset-filter-count" role="status"></span></section>`+
    draft.assets.map((a,i)=>`<section class="panel assetedit ${selectedAsset(a)?'':'asset-unselected'}" data-asset-index="${i}"><div class="assethead"><h2>${esc(a.name||'新证券')}</h2><label class="asset-check"><input type="checkbox" data-select-asset="${i}" aria-label="纳入组合：${esc(a.name||a.id||'新证券')}" ${selectedAsset(a)?'checked':''} ${custom?'':'disabled'}> 纳入组合</label></div><div class="formgrid">
    ${[['id','证券代码'],['name','名称'],['industry','行业（选填）']].map(([k,n])=>`<label>${n}<input data-field="${k}" value="${esc(a[k])}" maxlength="140" ${k==='id'&&state.profile.assets.some(x=>x.id===a.id)?'readonly':''}></label>`).join('')}
    <label>市场<select data-field="market">${[['A','A股'],['HK','港股'],['US','美股']].map(([v,n])=>`<option value="${v}" ${a.market===v?'selected':''}>${n}</option>`).join('')}</select></label>
    <label>持仓金额（选填）<span class="unit-input"><input type="number" min="0" step="0.01" data-field="holding" value="${a.holding??''}" aria-label="${esc(a.name||'新证券')}持仓金额"><span data-holding-currency>${{A:'CNY',HK:'HKD',US:'USD'}[a.market]}</span></span></label>
    <label>权重（选填）<span class="unit-input"><input type="number" min="0" max="100" step="0.1" data-field="weight" value="${a.weight??''}" aria-label="${esc(a.name||'新证券')}权重"><span>%</span></span></label>
    </div></section>`).join('');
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
  if (e.target.id === 'asset-query') { assetQuery = e.target.value; filterAssets(); }
});
function readDraft() {
  draft.base_currency=$('#base_currency').value;
  draft.horizon=$('#horizon').value;
  draft.selection_mode=$('#selection-mode').value;
  draft.example=false;
  draft.weight_scope='partial';
  const selected=[];
  document.querySelectorAll('[data-asset-index]').forEach(el=>{
    const a=draft.assets[Number(el.dataset.assetIndex)];
    el.querySelectorAll('[data-field]').forEach(input=>{
      a[input.dataset.field]=['weight','holding'].includes(input.dataset.field)?(input.value===''?null:Number(input.value)):input.value.trim();
    });
    a.currency={A:'CNY',HK:'HKD',US:'USD'}[a.market];
    if(el.querySelector('[data-select-asset]').checked) selected.push(a.id);
  });
  if(draft.selection_mode==='custom') draft.selected_ids=selected;
}
function settingsView() {
  const settings = state.settings || { calendar_view: "week", glossary: true, llm_provider: "ark" };
  const provider = settings.llm_provider || "ark";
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
      )}</select></label><div class="setting-gap" role="presentation"></div><label class="setting-check"><input type="checkbox" id="setting-glossary" ${settings.glossary ? "checked" : ""}> 术语解释：悬停、聚焦或点击虚线词条查看释义</label><p class="small muted">设置保存在本机，重新打开后继续生效。</p></section><section class="panel"><h2>时间与外观</h2><dl><dt>系统时区</dt><dd>北京时间 (GMT+8)</dd><dt>时间格式</dt><dd>YYYY/MM/DD-HH:mm</dd><dt>界面主题</dt><dd>浅灰白 · 荔枝红</dd></dl></section><section class="panel"><h2>服务连接</h2><label>解读模型服务<select id="setting-provider"><option value="deepseek" ${provider === "deepseek" ? "selected" : ""}>DeepSeek（deepseek-flash）</option><option value="ark" ${provider === "ark" ? "selected" : ""}>火山方舟 Agent Plan（ark-code-latest）</option></select></label><div class="setting-gap" role="presentation"></div><dl><dt>DeepSeek</dt><dd>${state.credentials.deepseek ? "已配置" : "未配置"}</dd><dt>火山引擎 Agent Plan</dt><dd>${state.credentials.ark ? "已配置" : "未配置"}</dd><dt>Tushare</dt><dd>${state.credentials.tushare ? "已配置" : "未配置"}</dd></dl><p class="small muted">模型服务在下次生成解读时生效。配置状态不代表当前网络连通。密钥仅由本机后端读取，页面不展示密钥。</p></section><section class="panel"><h2>数据与隐私</h2><p>研究资料与关注资产保存在本机。生成解读时会向所选模型服务（DeepSeek 或火山引擎）发送证券代码、名称、关联主题和事件摘要，不发送权重或持仓金额。</p><p class="small muted">日历切换与阅读设置不会触发模型调用。每日自动更新暂未开放。</p></section></div>`
  );
}
function historyView() {
  return (
    head(
      "留住当时的判断",
      "报告内容和组合快照保存后不覆盖；历史回放只读取截止时刻前已有资料。",
    ) +
    `<div class="panel"><div class="actions replay-controls"><label>回放截止时间（北京时间）<input id="replay-cutoff" type="datetime-local"></label><button data-action="replay">生成历史回放</button></div><p class="notice">已保存 ${state.feedback?.length || 0} 条评价。回放使用当前关注组合，不会补抓今天的数据；早于首次采集的时刻通常只有标记过的历史样例。</p></div><div class="panel">${state.history.map((r) => `<div class="historyrow"><div><h3>${esc(Display.dayKey(r.cutoff).replaceAll("-", "/"))} 周报</h3><span class="small muted">${esc(r.mode)} · ${r.event_count} 项 · 保存 ${date(r.created_at)} · ${esc(r.id.slice(0,8))}</span><p class="small muted">${esc(({all:'全部资产',A:'A股',HK:'港股',US:'美股',custom:'自定义组合'})[r.selection_mode] || '组合快照')} · ${(r.asset_names || []).length} 只：${esc((r.asset_names || []).join('、'))}</p></div><div class="actions"><button data-report="${esc(r.id)}">打开快照</button><a href="/api/export?id=${esc(r.id)}">Markdown ↓</a></div></div>`).join("")}</div>`
  );
}
function render() {
  hideTooltip();
  if (view === "report" && report) {
    if (calendarReportId !== report.id) resetCalendar();
    void loadCalendar();
  }
  document
    .querySelectorAll(".nav")
    .forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $("#breadcrumb").textContent = names[view];
  $("#main").innerHTML = {
    housing: Housing.view,
    catalog: Catalog.view,
    report: reportView,
    assets: assetsView,
    settings: settingsView,
    history: historyView,
  }[view]();
  if (state.demo_mode) {
    const banner = document.createElement('p');
    banner.className = 'notice';
    banner.setAttribute('role', 'status');
    banner.textContent = '离线合成体验 · 固定样例日期 2026年9月 · 不连接模型或数据源 · 不是真实行情，请使用虚构金额。';
    $('#main').prepend(banner);
  }
  present($("#main"));
  UI.enhanceSelects($("#main"));
  if (view === "catalog") Catalog.mount($("#main"));
  if (view === "housing") Housing.mount($("#main"),api,async (saved)=>{
    if(saved) {state.report=report=saved.report;}
    await refresh(true);
  },toast);
  if (view === "assets") filterAssets();
}
function field(label, value) {
  return `<div><span>${label}</span><strong>${esc(value ?? "未提供")}</strong></div>`;
}
function detail(e) {
  selectedEvent = e;
  $("#detail-body").innerHTML =
    `<div class="dialoghead"><div><div class="small muted">事件档案 · ${esc(e.country)} · ${esc(e.analysis_status)}</div><h2 id="detail-title">${esc(e.title)}</h2></div><button data-action="close" aria-label="关闭事件详情">✕</button></div><div class="dialogcontent">${pill(e.display_phase || e.phase)} ${pill(e.fact_status, "gray")}<h4>事实与时间</h4><div class="facts">${field("官方日程", e.scheduled_at ? date(e.scheduled_at) : date(e.date))}${field("会期 / 生效时间", e.start_date ? e.start_date.replaceAll("-", "/") + " 至 " + e.date.replaceAll("-", "/") + "（来源当地日期）" : date(e.effective_at))}${field("公布时间", date(e.released_at))}${field("资料可得时间", date(e.known_at))}${field("实际值 / 单位", e.actual == null ? "未提供" : e.actual + " " + e.unit)}${field("数量 / 利率 / 到期量", (e.amount ?? "缺失") + " / " + (e.rate ?? "缺失") + " / " + (e.maturity ?? "缺失"))}${field("日程确认状态", e.timing_status || { minute: "精确到分钟", date: "仅日期", unknown: "待确认" }[e.precision] || "待确认")}${field("实际与预期差", e.surprise == null ? "不可计算" : e.surprise + " " + e.unit)}${field("统计期 / 口径", (e.reference || "未提供") + (e.basis ? " · " + e.basis : ""))}${field("预期类型 / 数值", e.forecast ? e.forecast.type + " · " + e.forecast.value : "无一致预期快照")}${field("预期来源 / 捕获时间", e.forecast ? e.forecast.source + " · " + date(e.forecast.captured_at) : "未提供")}</div><details data-raw><summary>查看来源正文（清洗版）</summary><div class="quote">${esc(e.quote_clean ?? e.quote)}</div><p class="small muted">已清理网页标签与工具文案；完整采集响应保存在本机，正文摘录不等于完整原文。</p></details><p class="small">${link(e.source_url, e.source_is_documentation ? e.source_name + ' · 接口说明（无原文链接）' : e.source_name)}</p><p class="small muted">${esc(e.source_note || "")}</p>${e.conflicting_sources ? `<h4>冲突来源</h4>${e.conflicting_sources.map((s) => `<p>${link(s.source_url, s.source_name || "来源")} · ${esc(s.quote)}</p>`).join("")}` : ""}<h4>与组合的关联依据</h4><p class="small muted">以下为证券标签与事件主题的交集，不代表公司业务已核验。</p>${e.matches.map(a => `<p class="small">${esc(a.name)}：${esc((a.factors || []).join("、") || "暂无明确主题")}</p>`).join("")}<h4>条件解读</h4><p class="small muted">分析证据强度：${esc(e.evidence_strength || "不足")} · ${esc(e.evidence_reason || "未经因果验证的条件框架")}${e.related_weight == null || report.profile.assets.some(a => e.matches.some(m => m.id===a.id) && a.weight == null) ? "" : " · 已录入关联权重 " + e.related_weight + "%（仅声明范围内；不同主题不可相加）"}</p><p>${esc(e.analysis.summary)}</p>${e.analysis.paths.map((p) => `<div class="path">${tags(p.asset_ids.map((id) => report.profile.assets.find((a) => a.id === id)?.name || id))}<div>${esc(p.mechanism)}</div><div class="counter">相反条件 · ${esc(p.counter)}</div></div>`).join("")}<h4>接下来观察</h4>${e.analysis.watch.map((w) => `<p>${esc(w)}</p>`).join("") || '<p class="muted">暂无专项观察条件。</p>'}<h4>公布后的市场观察</h4>${e.market_responses.length ? e.market_responses.map((p) => `<p class="small">${esc(p.asset_id)} · ${esc(p.from)} → ${esc(p.to)} · ${pct(p.change)} · ${esc(p.adjustment)}<br>${p.source_url ? link(p.source_url, p.source_name || "行情来源") : ""}<br><span class="muted">${esc(p.note)}</span></p>`).join("") : '<p class="muted small">等待可得、口径一致的事件前后收盘数据。港股原始价格未通过除权校验时不计算变化。</p>'}${
      report.events.some((x) => x.id === e.id)
        ? `<div class="feedback"><span>评价这张卡片</span>${[
            ["useful", "有用"],
            ["irrelevant", "关联偏弱"],
            ["wrong", "需核验"],
          ]
            .map(
              ([v, n]) =>
                `<button data-rating="${v}" data-feedback-event="${esc(e.id)}">${n}</button>`,
            )
            .join("")}</div>`
        : ""
    }<h4>版本轨迹 · ${e.versions.length} 个</h4>${e.versions.map((v) => `<details><summary class="small">${date(v.known_at)} · ${esc(v.fact_status)} · ${esc(v.version.slice(0, 8))}</summary><pre data-raw>${esc(JSON.stringify(v, null, 2))}</pre></details>`).join("")}<div class="notice">关联依据由系统根据已保存的证券资料或市场生成，仅作研究假设；尚未识别的同公司跨市场证券可能重复计入。</div><button data-action="generate">↻ 更新来源与本期周报</button></div>`;
  present($("#detail-body"));
  if (!$("#detail").open) $("#detail").showModal();
}
async function polling() {
  clearTimeout(timer);
  try {
    state.job = await api('job');
    pollFailures = 0;
    const banner = $('.banner.job');
    if (banner) banner.textContent = state.job.message + ' · 已保存的报告仍可阅读';
    if (state.job.status === 'running') timer = setTimeout(polling, 2000);
    else {
      // Keep retrying the final state refresh even if the job already ended.
      await refresh(view === 'report');
      if (view === 'report' || view === 'history') render();
      toast(state.job.message);
    }
  } catch (e) {
    pollFailures++;
    if (pollFailures === 1) toast(e.message + '；页面将自动重试任务状态');
    const banner = $('.banner.job');
    if (banner) banner.textContent = '连接暂时中断，正在重试；已有报告仍可阅读';
    timer = setTimeout(polling, Math.min(10000, 2000 * pollFailures));
  }
}
let starting = false;
async function start(body = {}) {
  if (starting || state.job.status === 'running') return;
  starting = true;
  try {
    state.job = await api('generate', body);
    render();
    timer = setTimeout(polling, 1500);
  } finally { starting = false; }
}
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("button,[data-view],[data-term]");
  if (!b) return;
  try {
    if (savingAssets) { toast('正在保存组合并刷新首页，请稍候'); return; }
    if (b.dataset.term) {
      showTerm(b.dataset.term);
      return;
    }
    if (b.dataset.calendarMode) {
      if (calendarSelection) calendarAnchor = calendarSelection;
      calendarMode = b.dataset.calendarMode;
      calendarSelection = null;
      render();
      return;
    }
    if (b.dataset.calendarBound) {
      const target = calendarData?.bounds?.[b.dataset.calendarBound];
      if (target) {
        calendarAnchor = target;
        calendarSelection = target;
        render();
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
      render();
      return;
    }
    if (b.dataset.calendarDay) {
      calendarSelection = b.dataset.calendarDay;
      render();
      $("#day-events").focus({ preventScroll: true });
      $("#day-events").scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }
    if (b.dataset.view) {
      if (!state) { toast("正在读取本地资料，请稍候"); return; }
      if (view === "assets") readDraft();
      view = b.dataset.view;
      history.replaceState(null,'', ['catalog','housing'].includes(view) ? '#'+view : location.pathname);
      if (view === "report") report = state.report;
      render();
      window.scrollTo({top:0, behavior:'instant'});
      $('#main').focus({preventScroll:true});
      return;
    }
    if (b.dataset.event) {
      detail(
        calendarEvents().find((e) => e.id === b.dataset.event) ||
          report.events.find((e) => e.id === b.dataset.event),
      );
      return;
    }
    if (b.dataset.report) {
      report = await api("report?id=" + encodeURIComponent(b.dataset.report));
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
      toast("评价已保存，用于四周使用复盘");
      return;
    }
    switch (b.dataset.action) {
      case "retry-load":
        await refresh(); render(); if (state.job.status === 'running') polling();
        break;
      case "toggle-priorities":
        showAllPriorities = !showAllPriorities; render();
        $('[data-action="toggle-priorities"]')?.focus({preventScroll:true});
        break;
      case "help":
        $("#help").showModal();
        break;
      case "close-help":
        $("#help").close();
        break;
      case "close-glossary":
        $("#glossary-dialog").close();
        break;
      case "calendar-today":
        calendarAnchor = Display.dayKey(new Date());
        calendarSelection = null;
        render();
        break;
      case "calendar-clear":
        calendarSelection = null;
        render();
        break;
      case "calendar-retry":
        calendarKey = null;
        render();
        break;
      case "save-settings": {
        await api("settings", {
          calendar_view: $("#setting-calendar").value,
          glossary: $("#setting-glossary").checked,
          llm_provider: $("#setting-provider")?.value || "deepseek",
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
      case "generate":
        await start();
        break;
      case "add-asset":
        readDraft();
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
        render();
        $('.assetedit input[data-field="id"]')?.focus();
        break;
      case "save-assets": {
        if (savingAssets) break;
        readDraft();
        savingAssets = true;
        // Freeze the form until the exact submitted portfolio/report returns.
        const controls = [...document.querySelectorAll('#main input, #main select, #main button')];
        const disabled = controls.map(control => control.disabled);
        controls.forEach(control => { control.disabled = true; });
        b.textContent = '正在保存并刷新…';
        b.setAttribute('aria-busy', 'true');
        try {
          const saved = await api("profile", { ...draft, simplified: true, refresh_report: true, include_report: true });
          state.profile = saved.profile;
          state.report = report = saved.report;
          state.history = [{id:report.id,created_at:report.created_at,cutoff:report.cutoff,mode:report.mode,event_count:report.events.length,selection_mode:report.profile.selection_mode,asset_names:report.profile.assets.map(a=>a.name)}, ...state.history.filter(r => r.id!==report.id)];
          draft = structuredClone(saved.profile);
          view = 'report';
          location.hash = '';
          render();
          window.scrollTo({top:0, behavior:'instant'});
          $('#main').focus({preventScroll:true});
          toast(`已保存 ${report.profile.assets.length} 只资产，首页已刷新为本地观察框架；需要模型解读时点击「更新本期周报」`);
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
        await start({ cutoff: value + ":00+08:00" });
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
    if (state.job.status === "running") polling();
  })
  .catch((e) => {
    $('#main').innerHTML = `<div class="panel"><p>无法读取本地服务：${esc(e.message)}</p><button data-action="retry-load">重新连接</button></div>`;
  });

window.addEventListener('hashchange',()=>{
  if(!state)return;
  if(view==='assets')readDraft();
  view=['catalog','housing'].includes(location.hash.slice(1))?location.hash.slice(1):'report';
  if(view==='report')report=state.report;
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
    const value = Display.normalize(node.nodeValue);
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
      term.tabIndex = 0;
      term.setAttribute("role", "button");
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
  if (el) showTooltip(el);
});
document.addEventListener("focusout", hideTooltip);
document.addEventListener("scroll", hideTooltip, true);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") hideTooltip();
  const el = e.target.closest(".term");
  if (el && ["Enter", " "].includes(e.key)) {
    e.preventDefault();
    showTerm(el.dataset.term);
  }
});
document.addEventListener("change", (e) => {
  if (view==='assets' && (e.target.id==='selection-mode' || e.target.hasAttribute('data-select-asset') || e.target.dataset.field==='market')) {
    const oldMode=draft.selection_mode;
    const previous=draft.assets.filter(selectedAsset).map(a=>a.id);
    readDraft();
    if (e.target.id==='selection-mode'&&draft.selection_mode==='custom'&&oldMode!=='custom') draft.selected_ids=previous;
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
    render();
  }
});
