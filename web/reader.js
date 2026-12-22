"use strict";
// Extra material shares the event dialog. Switching views leaves the selected
// investor, in-flight response, form state and scroll position intact.
const Reader = (() => {
  function reason(e, snapshot, app, pinned) {
    if (e.status === "conflict" || e.conflicting_sources?.length)
      return "来源有分歧，已暂停投资人解读。请对照上方原文和统计口径。";
    if (e.kind === "housing") return "这是房价公报。请到「房产观察」按城市、户型和月份比较。";
    if (app.demo_mode) return "离线演示不连接模型。可在「更多资料」查看原有解读和行情。";
    if (e.example) return "示例事件不调用模型。可在「更多资料」阅读当时的解读。";
    if (pinned || snapshot.id !== app.report?.id || snapshot.mode.includes("历史"))
      return "这里保留当时的资料。回到本期内容，可对入选事件使用投资人视角。";
    return "这条资料暂不支持投资人解读。";
  }

  function menu(e) {
    return `<div class="reader-tools" data-raw>
      <select id="reader-mode" aria-label="切换详情资料">
        <option value="main" label="更多资料">资讯详情</option>
        <option value="analysis">原有解读与行情</option>
        <option value="versions">历史版本（${e.versions?.length || 0}）</option>
        ${e.ranking?.parts ? '<option value="score">推荐分解</option>' : ""}
      </select>
      <button data-action="close" aria-label="关闭事件详情" autofocus>✕</button>
    </div>`;
  }

  function analysis(e, assets) {
    const a = e.analysis || {};
    const watch = a.watch?.length ? a.watch : ["回到来源页核对下一次公布或修订。"];
    return `<h3>与资产的关系</h3><p>${esc(a.summary || "本条尚无专项解读。")}</p>
      ${a.counter ? `<p class="counter">${esc(a.counter)}</p>` : ""}
      ${(a.paths || []).map(p => `<div class="path">${tags(p.asset_ids.map(id => assets.get(id) || id))}<p>${esc(p.mechanism)}</p><p class="counter">${esc(p.counter)}</p></div>`).join("")}
      <h3>下一步看什么</h3><ul>${watch.map(w => `<li>${esc(w)}</li>`).join("")}</ul>
      <h3>事件前后行情</h3>${(e.market_responses || []).map(p => `<p>${esc(assets.get(p.asset_id) || p.asset_id)} · ${esc(p.from)} 至 ${esc(p.to)} · ${changeText(p.change,pct(p.change))} ${p.source_url ? link(p.source_url,p.source_name || "行情来源") : ""}</p>`).join("") ||
        '<p class="small muted">报告截止时没有可比的前后收盘价。</p>'}`;
  }

  function versions(e) {
    return `<h3>历史版本</h3>${[...(e.versions || [])].reverse().map(v =>
      `<article class="reader-version"><p class="small muted">${esc(date(v.known_at))} · ${esc(v.fact_status)}</p>
         <div class="source-layout" data-raw><div class="quote">${esc(v.quote)}</div></div></article>`).join("") ||
      '<p class="muted">这份报告没有保存其他版本。</p>'}`;
  }

  function mount(dialog, e, snapshot) {
    const select = dialog.querySelector("#reader-mode");
    const main = dialog.querySelector(".reader-primary");
    const extra = dialog.querySelector(".reader-supplement");
    const assets = new Map(snapshot.profile.assets.map(a => [a.id, a.name]));
    let savedTop = 0;
    UI.enhanceSelects(dialog.querySelector(".reader-tools"));
    const trigger = select.nextElementSibling;
    function back() {
      select.value = "main";
      select.dispatchEvent(new Event("change"));
      trigger.focus({preventScroll: true});
    }
    select.addEventListener("change", () => {
      const next = select.value;
      if (!main.hidden) savedTop = dialog.scrollTop;
      main.hidden = next !== "main";
      extra.hidden = !main.hidden;
      if (main.hidden) {
        const content = next === "analysis" ? analysis(e, assets)
          : next === "versions" ? versions(e) : Guide.score(e, snapshot);
        extra.innerHTML = '<button type="button" class="textbutton reader-back">← 返回资讯详情</button>' + content;
        extra.querySelector(".reader-back").onclick = back;
        present(extra);
        if (next === "versions") {
          const versions = [...(e.versions || [])].reverse();
          extra.querySelectorAll(".source-layout").forEach((node, i) => {
            if (versions[i].version) Article.mount(node, snapshot, e, versions[i]);
          });
        }
      }
      dialog.scrollTop = main.hidden ? 0 : savedTop;
    });
    dialog.oncancel = ev => {
      if (main.hidden) { ev.preventDefault(); back(); }
    };
  }
  function unchanged(from, to, original, next) {
    if (!next || !from.profile_version || from.profile_version !== to.profile_version) return false;
    return ["id","version","title","quote","quote_clean","known_at","status","phase","kind","country",
      "date","released_at","scheduled_at","source_url","source_name","actual","unit","factors","fact_status",
      "matches","lpr_check","repo_changes","conflicting_sources","also_reported_by","market_responses",
      "reference","basis","forecast","rate","amount","housing_rows","housing_counts","housing_official"]
      .every(field => JSON.stringify(original[field]) === JSON.stringify(next[field]));
  }
  return {menu, reason, mount, unchanged};
})();
if (typeof module !== "undefined") module.exports = Reader;
