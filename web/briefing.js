"use strict";
// Period controls are local. Only the explicit generate button or a method
// inside the dialog can start a model request.
const Briefing = (() => {
  const pending = new Map();
  const choices = new Map();
  let period = "day", changes = {}, current;
  const labels = {day:"今日市场", month:"月度组合", year:"年度组合"};
  const heading = {day:"当日市场"};
  const duration = {day:"日",month:"月",year:"年"};
  function disclosure(b) {
    return b.period === "day" ? "仅发送本期公开材料的标题、短摘及统计口径。" :
      "发送本期标题、短摘、关注证券名称和可比涨跌幅。金额、权重、持有状态及房产档案留在本机。";
  }
  function stamp(s) {return s.replaceAll("-","/");}
  function boundary(b, dates=true) {
    const t = b.stats;
    const range = b.start === b.end ? stamp(b.start) : stamp(b.start) + " – " + stamp(b.end);
    return (dates ? range + " · " : "") + (b.period === "day" ? "" : t.slots + "/" + t.windows +
      (b.period === "month" ? " 个时段 · " : " 个月 · ")) + b.rows.length + " 条材料";
  }
  function priceTable(prices) {
    if (!prices?.length) return "";
    const hasLinks=p=>p.links?.length;
    const missing = prices.filter(p => !p.days && !hasLinks(p));
    const observed = prices.filter(p => p.days || hasLinks(p));
    const linkList = p => {
      if(!hasLinks(p)) return "未匹配";
      const byReason = new Map();
      for(const item of p.links) {
        const reason = item.basis;
        if(!byReason.has(reason)) byReason.set(reason,[]);
        byReason.get(reason).push(item.id);
      }
      return [...byReason].map(([reason,ids])=>`<div>${esc(reason)} ${ids.map(id=>
          `<button type="button" class="textbutton" data-see-ref="${esc(id)}" aria-label="查看材料 ${esc(id)}">${esc(id)}</button>`).join(" ")}</div>`).join("");
    };
    return `<div class="brief-prices"><h3>关注证券 · 材料与区间行情</h3>
      <p class="small muted">按当前关注清单回看，点编号核对材料。宏观和行业关联需要验证。只比较同源、同币种的复权收盘价，各证券的起止日期可能不同，不能据此计算账户收益。</p>
      ${observed.length ? `<div class="article-scroll" tabindex="0" role="region" aria-label="关注证券与材料对照表"><table><thead><tr><th>证券</th><th>相关材料</th><th>最早收盘</th><th>最近收盘</th><th>观测日</th><th>区间变动</th></tr></thead>
        <tbody>${observed.map(p=>`<tr><th scope="row">${esc(p.name)}<small>${esc(p.id)} · ${esc(p.currency)}</small></th>
        <td class="brief-match">${linkList(p)}</td>
        ${p.days ? `<td>${esc(p.start)}<small>${esc(p.first)}</small></td><td>${esc(p.end)}<small>${esc(p.last)}</small></td>
        <td>${esc(p.days)}</td><td>${p.change ? esc(p.change) : p.days<2 ? "观测不足" : "口径不可比"}<small>${p.adjustment==="raw"?"未复权":"复权"}</small></td>` :
        '<td colspan="4" class="muted">暂无区间行情</td>'}</tr>`).join("")}</tbody>
      </table></div>` : ""}
      ${missing.length ? `<p class="small muted">暂无匹配材料与区间行情 · ${esc(missing.map(p=>p.name).join("、"))}</p>` : ""}</div>`;
  }
  function rows(items, citations) {
    return `<ol class="brief-sources">${[...items].sort((a,b)=>b.published.localeCompare(a.published)).map(row=>{
      const origin = row.source ? `<button type="button" class="textbutton" data-local="${esc(row.article)}" data-channel="${esc(row.source)}" aria-expanded="false">本机正文</button><div class="local-excerpt" hidden></div>`
        : /^https:\/\//.test(row.url) && !row.url.startsWith("https://example.") ? link(row.url,"发布页") : "";
      return `<li tabindex="-1" data-brief-ref="${esc(row.id)}"><div class="brief-byline"><b>${esc(row.id)}</b> ${esc(row.published.length===10?row.published+" 播出":date(row.published).slice(0,16).replace("-", " "))} · ${esc(row.publisher)} · ${esc(row.kind)}
        ${citations?.includes(row.id) ? "<strong>已引用</strong>" : ""}</div>
        <div class="brief-source-title">${esc(row.title)}</div>
        ${row.layout?.parts?.length ? `<details class="brief-original"><summary>查看材料表格</summary>${Article.render(row.layout,row.excerpt)}</details>` :
           row.excerpt ? "<p>" + esc(row.excerpt) + "</p>" : ""}${origin}</li>`;
    }).join("")}</ol>`;
  }
  function sources(b, citations) {
    const s = b.stats;
    return `<div class="brief-evidence">${priceTable(b.prices)}
      <h3>材料与覆盖范围</h3><p class="small muted">按北京时间筛选已发布的公告和新闻，资料已知时间以本次报告为限。
      ${s.channels ? `本机有 ${s.channels} 路新闻与政策索引，每路每${b.period==="year"?"月":b.period==="month"?"七天":"日"}分四段抽取，每段最多 ${s.limit/4} 条近期标题。` : "本期使用本机事件资料。"}
      ${s.broadcast ? "另按播出日检索联播整理稿，未分条的合辑只供查阅。" : ""}
      去重后按时段、主题和来源选取样本。标题只作为线索，资料可能不完整。${s.partial.length ? "未能读取 " + esc(s.partial.join("、")) : ""}</p>
      ${rows(b.rows, citations)}</div>`;
  }
  function references(item, style) {
    const b = {...item.period,rows:item.local,stats:item.stats};
    return `<details class="research-references"><summary>本期引用与覆盖范围 · ${esc(boundary(b))}</summary>
      <p>${esc(style.limit)}　${link(style.url,"方法参考")}</p>
      <p>报告截至 ${esc(date(item.cutoff))} · ${esc(item.run.returned_model || item.run.model)} · ${esc(item.run.seconds)} 秒</p>
      ${sources(b,item.answer.evidence)}</details>`;
  }
  function titleAndLead(b) {
    if(!b.ready) return ["材料覆盖不足", b.lead];
    const topics = {liquidity:"资金面",currency:"人民币汇率",credit:"债券市场",cash:"现金与期限",
      housing:"住宅市场",cycle:"经济数据",trend:"交易情绪",capacity:"产能供需",innovation:"技术进展",
      margin:"银行息差",value:"股东回报",consumer:"消费需求",risk:"下行风险",business:"企业经营"};
    const main = [...new Set(b.rows.map(r=>topics[r.topic]).filter(Boolean))].slice(0,3).join("、");
    if (!b.prices.length) return [main || b.name, ""];
    const named = b.prices.filter(p=>p.links?.some(l=>l.basis==="企业点名"));
    const first = named.length ? named.slice(0,2).map(n=>n.name).join("、")+(named.length>2?"等":"")+"的企业动态" : main;
    return [first || b.name, b.lead.split("。").slice(1).join("。")];
  }
  function body(c) {
    const b=c.brief, styles=c.styles;
    const selection = styles.find(s=>s.id===choices.get(b.event_id)) || styles[0];
    const news = b.rows.slice(0,2);
    const cost = c.preview ? "离线演练 · 预设示例" : c.configured ? c.model + " · 按次计费" : "无需密钥即可查看方法";
    const [title,lead] = titleAndLead(b);
    return `<div class="brief-overview">
        <div class="brief-notes"><h2>${esc(title)}</h2>
        ${lead ? `<p class="small muted">${esc(lead)}</p>` : ""}
        ${news.map(row=>`<p class="brief-headline"><time>${esc(row.published.length===10?(b.period==="day"?"当日":row.published.slice(5)):date(row.published).slice(b.period==="day"?11:5,b.period==="day"?16:10))}</time><span title="${esc(row.title)}">${esc(row.title)}</span></p>`).join("")}
        <button class="textbutton" type="button" data-brief-source>查看依据 · ${esc(boundary(b,b.period!=="day"))} ${UI.icon("right")}</button></div>
        <div class="brief-investor">
          <div class="brief-choice">${Investment.portrait(selection.id)}<div>
            <span class="brief-choice-label">投资人视角</span><select data-brief-style aria-label="选择本期投资人视角">${styles.map(s=>`<option value="${esc(s.id)}" label="${esc(s.name)}" data-sub="${esc(s.english)}" ${s.id===selection.id?"selected":""}>${esc(s.name)}　${esc(s.english)} · ${esc(s.method)}</option>`).join("")}</select>
            <p>${esc(selection.method)} · ${esc(selection.focus)}</p>
          </div></div>
          <div class="brief-run"><button type="button" class="primary" data-brief-run ${b.ready?"":"disabled"}>${c.preview?"试读本期解读":c.configured?"生成本期解读":"查看投资方法"} ${UI.icon("right")}</button>
          <span>${esc(cost)}</span></div>
          ${c.configured ? `<small>${esc(disclosure(b))}</small>` : ""}
        </div>
      </div>`;
  }
  document.addEventListener("click",e=>{
    const ref = e.target.closest("[data-see-ref]");
    if (!ref) return;
    const box = ref.closest(".brief-evidence");
    const item = [...box.querySelectorAll("[data-brief-ref]")].find(node=>node.dataset.briefRef===ref.dataset.seeRef);
    if (item) {
      item.focus({preventScroll:true});
      item.scrollIntoView({block:"center"});
    }
  });
  function show(c, generate) {
    const dialog=document.querySelector("#period-detail"), b=c.brief;
    const selected=choices.get(b.event_id) || c.styles[0].id;
    dialog.innerHTML=`<div class="dialoghead"><div><span class="small muted">${esc(boundary(b,false))}</span>
      <h2 id="period-title">${esc(b.title)}</h2><div class="reader-sync" role="status" hidden></div></div>
      <button type="button" data-brief-close aria-label="关闭本期研究" autofocus>✕</button></div>
      <div class="dialogcontent"><p class="brief-intro">${esc(b.lead)}</p>
        <details class="brief-expanded" ${generate?"":"open"}><summary>核对本期材料${b.prices.length?"与行情":""}</summary>${sources(b)}</details>
        <section id="period-investment" data-raw></section></div>`;
    dialog.querySelector("[data-brief-close]").onclick=()=>dialog.close();
    dialog.querySelector(".brief-evidence").onclick=e=>{
      const button=e.target.closest("[data-local]");
      if (button && !button.disabled) void Investment.readLocal(button);
    };
    dialog.showModal();
    dialog.scrollTop=0;
    Investment.mountPeriod(dialog.querySelector("#period-investment"), c, generate ? selected : null,
      async () => { stale(); await refresh(false); });
  }
  function stale() {
    const d=document.querySelector("#period-detail");
    if(!d.open) return;
    const message=d.querySelector(".reader-sync");
    message.hidden=false;
    message.textContent="本期已更新。当前材料和已读内容已保留，关闭后载入新一期。";
    Investment.freeze(d.querySelector("#period-investment"));
  }
  function anchorButton(until, anchor) {
    const max=until.slice(0,period==="day"?10:period==="month"?7:4);
    const value=anchor.slice(0,max.length);
    const min="2006-01-01".slice(0,max.length);
    const kind = {day:"日期", month:"月份", year:"年度"}[period];
    return `<div class="date-chooser">
      <button type="button" data-shift="-1" aria-label="上一${duration[period]}" ${value===min?"disabled":""}>${UI.icon("left")}</button>
      <label class="brief-date"><span aria-hidden="true">${stamp(value)}${period==="year"?" 年":""} ${UI.icon("report")}</span>
      <input type="${period==="day"?"date":period==="month"?"month":"number"}" aria-label="研究${kind}" value="${value}" min="${min}" max="${max}" /></label>
      <button type="button" data-shift="1" aria-label="下一${duration[period]}" ${value===max?"disabled":""}>${UI.icon("right")}</button></div>`;
  }
  async function mount(root, snapshot, demo) {
    if (!root) return;
    const until=Display.dayKey(snapshot.cutoff);
    const anchor=changes[period] && changes[period]<=until ? changes[period] : until;
    const key=[snapshot.id,period,anchor].join("|");
    const chosen=period;
    const atToday = until===Display.dayKey(new Date()) && (!changes.day || changes.day>=until);
    const mode=snapshot.profile.selection_mode;
    const suffix=mode==="cash"?"现金":mode==="general"?"市场":"组合";
    root.dataset.key=key;
    root.innerHTML=`<div class="brief-bar"><div class="period-switch" role="group" aria-label="研究周期">
      ${Object.entries(labels).map(([k,label])=>`<button type="button" data-period="${k}" aria-pressed="${k===chosen}">${k==="day"?(atToday?label:heading.day):label.replace("组合",suffix)}</button>`).join("")}
      </div>${anchorButton(until,anchor)}</div><div class="brief-body" aria-live="polite"><p class="muted">正在整理本机材料…</p></div>`;
    const host=root.querySelector(".brief-body");
    function move(day) {
      if (day && day>="2006-01-01" && day.slice(0,{day:10,month:7,year:4}[chosen])<until.slice(0,{day:10,month:7,year:4}[chosen])) changes[chosen]=day;
      else delete changes[chosen];
      return mount(root,snapshot,demo);
    }
    const input=root.querySelector(".date-chooser input");
    input.addEventListener("click",()=>{
      if (chosen!=="year" && input.showPicker) {
        try {input.showPicker();} catch {input.focus();}
      }
    });
    input.addEventListener("blur",()=>{
      if (!input.validity.valid || !input.value) input.value=input.defaultValue;
    });
    root.onchange=e=>{
      if(e.target.matches(".date-chooser input")) {
        const v=e.target.value;
        if (!v || !e.target.validity.valid) return;
        move(v + (chosen==="month"?"-01":chosen==="year"?"-01-01":""));
      }
      if(e.target.matches("[data-brief-style]") && current?.key===key){
        choices.set(current.context.brief.event_id,e.target.value);
        if(choices.size>32) choices.delete(choices.keys().next().value);
        paint(current.context);
        host.querySelector(".select-trigger")?.focus({preventScroll:true});
      }
    };
    root.onclick=e=>{
      const b=e.target.closest("button");
      if(!b || b.disabled) return;
      if(b.dataset.period) {
        period=b.dataset.period;
        void mount(root,snapshot,demo);
        root.querySelector('[aria-pressed="true"]')?.focus({preventScroll:true});
      } else if(b.dataset.shift) {
        const n=Number(b.dataset.shift);
        const next=chosen==="day"?Display.shiftDay(anchor,n):chosen==="month"?Display.shiftMonth(anchor.slice(0,7)+"-01",n):(Number(anchor.slice(0,4))+n)+"-01-01";
        move(next);
      } else if(b.hasAttribute("data-period-retry")) {
        void mount(root,snapshot,demo);
      } else if(current?.key===key && (b.hasAttribute("data-brief-source") || b.hasAttribute("data-brief-run"))) {
        show(current.context,b.hasAttribute("data-brief-run"));
      }
    };
    function paint(c){
      if (!host.isConnected || root.dataset.key!==key) return;
      const stamp = current?.context===c ? current.stamp : Date.now();
      current={key,context:c,stamp};
      host.innerHTML=body(c);
      UI.enhanceSelects(host);
    }
    try {
      if(current?.key===key && Date.now()-current.stamp < 900000 && current.context.provider===(demo?"offline":state.settings.llm_provider) &&
          current.context.configured===(demo?false:!!state.credentials[current.context.provider])) {
        paint(current.context);
        return;
      }
      if(!pending.has(key)) pending.set(key,api("investment/period?"+new URLSearchParams({report_id:snapshot.id,period:chosen,anchor}))
        .finally(()=>pending.delete(key)));
      const context=await pending.get(key);
      if(context.report_id===snapshot.id && context.brief.period===chosen) paint(context);
    } catch(error) {
      if(host.isConnected) host.innerHTML=`<p role="status">${esc(error.message)} <button class="textbutton" data-period-retry>重新读取</button></p>`;
    }
  }
  return {mount, references, stale, disclosure};
})();
