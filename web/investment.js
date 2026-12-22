/* Event-specific research. No model call is made while opening or browsing. */
"use strict";
const Investment = (() => {
  const inFlight = new Map();
  const readers = new WeakMap();
  const statuses = {open: "待核对", supported: "采信假设", rejected: "撤回假设", paused: "暂缓判断"};

  function available(event, snapshot, app, pinned = false) {
    if (pinned || snapshot.id !== app.report?.id || event.status === "conflict" ||
        event.conflicting_sources?.length || event.display_excluded) return false;
    if (app.demo_mode) return !!event.example && /^(synthetic-|housing-)/.test(event.id || "");
    return !snapshot.mode.includes("历史") && !event.example && (event.kind !== "housing" || !!event.housing_official);
  }
  function quote(value, compact) {
    const parts = Array.from(value || "");
    if (!compact || parts.length <= 155) return `<div class="quote" data-source-text>${esc(value)}</div>`;
    return `<div class="quote" data-source-text><span>${esc(parts.slice(0,145).join(""))}</span><span hidden id="event-excerpt">${esc(parts.slice(145).join(""))}</span><button type="button" class="textbutton more-quote" aria-controls="event-excerpt" aria-expanded="false">… 展开原文</button></div>`;
  }
  // Original method diagrams double as the default public artwork.
  const diagrams = {
    duan: "M16 39h32M20 39V26l12-8 12 8v13M29 39V29h6v10M18 44h28",
    feng: "M15 22l12 18 10-12 11 13M28 40l8-1m-9 1-3-8M37 20h11v11M48 20 36 32",
    qiu: "M32 18v27M24 45h16M17 25l30-5M19 25l-6 12h12zM44 21l-6 12h12z",
    deng: "M14 42V28l12 7v-9l12 8V20h7v22zM21 38h2m7 0h2m7 0h2",
    li: "M14 32h36M19 39c8-25 17-25 26 0M19 25c8 25 17 25 26 0",
    zhang: "M20 40h23M32 46V25M32 33C19 34 17 28 17 21c9 0 15 3 15 12zm0-5c12 0 15-6 15-13-10 0-15 4-15 13Z",
    buffett: "M17 26h30L32 17zM20 30v10m8-10v10m8-10v10m8-10v10M17 44h30",
    lynch: "M16 43h32M19 37v-6m9 6V27m9 10V23m9 14V19M17 27l11-4 7-8",
    marks: "M32 16l14 6v10c-1 7-5 11-14 16-9-5-13-9-14-16V22zM25 32l5 5 9-11",
    dalio: "M32 15a17 17 0 1 0 17 17H32zM37 15v12h12a17 17 0 0 0-12-12zM32 32l-9 14",
    soros: "M16 29a16 16 0 0 1 29-6l3 6m-1-10 1 10-10-3M48 35a16 16 0 0 1-29 6l-3-6m1 10-1-10 10 3",
    livermore: "M16 43l9-13 8 6 14-17m-9 1 9-1-1 9M16 48h32"
  };
  function portrait(id) {
    const d = Object.hasOwn(diagrams,id) ? diagrams[id] : diagrams.li;
    return `<span class="portrait" data-person="${esc(id)}" aria-hidden="true">
      <svg class="method-mark" viewBox="0 0 64 64" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round">
        <circle class="mark-disc" cx="32" cy="32" r="29"/><circle class="mark-guide" cx="32" cy="32" r="26" stroke-width=".7"/>
        <path d="${d}" stroke-width="1.8"/></svg></span>`;
  }
  function byline(style) {
    return `<span class="investor-name"><b>${esc(style.name)}</b>${style.english
      ? `<span class="investor-english" lang="en">${esc(style.english)}</span>` : ""}</span>`;
  }
  function affiliation(style) {
    if (!style.institution || !style.role) return "";
    const label = style.career ? style.career + " · " + style.institution + style.role
      : style.institution + " · " + style.role;
    return `<span class="investor-affiliation">${esc(label)}</span>`;
  }
  function viewLink(url, label) {
    try {
      const parsed = new URL(url);
      if (parsed.protocol === "https:" && !parsed.username && !parsed.password) return link(url, label);
    } catch { /* Only validated links can be opened. */ }
    return esc(label);
  }
  function filingLink(item) {
    // Fixed landing pages. The ticker is shown locally, never sent in the URL.
    const source = {
      A: ["https://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure%2Flist%2Fsearch", "巨潮资讯"],
      HK: ["https://www1.hkexnews.hk/search/titlesearch.xhtml?lang=zh", "港交所披露易"],
      US: ["https://www.sec.gov/edgar/search/", "SEC EDGAR"]
    }[item.target.market];
    if (!Array.isArray(source) || (!["buffett","lynch","marks","soros","duan","qiu","deng","zhang"].includes(item.style) &&
        !/财报|定期报告|年报|季报|公告/.test(item.answer?.action || ""))) return "";
    const code = item.target.id.replace(/\.(SZ|SH|BJ|HK)$/i, "");
    return `<p class="research-filings">${viewLink(source[0], source[1] + " 查公告")}　输入 ${esc(code)} 或公司名，查找已披露的资料。</p>`;
  }
  function workKey(params) {
    return JSON.stringify([params.report_id, params.event_id, params.asset_id, params.provider, params.web, params.style]);
  }
  function singleRequest(params) {
    const key = workKey(params);
    if (!inFlight.has(key)) {
      const run = api("investment", params).finally(() => inFlight.delete(key));
      inFlight.set(key, run);
    }
    return inFlight.get(key);
  }
  function assetLine(t) {
    const role = [t.role, t.basis, t.id && t.horizon ? "研究期 " + t.horizon : ""].filter(Boolean);
    return `<span class="research-role">${esc(role.join(" · "))}</span><p>${esc(t.note)}</p>
      ${t.peers || t.linked_note ? `<p class="research-peers">${esc(t.peers || t.linked_note)}</p>` : ""}`;
  }
  function cards(c, styles) {
    return styles.map(s => `<button type="button" data-style="${esc(s.id)}" aria-pressed="false" aria-controls="research-answer" ${c.configured || c.preview ? "" : "disabled"}>
        ${portrait(s.id)}<span class="method-wording">${byline(s)}${affiliation(s)}<small><em>${esc(s.method)}</em> · ${esc(s.focus)}</small></span>
        <span class="read-dot" hidden aria-label="已生成"></span></button>`).join("");
  }
  function matchLabel(c, target, styles) {
    const route = c.route?.orders.find(item => item.id === target.id);
    const local = styles.filter(s => s.market === "A").length;
    const roster = local === 3 ? "中外各 3 位" : local ? "中国投资人" : "海外投资人";
    return [route?.reason, route?.theme, roster, c.preview ? "合成演练" : "AI 模拟，非本人观点"].filter(Boolean).join(" · ");
  }
  function picker(c) {
    const target = c.targets[0];
    const name = t => t.name.toUpperCase() === t.id ? t.name : [t.name, t.id].filter(Boolean).join("  ");
    const choose = c.targets.length > 1
      ? `<select data-asset aria-label="选择本次研究的对象">${c.targets.map(t => `<option value="${esc(t.id)}" label="${esc(name(t))}">${esc(name(t))} · ${esc(t.role || t.basis)}</option>`).join("")}</select>`
      : `<strong>${esc(name(target))}</strong>`;
    const targetBlock = c.brief ? "" : `<section class="research-target"><div class="target-line">
      <span class="target-label">${c.targets.length > 1 && !c.targets[0].id ? "研究对象" : "与我的资产"}</span>${choose}<div class="target-meta">${assetLine(target)}</div></div></section>`;
    return `${targetBlock}
      <div class="research-heading"><h3>投资赋能</h3>
        <span data-route>${esc(matchLabel(c, target, c.styles))}</span>
        ${c.topic ? `<label class="research-search"><input type="checkbox" data-web>同时检索网页</label>` : ""}
      </div>
      <div class="method-grid" role="group" aria-label="${c.preview ? '选择离线演练方法' : '选择研究方法，按次调用模型'}">
      ${cards(c, c.styles)}
      </div>
      <div class="research-cost">${c.brief && !c.brief.ready ? "当前资料不足，暂不生成。请换个时段。" : c.preview ? "点击卡片试读预设练习，仅在本机展示，不调用模型或写入复盘。" : c.configured
        ? `选卡调用 ${esc(c.model)}，按用量计费。${c.brief ? Briefing.disclosure(c.brief) : "发送当前对象名称、关联主题和事件摘录，金额与持有状态留在本机。"}`
        : `当前服务未配置密钥，请在「设置与数据」查看 ${esc(c.model)} 的连接状态。`}
        ${!c.preview && c.provider !== "openai" ? "当前仅检索本机资料。" : ""}
      </div>
      <p class="web-notice" hidden>额外调用一次网页检索，可能产生费用。仅搜索「${esc(c.topic)}」，补充资料按检索时点标注。</p>
      <div class="method-comparison"></div>
      <div id="research-answer" aria-live="polite" aria-atomic="false"></div>`;
  }

  function prompts(style, target) {
    const lines = target.id && style.asset_thinking || style.thinking;
    return lines.map(line => line.replaceAll("{name}", () => target.name));
  }
  function progress(panel, style, target, web) {
    const dialog = panel.closest("dialog");
    const lines = prompts(style, target);
    panel.innerHTML = `<div class="research-progress">
      ${portrait(style.id)}
      <div><div class="progress-head">${byline(style)}
        <span class="progress-label">AI 模拟解读中<i aria-hidden="true"></i></span></div>
        <p role="status">${esc(lines[0])}</p>
        <small>${web ? "本机资料与公开网页" : "本机资料"} · 关闭详情后，请求仍会继续。</small></div></div>`;
    // Local prompts illustrate a lens. They never report invented API milestones.
    const text = panel.querySelector(".research-progress p");
    let timer, index = 0;
    function stop() {
      clearTimeout(timer);
      dialog.removeEventListener("close", stop);
    }
    function next() {
      if (!dialog.open || !text.isConnected) return stop();
      text.textContent = lines[++index];
      if (index + 1 < lines.length) timer = setTimeout(next, 4800);
    }
    if (lines.length > 1 && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
      timer = setTimeout(next, 4200);
      dialog.addEventListener("close", stop, {once: true});
    }
    return stop;
  }

  function webSource(item) {
    const source = item.external;
    if (!source) return "";
    const used = item.answer.evidence.includes("W");
    return `<div class="web-reference"><b>${used ? "网页补充" : "另查到的网页，未用于判断"}</b> · ${esc(date(source.retrieved_at))}
      <p>${esc(source.title)} ${source.links.map(l => viewLink(l.url, l.title)).join(" · ")}</p></div>`;
  }
  function references(item, style) {
    if (item.period) return Briefing.references(item, style);
    const {stats, local, run, answer} = item;
    const used = local.filter(r => answer.evidence.includes(r.id)).length;
    const total = (run.usage?.total_tokens || 0) + (run.web_usage?.total_tokens || 0);
    return `<details class="research-references"><summary>依据与局限 · 事件原文${used ? "、" + used + " 条本机资料" : ""}${answer.evidence.includes("W") ? "、网页引用" : ""}</summary>
      <p>${esc(style.limit)} ${viewLink(style.url, "方法参考")}</p>
      <p>本机资料截至 ${esc(date(item.cutoff))}。${stats.aggregate_only ? "仅使用本期公报的全国分类汇总，未传递关注城市。" : `在 ${stats.channels} 路近 ${stats.window_days} 天的标题中查找相关资料，每路最多 3,000 条。${local.length ? "相关报道可能来自同一消息。" : "未找到可补充的标题。"}${stats.partial.length ? "部分索引不可用，涉及" + esc(stats.partial.join("、")) + "。" : ""}`}</p>
      ${local.map(row => `<div class="local-ref">
          <span class="muted">${answer.evidence.includes(row.id) ? "已引用" : "关联阅读"} · ${esc(row.kind)} · ${esc(row.publisher)} · ${esc(row.published)} 北京时间</span>
          <button type="button" class="textbutton" data-local="${esc(row.article)}" data-channel="${esc(row.source)}" aria-expanded="false">${esc(row.title)} ↗</button>
          <div class="local-excerpt" hidden></div></div>`).join("")}
      <p>模型返回 ${esc(run.returned_model || "未提供名称")} · ${esc(run.seconds)} 秒${total ? " · " + total.toLocaleString() + " tokens" : ""}${item.external && !run.web_usage ? " · 沿用已查网页" : ""}。信息时点、资金和投资限制因人而异。</p>
      </details>`;
  }
  function result(item, style, archived = false) {
    const a = item.answer;
    return `<div class="research-result">
      <div class="result-heading">
        ${portrait(style.id)}<div class="result-author">${byline(style)}
          <div>${esc(style.method)} · ${esc(item.target.name)} · ${esc(item.target.role || item.target.basis)} · ${archived ? "已存模拟解读" : item.cached ? "已读模拟解读" : "AI 模拟解读"}</div>
        </div>
        ${archived ? "" : '<button type="button" class="textbutton" data-reselect>切换视角 ↑</button><button type="button" class="textbutton" data-renew>重新生成</button>'}
      </div>
      ${item.warning ? `<p class="research-warning">${esc(item.warning)}</p>` : ""}
      <div class="research-letter"><p>${esc(a.impact)}</p><p class="method-thesis">${esc(a.judgment)}</p></div>
      <p class="research-fact">消息依据　${esc(a.fact)}</p>
      ${webSource(item)}
      <section class="decision-block">
        <div class="reason-line"><span>今天就能做</span><div><p>${esc(a.action)}</p>${filingLink(item)}</div></div>
        <div class="reason-line"><span>下次核对</span><p>${esc(a.trigger)}</p></div>
        <div class="decision-fork"><div><b>更有把握的情形</b><p>${esc(a.confirm)}</p></div>
          <div><b>需要改判的情形</b><p>${esc(a.reject)}</p></div></div>
      </section>
      <div class="reason-line field-gap"><span>还缺什么</span><p>${esc(a.gap)}</p></div>
      ${archived ? "" : `<div class="research-save"><label>我的判断<select aria-label="我的判断" data-decision>${Object.entries(statuses).map(([k,v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
        <button type="button" class="primary" data-save-review>加入复盘</button><span role="status">判断和核对条件仅保存在本机。</span></div>`}
      ${references(item, style)}
    </div>`;
  }
  function comparison(entries, byAsset = false) {
    if (entries.length < 2) return "";
    const caption = byAsset ? `${esc(entries[0].style.method)} · 对照已读的 ${entries.length} 只证券`
                            : `对照已读的 ${entries.length} 个视角`;
    return `<details><summary>${caption}</summary>
      <div class="method-matrix">${entries.map(({item, style}) => `<section>
        ${byAsset ? `<strong>${esc(item.target.name + " · " + item.target.id)}</strong>` : byline(style)}
        <p>${esc(byAsset ? item.answer.impact : item.answer.judgment)}</p><p><b>行动</b> ${esc(item.answer.action)}</p>
        <p><b>反证</b> ${esc(item.answer.reject)}</p></section>`).join("")}</div>
      </details>`;
  }
  async function readLocal(button) {
    const box = button.nextElementSibling;
    box.hidden = !box.hidden;
    button.setAttribute("aria-expanded", String(!box.hidden));
    if (box.hidden || box.dataset.loaded) return;
    button.disabled = true;
    box.textContent = "读取本机归档…";
    try {
      const row = await api("catalog/article?" + new URLSearchParams({source: button.dataset.channel, id: button.dataset.local, layout:"1"}));
      box.innerHTML = Article.render(row.layout, row.content || "来源仅提供标题") +
        (row.truncated ? "<p>正文较长，仅展示部分内容。</p>" : "");
      box.dataset.loaded = "yes";
    } catch (error) { box.textContent = error.message; }
    finally { button.disabled = false; }
  }
  function attach(root, scope, c, onChanged) {
    const one = s => root.querySelector(s);
    const methods = new Map([...c.styles, ...(c.route?.alternates || [])].map(s => [s.id, s]));
    let styles = [...root.querySelectorAll("[data-style]")];
    const answers = new Map();
    const saved = new Set();
    const panel = one("#research-answer");
    const selector = one("[data-asset]");
    const search = one("[data-web]");
    let busy = false;
    let selected = null;
    readers.set(root, {
      sync,
      canFollow: () => !busy && !selected && !answers.size,
      advance(reportId, current) {
        // Only advance an untouched picker. Never mix two cutoffs in comparisons.
        if (!this.canFollow() || JSON.stringify(current) !== JSON.stringify(c)) return false;
        scope.report_id = reportId;
        delete root.dataset.archived;
        sync(true);
        return true;
      }
    });
    function target() {
      return c.targets.find(t => t.id === selector?.value) || c.targets[0];
    }
    function params(id) {
      return {...scope, asset_id: target().id, provider: c.provider, style: id, web: !!search?.checked};
    }
    const current = id => answers.get(workKey(params(id)));
    function sync(controlsOnly = false) {
      const entries = [];
      const archived = !!root.dataset.archived;
      styles.forEach(button => {
        const style = methods.get(button.dataset.style), item = current(style.id);
        button.disabled = (c.brief && !c.brief.ready) || (!c.configured && !c.preview) || busy || (archived && !item);
        button.setAttribute("aria-pressed", String(selected === style.id));
        button.querySelector(".read-dot").hidden = !item;
        if (item) entries.push({style, item});
      });
      if (selector) selector.disabled = busy || (archived && !answers.size);
      if (search) search.disabled = busy || (archived && !answers.size);
      root.querySelectorAll("[data-renew],[data-retry]").forEach(b => { b.disabled = archived; });
      one(".research-cost").hidden = archived;
      if (controlsOnly) return;
      const style = methods.get(selected);
      const peers = style && current(selected) ? c.targets.map(t =>
        ({style, item: answers.get(workKey({...params(selected), asset_id:t.id}))})).filter(e => e.item) : [];
      one(".method-comparison").innerHTML = comparison(entries) + comparison(peers, true);
      one(".method-grid").setAttribute("aria-busy", String(busy));
    }
    function reset() {
      selected = null;
      panel.innerHTML = "";
      one(".target-meta").innerHTML = assetLine(target());
      const order = c.route?.orders.find(item => item.id === target().id);
      if (order) {
        const next = order.styles.map(k => methods.get(k));
        one(".method-grid").innerHTML = cards(c, next);
        one("[data-route]").textContent = matchLabel(c, target(), next);
        styles = [...root.querySelectorAll("[data-style]")];
      }
      one(".web-notice").hidden = !search?.checked;
      sync();
    }
    function savedMark() {
      one(".research-save").innerHTML = '<b>已加入复盘</b><button type="button" class="textbutton" data-goto-reviews>去记录核对结果 →</button>';
    }
    function display(item, style) {
      panel.innerHTML = result(item, style);
      if (root.dataset.archived) panel.querySelectorAll("[data-renew]").forEach(b => { b.disabled = true; });
      if (item.saved || saved.has(item.ticket)) savedMark();
      UI.enhanceSelects(panel);
    }
    function reveal(block = panel) {
      if (block.closest("[hidden]")) return;
      const dialog = root.closest("dialog");
      const top = block.getBoundingClientRect().top;
      const bounds = dialog.getBoundingClientRect();
      const start = bounds.top + dialog.querySelector(".dialoghead").offsetHeight + 14;
      if (bounds.bottom - top < Math.min(bounds.bottom - start, block.offsetHeight) || top < start) {
        dialog.scrollTop += top - start;
      }
    }
    one(".method-comparison").addEventListener("toggle", e => {
      if (e.target.open && e.target.isConnected && root.closest("dialog")?.open) reveal(e.target);
    }, true);
    async function read(id, renew = false) {
      if (busy || (!c.configured && !c.preview) || (c.brief && !c.brief.ready)) return;
      const style = methods.get(id);
      if (!style || !styles.some(b => b.dataset.style === id)) return;
      if (root.dataset.archived && (renew || !current(id))) return;
      selected = id;
      if (c.preview) {
        sync();
        panel.innerHTML = `<section class="research-result">
          <div class="result-heading">${portrait(id)}<div>${byline(style)}
            <div class="research-role">公开方法演练 · ${esc(style.method)} · ${esc(target().name)}</div></div>
            <button type="button" class="textbutton" data-reselect>切换视角 ↑</button></div>
          <div class="research-letter"><p>${esc(c.preview.lenses[id])}</p>
          <p class="method-thesis">${esc(c.preview.check)}</p></div>
          <p class="research-role">合成示例 · 预设练习，未调用模型。正式模式可保存判断并跟踪验证。</p></section>`;
        reveal();
        return;
      }
      const payload = params(id);
      const prior = current(id);
      if (prior && !renew) {
        sync();
        display({...prior, cached: true}, style);
        reveal();
        return;
      }
      busy = true;
      sync();
      const stop = progress(panel, style, target(), payload.web);
      reveal();
      try {
        const response = await singleRequest(renew ? {...payload, renew: prior.ticket} : payload);
        if (!root.isConnected || !root.closest("dialog")?.open) return;
        if (response.report_id !== scope.report_id || response.event_id !== scope.event_id ||
            response.target.id !== payload.asset_id || response.style !== id ||
            response.web !== payload.web || response.run.provider !== c.provider)
          throw Error("本期对象发生变化，请重新打开事件。");
        answers.set(workKey(payload), response);
        display(response, style);
      } catch (error) {
        if (!root.isConnected || !root.closest("dialog")?.open) return;
        if (prior) display(prior, style);
        else panel.innerHTML = "";
        if (error.code === "report_changed") {
          // A billed request must never be retried for another snapshot.
          freeze(root);
          panel.insertAdjacentHTML("afterbegin", '<p role="alert" class="research-warning">资料已更新，本次未调用模型。请先核对新版内容。</p>');
          await onChanged(root);
          return;
        }
        panel.insertAdjacentHTML("afterbegin", `<div class="research-warning" role="alert">
          ${esc(error.message)} ${prior ? "已保留上一次解读。" : "可继续阅读原有解读。"}
          <button type="button" class="textbutton" data-retry>重试</button></div>`);
      } finally {
        stop();
        busy = false;
        if (root.isConnected && root.closest("dialog")?.open) { sync(); reveal(); }
      }
    }
    selector?.addEventListener("change", reset);
    search?.addEventListener("change", reset);
    root.addEventListener("click", async e => {
      const button = e.target.closest("button");
      if (!button || button.disabled || busy) return;
      if (button.dataset.style) return read(button.dataset.style);
      if (button.hasAttribute("data-reselect")) {
        const dialog = root.closest("dialog");
        dialog.scrollTop += root.getBoundingClientRect().top - dialog.getBoundingClientRect().top -
          dialog.querySelector(".dialoghead").offsetHeight - 9;
        one('[aria-pressed="true"]').focus({preventScroll:true});
        return;
      }
      if (button.hasAttribute("data-renew") || button.hasAttribute("data-retry")) return read(selected, !!current(selected));
      if (button.dataset.local) return readLocal(button);
      if (button.hasAttribute("data-goto-reviews")) {
        root.closest("dialog").close();
        document.querySelector('.nav[data-view="history"]').click();
        return;
      }
      if (button.hasAttribute("data-save-review")) {
        const item = current(selected);
        const decision = one("[data-decision]");
        button.disabled = true;
        decision.disabled = true;
        try {
          await api("investment/save", {ticket: item.ticket, status: decision.value});
          saved.add(item.ticket);
          if (button.isConnected) savedMark();
        } catch (error) {
          decision.disabled = button.disabled = false;
          button.nextElementSibling.textContent = error.message;
        }
      }
    });
    if (root.dataset.archived || c.brief) sync();
  }
  function mountPeriod(root, context, selected, onChanged) {
    const b = context.brief;
    const scope = {report_id:context.report_id, period:b.period, anchor:b.start, event_id:b.event_id};
    root.innerHTML = picker(context);
    UI.enhanceSelects(root);
    attach(root, scope, context, onChanged);
    const button = [...root.querySelectorAll("[data-style]")].find(el => el.dataset.style === selected);
    if (button && !button.disabled) button.click();
  }
  async function mount(root, snapshot, event, onChanged) {
    const scope = {report_id: snapshot.id, event_id: event.id, day: event.calendar_date || ""};
    const expand = root.closest("dialog").querySelector(".more-quote");
    expand?.addEventListener("click", () => {
      const more = expand.previousElementSibling;
      more.hidden = !more.hidden;
      expand.setAttribute("aria-expanded", String(!more.hidden));
      expand.textContent = more.hidden ? "… 展开原文" : "收起原文";
      if (more.hidden) root.closest("dialog").scrollTop = 0;
    });
    root.innerHTML = '<h3>投资赋能</h3><p class="muted small" role="status">正在匹配本期组合…</p>';
    try {
      const context = await api("investment/context?" + new URLSearchParams(scope));
      if (!root.isConnected || !root.closest("dialog")?.open) return;
      root.innerHTML = picker(context);
      UI.enhanceSelects(root);
      attach(root, scope, context, onChanged);
    } catch (error) {
      if (!root.isConnected || !root.closest("dialog")?.open) return;
      if (error.code === "report_changed" && await onChanged(root, true)) return;
      root.innerHTML = `<h3>投资赋能</h3><p role="status" class="research-warning">${esc(error.message)}</p>`;
    }
  }

  function freeze(root) {
    root.dataset.archived = "true";
    readers.get(root)?.sync(true);
  }
  async function follow(root, snapshot, event, active) {
    const reader = readers.get(root);
    if (!reader?.canFollow()) return false;
    const scope = {report_id: snapshot.id, event_id: event.id, day: event.calendar_date || ""};
    const context = await api("investment/context?" + new URLSearchParams(scope));
    return active() && root.isConnected && reader.advance(snapshot.id, context);
  }

  function record(item, styles) {
    const known = styles.find(s => s.id === item.style);
    // Enrich old snapshots for display without rewriting their saved text or source.
    const style = item.method ? {...known, ...item.method} : known ||
      {id: "", name: "已存视角", method: "历史方法", limit: "请查阅当时记录。", url: ""};
    return `<details class="review-item" data-ticket="${esc(item.ticket)}" data-revision="${item.revision}">
      <summary><span class="review-label">${esc(statuses[item.status])}</span>
        ${esc(item.target.name)} · ${byline(style)}<span class="review-when"> · ${esc(date(item.saved_at).slice(0,16))}</span>
        <span class="review-title">${esc(item.title)}</span>
        <span class="review-trigger">${esc(item.answer.trigger)}</span></summary>
      <div class="review-details">
        ${result(item, style, true)}
        <div class="review-log"><h3>我的核对结果</h3>
          ${item.notes.map(n => `<p><b>${esc(statuses[n.status])}</b> · ${esc(date(n.at))}<br>${esc(n.text)}</p>`).join("")}
          <label>补充新证据或记录判断变化<textarea rows="2" maxlength="600" placeholder="例如，已披露订单来自旧车型转单，撤回新增需求假设。"></textarea></label>
          <div class="review-tools"><select aria-label="复盘状态">${Object.entries(statuses).map(([k,v]) =>
              `<option value="${k}" ${item.status === k ? "selected" : ""}>${v}</option>`).join("")}</select>
            <button type="button" data-log class="primary">记录结果</button><span class="small muted" role="status"></span>
            <button type="button" class="textbutton" data-report="${esc(item.report_id)}">打开当时报告</button>
          </div>
        </div>
      </div>
    </details>`;
  }
  async function history(root, page = 1) {
    if (!root) return;
    try {
      const rows = await api("investment/reviews?page=" + page);
      if (!root.isConnected) return;
      if (!rows.total) {
        root.innerHTML = '<div class="panel review-panel review-empty"><h2>投资赋能 · 复盘</h2><p class="muted small">从工作台或单条资讯生成解读，点「加入复盘」，就能在这里核对判断。</p></div>';
        return;
      }
      const renderEntry = item => record(item, rows.styles);
      root.innerHTML = `<section class="panel review-panel"><div class="sectionhead"><h2>投资赋能 · 复盘</h2>
        <span class="small muted">${rows.total} 条本机记录 · 公开方法模拟</span></div>
        ${rows.items.map(renderEntry).join("")}
        ${rows.pages > 1 ? `<div class="actions review-pages"><button data-reviews="${rows.page-1}" ${rows.page === 1 ? "disabled" : ""}>上一页</button>
          <span>${rows.page} / ${rows.pages}</span><button data-reviews="${rows.page+1}" ${rows.page === rows.pages ? "disabled" : ""}>下一页</button></div>` : ""}
        </section>`;
      UI.enhanceSelects(root);
      root.onclick = async e => {
        const b = e.target.closest("button");
        if (!b || b.disabled) return;
        if (b.dataset.local) return readLocal(b);
        if (b.dataset.reviews) return history(root, Number(b.dataset.reviews));
        if (!b.hasAttribute("data-log")) return;
        const entry = b.closest("[data-ticket]");
        const field = s => entry.querySelector(s);
        const payload = {ticket: entry.dataset.ticket, status: field("select").value,
                         note: field("textarea").value, revision: Number(entry.dataset.revision)};
        b.disabled = true;
        field("textarea").disabled = field("select").disabled = true;
        try {
          const updated = await api("investment/review", payload);
          if (!entry.isConnected) return;
          entry.insertAdjacentHTML("afterend", renderEntry(updated));
          const fresh = entry.nextElementSibling;
          fresh.open = true;
          UI.enhanceSelects(fresh);
          fresh.querySelector('[role="status"]').textContent = "已记录，原判断已保留";
          entry.remove();
          fresh.querySelector("[data-log]").focus({preventScroll: true});
        } catch (error) {
          field('[role="status"]').textContent = error.message;
          field("textarea").disabled = field("select").disabled = b.disabled = false;
        }
      };
    } catch (error) {
      root.innerHTML = `<p role="alert" class="research-warning">无法读取投资复盘。 ${esc(error.message)}</p>`;
    }
  }
  return {available, mount, mountPeriod, portrait, readLocal, freeze, follow, quote, history, workKey, filingLink, prompts, byline, affiliation};
})();
if (typeof module !== "undefined") module.exports = Investment;
