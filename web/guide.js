"use strict";
// Score breakdowns appear inside the workbench. The full handbook works over HTTP or file://.
// No portfolio, API token or report text is needed for the worked examples.
const Guide = (() => {
  const factors = [
    ["relation", "资产关联", 35], ["importance", "重要性", 25], ["source", "来源", 20],
    ["timing", "时效", 15], ["preference", "偏好", 5]
  ];
  const h = value => String(value ?? "").replace(/[&<>"']/g, c =>
    ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
  const num = value => Number.isFinite(value) ? value.toFixed(2).replace(/\.00$/, "") : "—";
  const notes = {
    watch: "只关注时，青松银行的净利润消息以 74.18 分排第一。日程和订单同为 74 分，日程的预定时间更晚，先入选。",
    held: "把星河电池改为持有后，关联多了 6 + 2 分。订单和日程同为 82 分。投产原有 78 分，因订单已入选，同一发行人扣 11 分，排到 74.18 分的银行消息之后。",
    later: "持有比例不变，时间推进 10 小时。订单的时效从 15 降至 7.50。日程已过去 1 小时，重要性和时效都只剩 4 分，移至末位。",
    conflict: "回到中午，给订单示范性地标记来源冲突。五项记录保留，基础分直接归零。投产先入选，不再扣 11 分。冲突稿仍能核对，但暂停解读。"
  };
  function duration(event, cutoff) {
    const calendar = event.kind === "calendar";
    const stamp = event.released_at || event.scheduled_at;
    const minutes = Math.round(Math.abs(Date.parse(cutoff) - Date.parse(stamp)) / 60000);
    if (!Number.isFinite(minutes)) return event.date ? "仅有日期，按整天计" : "没有可用时间";
    const span = [minutes >= 60 ? Math.floor(minutes / 60) + " 小时" : "",
      minutes % 60 ? minutes % 60 + " 分钟" : ""].filter(Boolean).join(" ") || "不足 1 分钟";
    if (calendar) return (Date.parse(stamp) < Date.parse(cutoff) ? "已过 " : "距日程 ") + span;
    return "发布至截止 " + span;
  }
  function deduction(r) {
    if (!r.diversity_penalty) return "前面入选的消息未造成重复扣分。";
    if (!r.repeat_costs) return "这份快照只显示当轮实际扣分，未拆分重复原因。";
    const labels = {subject:"同一主体", category:"同类报道超额", product:"产品角度重复", title:"标题重复"};
    const costs = Object.entries(labels).filter(([key]) => r.repeat_costs[key] > 0);
    const details = costs.map(([key, label]) => label + "扣 " + num(r.repeat_costs[key]) + " 分").join("，");
    const capped = costs.reduce((sum,[key]) => sum + r.repeat_costs[key], 0) > r.base_score;
    return details + (capped ? "。扣分超过基础分，最终分按 0 计。" : "。");
  }
  function score(event, snapshot) {
    const r = event.ranking;
    const position = snapshot.events.findIndex(e => e.id === event.id);
    const conflict = event.status === "conflict" || event.conflicting_sources?.length > 0;
    const parts = factors.map(([key]) => r.parts[key]);
    const description = [r.why, r.story, r.source, duration(event, snapshot.cutoff),
      r.parts.preference ? "命中优先主题" : "未命中优先主题"];
    const complete = Number.isFinite(r.base_score) && Number.isFinite(r.diversity_penalty);
    const breakdown = complete
      ? `基础 ${num(r.base_score)}　−　重复扣分 ${num(r.diversity_penalty)}　＝　<b>${num(r.total)} 分</b>`
      : "这份快照没有保存完整扣分明细，仅展示已有分项。";
    return `<section class="score-sheet" data-raw>
      <div class="score-heading"><h3>推荐分解</h3><span>${position < 0 ? "当期记录" : "本期第 " + (position + 1) + " 条"} · 规则 ${h(r.version || snapshot.rule_version || "未记录")}</span></div>
      <div class="score-equation">${conflict ? "来源冲突，基础分和最终分均为 0，暂停解读。" : breakdown}</div>
      <dl class="score-components">${factors.map(([,label,max],i) =>
        `<div><dt>${label}</dt><dd>${h(description[i])}</dd><dd><b>${num(parts[i])}</b> / ${max}</dd></div>`).join("")}</dl>
      <p class="small muted">${conflict ? "分项保留用于核对，不再求和。" : complete ? deduction(r) : ""}
        分数来自打开这条资讯时的报告，切换投资人不改变排序。</p>
      <a class="textbutton" href="/guide.html#ranking" target="_blank" rel="noopener">查看完整算法与算例 ${UI.icon("right")}</a>
    </section>`;
  }

  function table(entry) {
    const rows = entry.rows.map((row, index) => `<tr>
      <td>${index + 1}</td><th scope="row">${h(row.title)}${row.conflict ? "<small>冲突</small>" : ""}</th>
      ${row.parts.map(p => `<td>${num(p)}</td>`).join("")}<td>${num(row.base)}</td>
      <td>${row.penalty ? "−" + num(row.penalty) : "0"}</td><td><b>${num(row.final)}</b></td>
    </tr>`).join("");
    return `<div class="guide-table"><table class="guide-example"><thead><tr><th>序</th><th>模拟事件</th>
      ${factors.map(([,name]) => "<th>" + name.replace("资产关联","关联") + "</th>").join("")}
      <th>基础</th><th>扣分</th><th>最终</th></tr></thead><tbody>${rows}</tbody></table></div>
      <p class="guide-insight">${h(notes[entry.id])}</p>`;
  }

  function dictionary(data) {
    const groups = {signals:"召回、关联与分类",feed:"计分与去重",release_facts:"两档报价与中间价核对"};
    const codes = [...new Set([...Object.keys(data.aliases), ...Object.keys(data.industries)])].sort();
    const terms = codes.map(key => `<tr><th>${h(key)}</th><td>${h(data.aliases[key]?.join("、") || "—")}</td>
      <td>${h(data.industries[key]?.join("、") || "—")}</td></tr>`).join("");
    return `<h4>代码附加词表</h4><p>名称、代码与用户填写的行业另行参与匹配。行业字段排除以下泛词，代码自带的行业词仍有效。</p>
      <p>${h(data.generic.join("、"))}</p><div class="guide-table"><table><thead><tr><th>证券</th><th>额外别名</th><th>行业词</th></tr></thead>
      <tbody>${terms}</tbody></table></div>
      ${Object.entries(data.patterns).map(([key, entries]) => `<details><summary>${groups[key]} · ${Object.keys(entries).length} 组表达式</summary>
        ${Object.entries(entries).map(([name, regex]) => `<p><b>${h(name)}</b><code>${h(regex)}</code></p>`).join("")}
        </details>`).join("")}`;
  }
  function mount(root, chapter = "start") {
    const buttons = [...root.querySelectorAll("[data-guide-page]")];
    const content = root.querySelector(".guide-content");
    const panels = [...root.querySelectorAll("[data-guide-panel]")];
    const search = root.querySelector("[data-guide-find]");
    const results = root.querySelector("[data-guide-results]");
    const home = document.querySelector("[data-home]");
    if (home && /^https?:$/.test(location.protocol)) home.hidden = false;
    const toggle = root.querySelector("[data-nav-toggle]");
    function select(key, update=true) {
      if (!panels.some(p=>p.dataset.guidePanel===key)) key="start";
      search.value="";
      results.hidden=true;
      buttons.forEach(b => b.setAttribute("aria-pressed", String(b.dataset.guidePage === key)));
      panels.forEach(p => { p.hidden = p.dataset.guidePanel !== key; });
      toggle.setAttribute("aria-expanded","false");
      window.scrollTo({top:0,behavior:"instant"});
      const title = buttons.find(b=>b.dataset.guidePage===key).textContent;
      document.title=title+" · 荔观操作指南";
      if (update && location.hash.slice(1) !== key)
        history.pushState(null,"","#"+key);
    }
    function find() {
      const q=search.value.trim().toLocaleLowerCase();
      if (!q) return select(location.hash.slice(1),false);
      const hits=[];
      panels.forEach((p,i)=>{
        const sections=[...p.querySelectorAll("h2,h3,p,li,summary,dt,dd,tr,pre")];
        p.hidden=true;
        for(const node of sections) {
          if(node.closest("[data-terms]") || node.matches("li:has(p),li:has(h3)")) continue;
          const plain=node.textContent.replace(/\s+/g," ").trim();
          const pos=plain.toLocaleLowerCase().indexOf(q);
          if(pos<0) continue;
          hits.push({node, page:p.dataset.guidePanel, title:buttons[i].textContent, plain, pos});
        }
      });
      results.hidden=false;
      window.scrollTo({top:0,behavior:"instant"});
      results.replaceChildren();
      const info=document.createElement("h2");
      info.setAttribute("role","status");
      info.textContent=hits.length ? "找到 "+hits.length+" 处相关内容" : "没有匹配的内容，试试“更新”或“组合”";
      results.append(info);
      hits.forEach(({node,page,title,plain,pos})=>{
        const start=Math.max(0,pos-25), end=Math.min(plain.length,pos+q.length+60);
        const button=document.createElement("button");
        button.className="guide-hit";
        button.type="button";
        const context=document.createElement("small");
        context.textContent=title;
        const text=document.createElement("span");
        const hit=document.createElement("mark");
        hit.textContent=plain.slice(pos,pos+q.length);
        text.append((start?"…":"")+plain.slice(start,pos),hit,plain.slice(pos+q.length,end)+(end<plain.length?"…":""));
        button.append(context,text);
        button.onclick=()=>{
          select(page);
          for(let p=node; p && p!==root; p=p.parentElement) if(p.tagName==="DETAILS") p.open=true;
          node.tabIndex=-1;
          node.focus({preventScroll:true});
          node.scrollIntoView({block:"center"});
        };
        results.append(button);
      });
    }
    if (!root.dataset.ready) {
      const examples = root.querySelector("[data-scenarios]");
      const result = root.querySelector("[data-example]");
      examples.innerHTML = RankingData.cases.map(c =>
        `<button type="button" data-case="${c.id}">${h(c.label)}</button>`).join("");
      function scenario(id) {
        const entry = RankingData.cases.find(c => c.id === id);
        examples.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.case === id)));
        result.innerHTML = table(entry);
      }
      root.querySelector("[data-terms]").innerHTML = dictionary(RankingData);
      root.querySelectorAll("[data-rule]").forEach(el => {el.textContent = RankingData.version;});
      root.addEventListener("click", ev => {
        const b = ev.target.closest("button");
        if (b?.dataset.case) scenario(b.dataset.case);
        if (b?.dataset.due) {
          const due=Number(b.dataset.due);
          const net=960-due;
          const sample=b.closest(".guide-repo");
          sample.querySelectorAll("[data-due]").forEach(btn=>btn.setAttribute("aria-pressed",String(btn===b)));
          sample.querySelector("[data-due-value]").textContent=due.toLocaleString("zh-CN");
          sample.querySelector("[data-net-name]").textContent=net>0?"净投放":net<0?"净回笼":"净投放";
          sample.querySelector("[data-net-value]").textContent=String(Math.abs(net));
          sample.dataset.sign=String(Math.sign(net));
        }
        if (b?.dataset.guidePage) {
          select(b.dataset.guidePage);
          content.focus({preventScroll:true});
        }
        if (b?.dataset.jump) {
          const panel = root.querySelector("#" + b.dataset.jump);
          if (!panel) return;
          if (panel.tagName === "DETAILS") panel.open = true;
          if (panel.hasAttribute("tabindex")) panel.focus({preventScroll:true});
          panel.scrollIntoView({block:"start", behavior:"instant"});
        }
      });
      document.querySelector(".skip-link").addEventListener("click",e=>{
        e.preventDefault();
        content.focus();
      });
      toggle.addEventListener("click",()=>toggle.setAttribute("aria-expanded",String(toggle.getAttribute("aria-expanded")!=="true")));
      search.addEventListener("input",find);
      search.addEventListener("keydown",event=>{
        if(event.key==="Escape") select(location.hash.slice(1),false);
        if(event.key==="Enter" && !event.isComposing && !results.hidden) results.querySelector("button")?.click();
      });
      window.addEventListener("hashchange",()=>select(location.hash.slice(1),false));
      scenario("held");
      root.dataset.ready = "yes";
    }
    select(chapter,false);
  }

  return {mount, score, table};
})();
if (typeof module !== "undefined") module.exports = Guide;
else if (document.querySelector("body.guide-standalone")) {
  const page = location.hash.slice(1);
  Guide.mount(document.querySelector(".guide-book"), page);
}
