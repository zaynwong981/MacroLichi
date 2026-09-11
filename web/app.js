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
const factors = ["中国利率", "中国需求", "美元利率", "人民币汇率", "风险偏好"];
const names = {
  report: "本期周报",
  assets: "关注资产",
  watches: "观察任务",
  history: "历史与复盘",
  sources: "数据与导入",
};
let state,
  report,
  view = "report",
  draft,
  selectedEvent,
  timer,
  toastTimer;
const date = (v) =>
  v
    ? new Date(v).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false,
      })
    : "未提供";
const pct = (v) => (v >= 0 ? "+" : "") + (v * 100).toFixed(2) + "%";
const tags = (a) =>
  `<div class="tagrow">${a.map((x) => `<span class="tag">${esc(x)}</span>`).join("")}</div>`;
const pill = (s, c = "") => `<span class="pill ${c}">${esc(s)}</span>`;
const link = (url, label) =>
  `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" class="inline-link">${esc(label)} ↗</a>`;
function toast(msg) {
  $("#toast").textContent = msg;
  $("#toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("#toast").classList.remove("show"), 4500);
}
async function api(path, body) {
  const res = await fetch(
    "/api/" + path,
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Macro-Token": state.csrf,
          },
          body: JSON.stringify(body),
        },
  );
  const x = await res.json();
  if (!res.ok) throw Error(x.error || "请求失败");
  return x;
}
async function refresh(reset = true) {
  state = await api("state");
  if (reset) report = state.report;
  $("#watchcount").textContent =
    state.watches.filter((w) => w.status === "open").length || "";
  return state;
}
function head(title, sub, actions = "") {
  return `<div class="pagehead"><div><div class="eyebrow">MACRO / PERSONAL RESEARCH</div><h1>${title}</h1><div class="muted small">${sub}</div></div><div class="actions">${actions}</div></div>`;
}
function generateButton() {
  return `<button class="primary" data-action="generate" ${state.job.status === "running" ? "disabled" : ""}>↻ ${state.job.status === "running" ? "正在更新…" : "更新本期周报"}</button>`;
}
function reportView() {
  const r = report;
  if (!r) return head("本期周报", "从你的关注资产出发", generateButton());
  const events = r.events,
    upcoming = events.filter((e) => e.phase === "待公布");
  return (
    head(
      "这一周，关注什么",
      `${esc(r.cutoff.slice(0, 10))} — ${esc(r.until.slice(0, 10))} · 截止 ${date(r.cutoff)}（北京时间）`,
      `${r.id !== state.report.id ? pill("历史快照", "amber") : ""}${pill(r.mode, r.mode.includes("历史") ? "amber" : "")}<a class="export" href="/api/export?id=${esc(r.id)}"><button>↓ 导出 Markdown</button></a>${generateButton()}`,
    ) +
    (state.job.status === "running"
      ? `<div class="banner job" role="status">◌ ${esc(state.job.message)} · 旧报告仍可阅读</div>`
      : "") +
    `<div class="banner"><strong>数据边界</strong><ul>${r.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></div><div class="metrics"><div class="metric"><strong>${upcoming.length}</strong> 未来事件<div class="muted">未来 7 天 · 不完整日历</div></div><div class="metric"><strong>${r.profile.assets.length}</strong> 关注证券<div class="muted">${new Set(r.profile.assets.map((a) => a.issuer)).size} 个发行人 · A / H / 中概</div></div><div class="metric"><strong>${state.watches.filter((w) => w.status === "open").length}</strong> 当前观察<div class="muted">跨周保留 · 待完成任务</div></div></div><div class="sectionhead"><h2>优先读这 ${Math.min(events.length, 3)} 件事</h2><span class="muted small">按资产关联排序 · 标签${r.profile.assets.every((a) => a.confirmed) ? "已确认" : "待核验"}</span></div><div class="priorities">${events
      .slice(0, 3)
      .map(
        (e, i) =>
          `<article class="priority"><span class="rank">0${i + 1}</span><div>${pill(e.country === "CN" ? "中国" : "美国", "gray")} ${pill(e.phase, e.phase === "待公布" ? "" : "amber")}</div><h3>${esc(e.title)}</h3><p>${esc(e.analysis.summary)}</p><div class="card-bottom">${tags([...new Set(e.matches.map((a) => a.name))])}<button class="textbutton" data-event="${esc(e.id)}">查看传导路径与证据 →</button></div></article>`,
      )
      .join("")}</div>
<div class="columns"><section><div class="sectionhead"><h2>事件时间线</h2><span class="small muted">${r.candidate_count} 个相关候选 · 展示 ${events.length} 项</span></div><div class="panel">${
      events.length
        ? events
            .slice()
            .sort((a, b) => (a.date || "z").localeCompare(b.date || "z"))
            .map(
              (e) =>
                `<article class="eventrow"><div class="eventdate">${esc((e.date || "待定").slice(5).replace("-", "/"))}<small>${e.scheduled_at ? esc(new Date(e.scheduled_at).toLocaleTimeString("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit" })) + " 北京" : "时刻未确认"}</small></div><div><h3>${esc(e.title)}</h3><p>${esc(e.source_name)} · ${esc(e.phase)} · ${e.versions.length} 个版本</p>${tags(e.factors)}</div><button data-event="${esc(e.id)}">展开 ↗</button></article>`,
            )
            .join("")
        : "没有符合当前窗口的已保存事件。"
    }</div>${
      state.watches.filter((w) => w.status === "open").length
        ? `<div class="sectionhead"><h2>当前跨周跟踪</h2><button class="textbutton" data-view="watches">管理观察 →</button></div><div class="panel">${state.watches
            .filter((w) => w.status === "open")
            .map(
              (w) =>
                `<div class="watchitem"><span>${esc(w.text)}</span><button data-versions="${esc(w.event_id)}">新证据</button></div>`,
            )
            .join("")}</div>`
        : ""
    }<div class="feedback"><span>这份周报对你有帮助吗？</span><button data-rating="useful">有用</button><button data-rating="irrelevant">关联偏弱</button><button data-rating="wrong">有事实错误</button></div><div class="run"><span>模型 ${esc(r.run.returned_model || "未调用 / 降级")}</span><span>${r.run.duration_seconds ?? "—"} 秒</span><span>${r.run.usage?.total_tokens ?? "—"} tokens</span><span>费用：${r.run.cost_estimate == null ? "待账单核验" : "≤ $" + esc(r.run.cost_estimate) + "（报价估算）"}</span></div></section><aside class="rightcol"><div><div class="sectionhead"><h2>汇率背景</h2>${pill("延迟数据", "gray")}</div>${fxPanel(r.fx)}</div><div><div class="sectionhead"><h2>本期关注组合</h2><button class="textbutton" data-view="assets">编辑 →</button></div><div class="panel">${r.profile.assets.map((a) => `<div class="assetmini"><div>${esc(a.name)}<small>${esc(a.id)} · ${esc(a.currency)}</small></div><span class="small muted">${esc(a.market)}${a.confirmed ? "" : " · 假设"}</span></div>`).join("")}</div></div></aside></div>`
  );
}
function fxPanel(fx) {
  if (!fx)
    return '<div class="panel muted small">当前报告没有截止时刻前可得的 USD/CNY 快照。USD/CNH 未接入。</div>';
  const a = fx.series,
    last = a[a.length - 1];
  const vals = a.map((x) => x.value),
    min = Math.min(...vals),
    max = Math.max(...vals);
  const points = vals
    .map(
      (v, i) =>
        `${(i / (vals.length - 1)) * 240},${60 - ((v - min) / (max - min || 1)) * 53}`,
    )
    .join(" ");
  return `<div class="panel"><div class="small muted">USD / CNY · 美元兑人民币</div><div class="fxnumber">${last.value.toFixed(4)}</div><div class="small muted">最新观测 ${esc(last.date)}</div><svg class="chart" viewBox="0 0 240 65" role="img" aria-label="最近六十一个观测的美元兑人民币走势"><polyline points="${points}"/></svg><div class="fxgrid">${[
    5, 20,
  ]
    .map((n) => {
      const first = a[a.length - 1 - n];
      return first
        ? `<div><strong>${pct(last.value / first.value - 1)}</strong><small>${n} 个观测间隔</small><small>${esc(first.date)} → ${esc(last.date)}</small><small>人民币${last.value > first.value ? "贬值" : last.value < first.value ? "升值" : "持平"}</small></div>`
        : "";
    })
    .join(
      "",
    )}</div><div class="small muted">${esc(fx.note)}</div><div class="divider"></div><div class="small">汇率变化对经营、美元估值和人民币记账的影响需分别判断。</div><div class="small muted">CNY 回报 = (1 + USD 回报) × (期末汇率 / 期初汇率) − 1</div><p class="small">${link(fx.source_url, fx.source_name)}</p></div>`;
}
function assetsView() {
  if (!draft) draft = structuredClone(state.profile);
  return (
    head(
      "你的关注资产",
      "最多 10 个证券；权重可留空。暴露标签用于关联排序，不代表经核实的收入或成本结构。",
      '<button data-action="add-asset">＋ 添加证券</button><button class="primary" data-action="save-assets">保存组合</button>',
    ) +
    `<div class="banner">生成解释时，会向 DeepSeek 发送证券代码、名称、暴露标签和事件摘要。密钥仅在本机后端读取；不发送权重或持仓金额。</div><div class="panel"><div class="formgrid"><label>记账币种<select id="base_currency">${["CNY", "HKD", "USD"].map((x) => `<option ${draft.base_currency === x ? "selected" : ""}>${x}</option>`).join("")}</select></label><label>权重范围<select id="weight_scope">${[
      ["watchlist", "仅关注列表"],
      ["partial", "部分持仓"],
      ["full", "完整组合"],
    ]
      .map(
        ([v, n]) =>
          `<option value="${v}" ${draft.weight_scope === v ? "selected" : ""}>${n}</option>`,
      )
      .join(
        "",
      )}</select></label><label>关注期限<select id="horizon">${["1–4 周", "1–3 个月", "长期关注"].map((x) => `<option ${draft.horizon === x ? "selected" : ""}>${x}</option>`).join("")}</select></label><label>示例组合<input id="example" type="checkbox" ${draft.example ? "checked" : ""}> 保留示例标识</label></div></div>${draft.assets
      .map(
        (a, i) =>
          `<section class="panel assetedit" data-asset-index="${i}"><div class="assethead"><h2>${esc(a.name || "新证券")}</h2><button data-remove="${i}" class="textbutton danger">移除</button></div><div class="formgrid">${[
            ["id", "证券代码"],
            ["name", "名称"],
            ["issuer", "发行人标识（同公司共用）"],
            ["industry", "行业（选填）"],
            ["exposure_basis", "暴露依据 / 核验笔记（选填）"],
          ]
            .map(
              ([k, n]) =>
                `<label>${n}<input data-field="${k}" value="${esc(a[k])}" maxlength="140"></label>`,
            )
            .join("")}<label>市场<select data-field="market">${[
            ["A", "A 股"],
            ["HK", "港股"],
            ["US", "中概股"],
          ]
            .map(
              ([v, n]) =>
                `<option value="${v}" ${a.market === v ? "selected" : ""}>${n}</option>`,
            )
            .join(
              "",
            )}</select></label><label>权重 %（选填）<input type="number" min="0" max="100" step="0.1" data-field="weight" value="${a.weight ?? ""}"></label><label>标签核验<input data-field="confirmed" type="checkbox" ${a.confirmed ? "checked" : ""}> 我已确认这些暴露标签</label></div><div class="checks">${factors.map((f) => `<label><input type="checkbox" data-factor="${f}" ${a.factors.includes(f) ? "checked" : ""}> ${f}</label>`).join("")}</div></section>`,
      )
      .join("")}`
  );
}
function readDraft() {
  draft.base_currency = $("#base_currency").value;
  draft.horizon = $("#horizon").value;
  draft.weight_scope = $("#weight_scope").value;
  draft.example = $("#example").checked;
  document.querySelectorAll("[data-asset-index]").forEach((el) => {
    const a = draft.assets[Number(el.dataset.assetIndex)];
    el.querySelectorAll("[data-field]").forEach(
      (input) =>
        (a[input.dataset.field] =
          input.type === "checkbox"
            ? input.checked
            : input.dataset.field === "weight"
              ? input.value === ""
                ? null
                : Number(input.value)
              : input.value.trim()),
    );
    a.currency = { A: "CNY", HK: "HKD", US: "USD" }[a.market];
    a.factors = [...el.querySelectorAll("[data-factor]:checked")].map(
      (x) => x.dataset.factor,
    );
  });
}
function watchesView() {
  return (
    head(
      "把判断变成观察",
      "任务跨周保留。完成后记录结果，再回看当时的事件证据。",
    ) +
    (state.watches.length
      ? state.watches
          .map(
            (w) =>
              `<article class="panel watchrow"><div class="actions">${pill({ open: "进行中", done: "已完成", paused: "已暂停" }[w.status], w.status === "open" ? "" : "gray")}<span class="small muted">更新于 ${date(w.updated_at)}</span></div><p>${esc(w.text)}</p><label>观察笔记（随状态一起保存）<textarea data-watch-note="${esc(w.id)}" maxlength="2000" rows="2">${esc(w.note || "")}</textarea></label><div class="actions"><button data-watch-id="${esc(w.id)}" data-status="${w.status === "done" ? "open" : "done"}">${w.status === "done" ? "重新打开" : "标记完成"}</button><button data-watch-id="${esc(w.id)}" data-status="${w.status === "paused" ? "open" : "paused"}">${w.status === "paused" ? "恢复观察" : "暂停"}</button><button class="textbutton" data-versions="${esc(w.event_id)}">查看事件版本 →</button></div></article>`,
          )
          .join("")
      : '<div class="empty">还没有观察任务。打开事件卡片，将需要跟踪的条件加入观察。</div>')
  );
}
function historyView() {
  return (
    head(
      "留住当时的判断",
      "报告内容和组合快照保存后不覆盖；历史回放只读取截止时刻前已有资料。",
    ) +
    `<div class="panel"><div class="actions"><label>回放截止时间（北京时间）<input id="replay-cutoff" type="datetime-local"></label><button data-action="replay">生成历史回放</button></div><p class="notice">已保存 ${state.feedback?.length || 0} 条评价。回放使用当前关注组合，不会补抓今天的数据；早于首次采集的时刻通常只有标记过的历史样例。</p></div><div class="panel">${state.history.map((r) => `<div class="historyrow"><div><h3>${esc(r.cutoff.slice(0, 10))} 周报</h3><span class="small muted">${esc(r.mode)} · ${r.event_count} 项 · 保存 ${date(r.created_at)}</span></div><div class="actions"><button data-report="${esc(r.id)}">打开快照</button><a href="/api/export?id=${esc(r.id)}">Markdown ↓</a></div></div>`).join("")}</div>`
  );
}
function sourcesView() {
  return (
    head(
      "数据有出处，缺口可见",
      "联网更新只拉取有限窗口；成功读取不代表完整覆盖或内容已核实。",
      generateButton(),
    ) +
    `<div class="columns"><section class="panel"><h2>连接与最近读取</h2><p class="small muted">DeepSeek ${state.credentials.deepseek ? "已配置" : "未配置"} · Tushare ${state.credentials.tushare ? "已配置" : "未配置"}</p>${state.sources.map((s) => `<div class="statusbox"><div><strong>${esc(s.name)}</strong><div class="small muted">${esc(s.detail) + (s.last_success_at ? " · 上次成功 " + date(s.last_success_at) : "")}</div><div class="small muted">${date(s.checked_at)}</div></div><div>${pill(s.status === "ok" ? "已读取 " + s.count + " 条" : s.status === "empty" ? "窗口内无相关记录" : "更新失败", s.status === "ok" ? "" : "amber")}</div></div>`).join("") || "<p>尚未联网采集。</p>"}<p class="notice">港股未复权价格仅保存为原始行情，不生成可能受除权影响的事件收益。中概股以及港股限频时使用 Yahoo 公开补充。新闻原文缓存仅在本机。</p></section><section class="panel"><h2>补充事件或行情</h2><p class="small muted">JSON / CSV，最大 2 MB。事件必须含来源和资料可得时间；人工导入会单独标识。</p><label>数据类型<select id="import-type"><option value="events">宏观事件</option><option value="prices">收盘行情</option></select></label><label>选择文件<input id="import-file" type="file" accept=".json,.csv"></label><button class="primary" data-action="import">导入并校验</button><p class="small"><a href="/api/example?type=events">事件 JSON 示例 ↓</a><br><a href="/api/example?type=prices">行情 CSV 示例 ↓</a></p><div class="divider"></div><h3>事件后更新</h3><p class="small muted">更新周报会重新采集事件。尚未有结构化实际值的事件显示“等待数据”；可导入同一 ID 的公布值或修订值，保留旧版本。导入后到历史页按当前时间生成回放以查看。</p></section></div>`
  );
}
function render() {
  document
    .querySelectorAll(".nav")
    .forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $("#breadcrumb").textContent = names[view];
  $("#main").innerHTML = {
    report: reportView,
    assets: assetsView,
    watches: watchesView,
    history: historyView,
    sources: sourcesView,
  }[view]();
}
function field(label, value) {
  return `<div><span>${label}</span><strong>${esc(value ?? "未提供")}</strong></div>`;
}
function detail(e) {
  selectedEvent = e;
  $("#detail-body").innerHTML =
    `<div class="dialoghead"><div><div class="small muted">事件档案 · ${esc(e.country)} · ${esc(e.analysis_status)}</div><h2 id="detail-title">${esc(e.title)}</h2></div><button data-action="close" aria-label="关闭事件详情">✕</button></div><div class="dialogcontent">${pill(e.phase)} ${pill(e.fact_status, "gray")}<h4>事实与时间</h4><div class="facts">${field("官方日程（原时区）", e.scheduled_at || e.date || "时间待定")}${field("会期 / 生效时间", e.start_date ? e.start_date + " 至 " + e.date : e.effective_at || "未提供")}${field("公布时间", e.released_at)}${field("资料可得时间", e.known_at)}${field("实际值 / 单位", e.actual == null ? "未提供" : e.actual + " " + e.unit)}${field("数量 / 利率 / 到期量", (e.amount ?? "缺失") + " / " + (e.rate ?? "缺失") + " / " + (e.maturity ?? "缺失"))}${field("日程确认状态", e.timing_status || e.precision)}${field("实际与预期差", e.surprise == null ? "不可计算" : e.surprise + " " + e.unit)}${field("统计期 / 口径", e.reference + (e.basis ? " · " + e.basis : ""))}${field("预期类型 / 数值", e.forecast ? e.forecast.type + " · " + e.forecast.value : "无一致预期快照")}${field("预期来源 / 捕获时间", e.forecast ? e.forecast.source + " · " + e.forecast.captured_at : "未提供")}</div><div class="quote">${esc(e.quote)}</div><p class="small">${link(e.source_url, e.source_name)}</p><p class="small muted">${esc(e.source_note || "")}</p>${e.conflicting_sources ? `<h4>冲突来源</h4>${e.conflicting_sources.map((s) => `<p>${link(s.source_url, s.source_name || "来源")} · ${esc(s.quote)}</p>`).join("")}` : ""}<h4>条件解读</h4><p class="small muted">分析证据强度：${esc(e.evidence_strength || "不足")} · ${esc(e.evidence_reason || "未经因果验证的条件框架")}${e.related_weight == null ? "" : " · 已录入关联权重 " + e.related_weight + "%（仅声明范围内；不同主题不可相加）"}</p><p>${esc(e.analysis.summary)}</p>${e.analysis.paths.map((p) => `<div class="path">${tags(p.asset_ids.map((id) => report.profile.assets.find((a) => a.id === id)?.name || id))}<div>${esc(p.mechanism)}</div><div class="counter">相反条件 · ${esc(p.counter)}</div></div>`).join("")}<h4>接下来观察</h4>${e.analysis.watch.map((w, i) => `<div class="watchitem"><span>${esc(w)}</span><button data-add-watch="${i}" ${state.watches.some((x) => x.event_id === e.id && x.text === w) ? "disabled" : ""}>${state.watches.some((x) => x.event_id === e.id && x.text === w) ? "已保存" : "＋ 加入观察"}</button></div>`).join("")}<h4>公布后的市场观察</h4>${e.market_responses.length ? e.market_responses.map((p) => `<p class="small">${esc(p.asset_id)} · ${esc(p.from)} → ${esc(p.to)} · ${pct(p.change)} · ${esc(p.adjustment)}<br>${p.source_url ? link(p.source_url, p.source_name || "行情来源") : ""}<br><span class="muted">${esc(p.note)}</span></p>`).join("") : '<p class="muted small">等待可得、口径一致的事件前后收盘数据。港股原始价格未通过除权校验时不计算变化。</p>'}<div class="feedback"><span>评价这张卡片</span>${[
      ["useful", "有用"],
      ["irrelevant", "关联偏弱"],
      ["wrong", "需核验"],
    ]
      .map(
        ([v, n]) =>
          `<button data-rating="${v}" data-feedback-event="${esc(e.id)}">${n}</button>`,
      )
      .join(
        "",
      )}</div><h4>版本轨迹 · ${e.versions.length} 个</h4>${e.versions.map((v) => `<details><summary class="small">${date(v.known_at)} · ${esc(v.fact_status)} · ${esc(v.version.slice(0, 8))}</summary><pre>${esc(JSON.stringify(v, null, 2))}</pre></details>`).join("")}<div class="notice">关联依据：资产标签交集；同一发行人只计一次。标签未确认时仅作研究假设。</div><button data-action="generate">↻ 更新来源与本期周报</button></div>`;
  if (!$("#detail").open) $("#detail").showModal();
}
async function polling() {
  clearTimeout(timer);
  try {
    const old = state.job.status;
    await refresh(view === "report");
    if (view === "report" || view === "sources") render();
    if (state.job.status === "running") timer = setTimeout(polling, 2000);
    else if (old === "running") {
      toast(state.job.message);
      if (view === "history") render();
    }
  } catch (e) {
    toast(e.message);
  }
}
async function start(body = {}) {
  await api("generate", body);
  await refresh();
  render();
  timer = setTimeout(polling, 1500);
}
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("button,[data-view]");
  if (!b) return;
  try {
    if (b.dataset.view) {
      if (view === "assets") readDraft();
      view = b.dataset.view;
      render();
      return;
    }
    if (b.dataset.event) {
      detail(report.events.find((e) => e.id === b.dataset.event));
      return;
    }
    if (b.dataset.report) {
      report = await api("report?id=" + encodeURIComponent(b.dataset.report));
      view = "report";
      render();
      return;
    }
    if (b.dataset.remove) {
      readDraft();
      draft.assets.splice(Number(b.dataset.remove), 1);
      render();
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
    if (b.dataset.addWatch !== undefined) {
      await api("watch", {
        event_id: selectedEvent.id,
        text: selectedEvent.analysis.watch[Number(b.dataset.addWatch)],
      });
      await refresh(false);
      detail(selectedEvent);
      toast("观察任务已保存，后续周报可继续跟踪");
      return;
    }
    if (b.dataset.watchId) {
      const w = state.watches.find((x) => x.id === b.dataset.watchId);
      await api("watch", {
        ...w,
        status: b.dataset.status,
        note: document.querySelector(`[data-watch-note="${w.id}"]`).value,
      });
      await refresh(false);
      render();
      return;
    }
    if (b.dataset.versions) {
      const rows = await api(
        "versions?id=" + encodeURIComponent(b.dataset.versions),
      );
      $("#detail-body").innerHTML =
        `<div class="dialoghead"><h2 id="detail-title">事件版本记录</h2><button data-action="close">关闭</button></div><div class="dialogcontent">${rows.map((e) => `<h3>${esc(e.title)}</h3><p>${date(e.known_at)} · ${esc(e.version)}</p><div class="quote">${esc(e.quote)}</div><p>${link(e.source_url, e.source_name)}</p><p class="small muted">${esc(e.source_note || "")}</p>`).join("")}</div>`;
      $("#detail").showModal();
      return;
    }
    switch (b.dataset.action) {
      case "close":
        $("#detail").close();
        break;
      case "generate":
        await start();
        break;
      case "add-asset":
        readDraft();
        if (draft.assets.length >= 10) throw Error("最多 10 个证券");
        draft.assets.push({
          id: "",
          name: "",
          issuer: "",
          market: "A",
          currency: "CNY",
          factors: [],
          weight: null,
          confirmed: false,
        });
        render();
        break;
      case "save-assets":
        readDraft();
        await api("profile", draft);
        await refresh(false);
        toast("组合已保存；更新周报后应用新组合");
        break;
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
    $("#main").textContent = "无法读取本地服务：" + e.message;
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
