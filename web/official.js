"use strict";
// A local read of the official channels, independent of the personalised top ten.
const Official = (() => {
  const fed = "美联储公告", bls = "BLS 统计数据", sec = "SEC 公司披露";
  const channels = [fed, bls, sec];
  const time = value => date(value).replace(" (GMT+8)", "").replace(/-(\d\d:\d\d)$/, " $1");
  const active = key => state.source_options?.some(s => s.id === key && s.enabled);
  const source = key => state.sources?.find(s => s.name === key);
  const edits = new Map();
  function setting(item) {
    const checked = !item.blocked && (edits.get(item.id) ?? item.enabled);
    const note = item.unavailable || item.note;
    return `<label class="source-switch" title="${esc(item.note)}">
      <span><b>${esc(item.title)}</b><small>${esc(note)}</small></span>
      <input type="checkbox" role="switch" data-source-key="${esc(item.id)}"
        aria-label="${esc(item.title)}" ${checked ? "checked" : ""} ${item.blocked ? "disabled" : ""}>
      </label>`;
  }
  function settings() {
    const groups = new Map();
    for (const item of state.source_options) {
      if (!groups.has(item.group)) groups.set(item.group, []);
      groups.get(item.group).push(item);
    }
    if (state.demo_mode) return head("数据来源","离线演示只预览可选来源。启动日常工作区后，可选择来源并保存。") +
      [...groups].map(([group, items]) => `<section class="panel source-group">
        <div class="sectionhead"><h2>${esc(group)}</h2><span class="small muted">离线预览</span></div>
        <div class="source-options">${items.map(item=>setting({...item, blocked:true, unavailable:""})).join("")}</div>
      </section>`).join("");
    return `<div id="source-settings" data-raw>
      ${head("数据来源","开关只控制后续联网采集。关闭后，已存资料仍可查阅并参与分析。","")}
      <div class="source-bar"><span id="source-summary" class="small" aria-live="polite"></span>
        <div class="actions"><button type="button" data-bulk="off">全部关闭</button>
        <button type="button" data-bulk="cancel" id="source-cancel">撤销修改</button>
        <button type="button" class="primary" data-action="save-sources">保存来源</button></div></div>
      <div class="source-info small">${state.free_sources ? "免费数据模式 · Tushare 全部暂停，仅保留个人开关偏好。" :
        state.credentials.tushare ? "已配置 Tushare · 具体权限以接口返回为准。" : "Tushare 未配置，相关开关仅保存偏好。"}
         ${state.auto_refresh ? "首页在前台时按来源检查。" : "自动更新已关闭，需手动点「更新资讯」。"}
         <a href="/guide.html#refresh" target="_blank" rel="noopener">查看时段 ↗</a></div>
      ${[...groups].map(([group, items]) => `<section class="panel source-group">
        <div class="sectionhead"><h2>${esc(group)}</h2><button class="textbutton" data-group-switch=""></button></div>
        <div class="source-options">${items.map(setting).join("")}</div>
        ${group === "美国官方来源" ? `<details><summary>如何启用 SEC 公司披露</summary>
          <p>用项目 Python 在根目录运行 <code>python scripts/configure_sec.py</code>，输入联络邮箱后重新加载页面，开启并保存。关注美股或中概股后，回工作台点「更新资讯」。</p>
          <p>联络邮箱仅用于 SEC 的请求头。查询使用公开发行人编号，不含持仓金额。需移除邮箱时在命令末尾加 <code>--clear</code>。</p></details>` : ""}
        ${group === "政策与新闻 · Tushare" ? `<p class="small muted">联播稿按播出日整理，原始响应单独存档。${state.broadcast?.articles ? '<button class="textbutton" data-view="catalog" data-channel-start="broadcast">查阅整理稿 →</button>' : ""}</p>` : ""}
      </section>`).join("")}
      <p class="small muted">本机导入和手动运行的归档脚本单独管理。已发出的请求会继续完成。解读模型和可选网页检索由你在使用时单独调用。</p></div>`;
  }
  function mount() {
    const root = document.querySelector("#source-settings");
    if (!root) return;
    const inputs = [...root.querySelectorAll("[data-source-key]:enabled")];
    const save = root.querySelector("[data-action=save-sources]");
    const choices = new Map(state.source_options.map(s => [s.id,s]));
    const sync = () => {
      for (const el of inputs) {
        const key=el.dataset.sourceKey;
        if (el.checked === choices.get(key).enabled) edits.delete(key);
        else edits.set(key, el.checked);
      }
      const count = inputs.filter(el => el.checked && !choices.get(el.dataset.sourceKey).unavailable).length;
      const enabled = inputs.filter(el => el.checked).length;
      root.querySelector("#source-summary").textContent =
        `已选 ${enabled} / ${choices.size} · 满足采集条件 ${count}${edits.size ? " · "+edits.size+" 项未保存" : ""}`;
      for (const group of root.querySelectorAll(".source-group")) {
        const off = !!group.querySelector("input:enabled:not(:checked)");
        const button = group.querySelector("[data-group-switch]");
        button.textContent = off ? "开启本组" : "关闭本组";
        button.dataset.groupSwitch = off ? "on" : "off";
      }
      save.disabled = !edits.size;
      root.querySelector("#source-cancel").disabled = !edits.size;
    };
    root.onchange = sync;
    root.addEventListener("click", ev => {
      const b = ev.target.closest("[data-bulk],[data-group-switch]");
      if (!b) return;
      for (const el of inputs) {
        if (b.dataset.bulk) el.checked = b.dataset.bulk === "cancel" && choices.get(el.dataset.sourceKey).enabled;
        else if (b.closest(".source-group").contains(el)) el.checked = b.dataset.groupSwitch === "on";
      }
      sync();
    });
    sync();
  }
  async function save() {
    if (!edits.size) return;
    const current = Object.fromEntries(edits);
    const button = document.querySelector("[data-action=save-sources]");
    const root = button.closest("#source-settings");
    root.inert = true;
    button.disabled = true;
    try {
      await api("sources", current);
      for (const [k,v] of Object.entries(current)) if (edits.get(k)===v) edits.delete(k);
      await refresh(false);
      if (view==="sources") renderInPlace();
      toast("来源已保存，下一次采集生效");
    } finally {
      root.inert = false;
      if (button.isConnected) button.disabled = !edits.size;
    }
  }
  function status(key) {
    const row = source(key);
    if (!active(key)) return "已关闭";
    if (key === sec && !state.credentials.sec) return "缺少联络邮箱";
    if (key === sec && !state.us_symbols) return "待关注美股";
    if (!row) return "待首次更新";
    const detail = row.status === "error" ? "未更新 · " + row.detail
                 : row.partial ? row.detail : row.status === "empty" ? "暂无记录" : "已检查";
    return detail + " · " + time(row.checked_at);
  }
  function metric(row) {
    const formula = row.compare_month ? `${row.reference}　${row.value}　${row.series === "CUUR0000SA0" ? "÷" : "−"}　${row.compare_month}　${row.compare_value}` : row.basis;
    const basis = row.series === "CUUR0000SA0" ? "同比按两期指数之比减 1 计算" :
                  row.series === "CES0000000001" ? "月增减按本月人数减上月人数计算，单位为千人" : "按 BLS 原值显示";
    return `<div class="official-metric"><div><b>${esc(row.name)}</b>
        <span>${esc(row.reference)}${row.preliminary ? " · 初值" : ""}</span></div>
      <strong>${esc(row.display)}<small>${esc(row.unit)}</small></strong>
      <p class="small muted">${esc(row.basis)}${row.retained || !active(bls) ? " · 已存值" : ""}</p>
      <details><summary>口径与原值</summary><p>${esc(basis)}</p>${row.compare_month ? `<p>${esc(formula)}</p>` : ""}
      <p>本机取得于 ${esc(time(row.observed_at))}</p>${link(row.source_url, row.series)}</details></div>`;
  }
  function entry(e) {
    const selected = report.events.find(r => r.id === e.id && r.known_at === e.known_at);
    const name = e.accepted_at ? "SEC 受理" : "美联储发布";
    const stamp = e.released_at || e.accepted_at;
    const title = selected ? `<button class="feed-title" data-event="${esc(e.id)}">${esc(e.title)}</button>`
      : `<a class="official-title" href="${esc(e.source_url)}" rel="noopener noreferrer" target="_blank">${esc(e.title)}</a>`;
    return `<article class="official-entry"><div><span>${esc(name)}${active(e.source_name) ? "" : " · 已存"}</span>
      <time datetime="${esc(stamp)}">${esc(time(stamp))}</time></div>
      <div><h3>${title}</h3><p>${esc(e.fact_status)} · 本机取得于 ${esc(time(e.known_at))}</p></div>
      ${link(e.source_url, selected ? "原文" : "来源")}</article>`;
  }
  function overview() {
    const metrics = source(bls)?.metrics || [];
    const rows = state.official || [];
    const checks = channels.filter(k => active(k) || source(k));
    const edition = state.broadcast;
    const bulletin = edition?.articles ? `<div class="panel tv-link"><div><h2>新闻联播 · 整理稿</h2>
      <p class="small muted">最新播出日 ${esc(edition.latest)} · 共 ${edition.articles.toLocaleString("zh-CN")} 条 · 已查 ${edition.checked_days.toLocaleString("zh-CN")} 天，${edition.story_days.toLocaleString("zh-CN")} 天有稿</p></div>
      <button class="textbutton" data-view="catalog" data-channel-start="broadcast">按播出日查阅 ${UI.icon("right")}</button></div>` : "";
    return `${bulletin}<section class="official-view" aria-labelledby="official-title" data-raw>
      <div class="sectionhead"><div><h2 id="official-title">美国官方动态</h2>
      <p class="small muted">北京时间 · 近 90 天已采集的公告与申报，按发布或受理时间倒序排列。</p></div>
      <button class="textbutton" data-view="sources">选择来源 ${UI.icon("right")}</button></div>
      ${metrics.length ? `<div class="panel official-stats">${metrics.map(metric).join("")}</div>
        <p class="small muted official-caption">美国劳工统计局（BLS） · 日期为统计月，未提供精确发布时间。${metrics.length < 3 ? "部分指标暂缺。" : ""}</p>` : ""}
      ${checks.length ? `<ul class="official-checks">${checks.map(key =>
        `<li class="${active(key) && (source(key)?.status === 'error' || source(key)?.partial) ? 'official-alert' : ''}"><b>${esc(key)}</b> ${esc(status(key))}</li>`).join("")}</ul>` : ""}
      ${rows.length ? `<div class="panel official-list">${rows.slice(0,8).map(entry).join("")}
        ${rows.length > 8 ? `<details><summary>查看其余 ${rows.length-8} 条</summary>${rows.slice(8).map(entry).join("")}</details>` : ""}</div>` :
        `<div class="panel official-empty"><h3>${[fed,sec].some(active) ? "本机暂无近期公告或申报" : "按需接入美国官方来源"}</h3>
          <p>在「设置与数据 → 数据来源」勾选所需的公告、统计数据或公司披露，保存后回到工作台点「更新资讯」。日程和汇率分别在事件日历、资产与汇率中查看。</p>
        </div>`}</section>`;
  }
  function update() {
    const panel = document.querySelector('[data-section-panel="official"]');
    if (!panel) return;
    const open = Array.from(panel.querySelectorAll("details")).map(d => d.open);
    panel.innerHTML = overview();
    panel.querySelectorAll("details").forEach((d,i) => {d.open = !!open[i];});
  }
  return {settings, mount, save, view:overview, update};
})();
