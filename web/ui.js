"use strict";
const UI = (() => {
  const paths = {
    housing: '<path d="m3 10 9-7 9 7v11H3zM9 21v-8h6v8"/>',
    catalog: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    report: '<rect x="4" y="5" width="16" height="16" rx="2"/><path d="M8 3v4m8-4v4M4 11h16m-12 4h3m2 0h3"/>',
    assets: '<path d="M12 2v20m5-16H9a4 4 0 0 0 0 8h6a4 4 0 0 1 0 8H6"/>',
    history: '<path d="M3 10a9 9 0 1 1 2 8M3 4v6h6m3-4v7l4 2"/>',
    sources: '<path d="M5 3h10l4 4v14H5zM14 3v5h5M8 12h8m-8 4h8"/>',
    settings: '<path d="m9 3 1-2h4l1 2 2 1 2-.2 2 3-1 2v3l1 2-2 3-2-.2-2 1-1 2h-4l-1-2-2-1-2 .2-2-3 1-2v-3L3 7l2-3 2 .2z" transform="translate(0 1)"/><circle cx="12" cy="11" r="3"/>',
    left: '<path d="m15 5-7 7 7 7"/>',
    right: '<path d="m9 5 7 7-7 7"/>',
    first: '<path d="M5 5v14m13-14-7 7 7 7"/>',
    last: '<path d="M19 5v14M6 5l7 7-7 7"/>',
    down: '<path d="m6 9 6 6 6-6"/>',
    up: '<path d="m5 14 7-7 7 7M12 7v14M5 3h14"/>',
  };
  const icon = (name) => `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.down}</svg>`;
  // Explicit supported labels; never infer flags from an arbitrary region name.
  const country = (code) => ({CN: "🇨🇳 中国", US: "🇺🇸 美国", HK: "🇭🇰 中国香港", MO: "🇲🇴 中国澳门", TW: "中国台湾"}[code] || code || "地区未标注");
  let active = null, sequence = 0;
  function close(focus = false) {
    if (!active) return;
    const {button, menu} = active;
    menu.remove();
    button.setAttribute("aria-expanded", "false");
    button.removeAttribute("aria-controls");
    active = null;
    if (focus && button.isConnected) button.focus({preventScroll: true});
  }
  function enhanceSelects(root) {
    if (active && (!active.button.isConnected || root.contains(active.button))) close();
    root.querySelectorAll("select").forEach((select) => {
      if (select.dataset.enhanced) return;
      select.dataset.enhanced = "true";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "select-trigger";
      button.setAttribute("aria-haspopup", "listbox");
      button.setAttribute("aria-expanded", "false");
      const label = select.getAttribute("aria-label") || select.closest("label")?.firstChild?.textContent?.trim() || "选择选项";
      function sync() {
        if (active?.button === button && select.disabled) close();
        button.disabled = select.disabled;
        button.replaceChildren(document.createTextNode(select.selectedOptions[0]?.label || "请选择"));
        const sub = select.selectedOptions[0]?.dataset.sub;
        if (sub) {
          const note = document.createElement("span");
          note.className = "choice-sub";
          note.textContent = " " + sub;
          button.append(note);
        }
        button.insertAdjacentHTML("beforeend", icon("down"));
        button.setAttribute("aria-label", label + "：" + button.textContent);
      }
      sync();
      select.hidden = true;
      select.after(button);
      select.addEventListener("change", sync);
      // Async data modules may populate options or disable their whole form
      // after the initial mount. Keep the visible control in sync as well.
      const observer = new MutationObserver(sync);
      observer.observe(select,{childList:true,subtree:true,attributes:true,attributeFilter:['disabled']});
      function open() {
        close();
        if (select.disabled) return;
        const menu = document.createElement("div");
        menu.className = "select-menu";
        menu.id = "select-menu-" + ++sequence;
        menu.setAttribute("role", "listbox");
        menu.setAttribute("aria-label", label);
        const choices = Array.from(select.options).map((option, index) => {
          const item = document.createElement("button");
          item.type = "button";
          item.tabIndex = -1;
          item.setAttribute("role", "option");
          item.setAttribute("aria-selected", String(option.selected));
          item.textContent = option.textContent;
          item.disabled = option.disabled;
          item.addEventListener("click", () => {
            if (select.disabled || !select.isConnected) return close();
            if (select.selectedIndex === index) return close(true);
            select.selectedIndex = index;
            close(true);
            select.dispatchEvent(new Event("change", {bubbles: true}));
          });
          menu.append(item);
          return item;
        });
        // A modal dialog makes all body-level siblings inert, including a floating list.
        const modal = button.closest("dialog");
        (modal || document.body).append(menu);
        const rect = button.getBoundingClientRect();
        const bounds = modal?.getBoundingClientRect() || {
          left: 0, right: window.innerWidth, top: 0, bottom: window.innerHeight
        };
        const head = modal?.querySelector(".dialoghead")?.getBoundingClientRect();
        const inHeader = !!button.closest(".dialoghead");
        const lowerEdge = inHeader && head ? head.bottom : rect.bottom;
        const below = bounds.bottom - lowerEdge - 14;
        const above = inHeader ? 0 : rect.top - (head?.bottom || bounds.top) - 14;
        const maxWidth = bounds.right - bounds.left - 24;
        menu.style.minWidth = Math.min(Math.max(rect.width, 160), maxWidth) + "px";
        menu.style.maxWidth = Math.min(maxWidth, Math.max(rect.width, 430)) + "px";
        menu.style.width = modal || select.hasAttribute("data-brief-style") ? "max-content" : menu.style.minWidth;
        menu.style.left = Math.max(bounds.left + 12, Math.min(rect.left, bounds.right - menu.offsetWidth - 12)) + "px";
        const down = inHeader || below >= Math.min(menu.scrollHeight, 280) || below >= above;
        menu.style.maxHeight = Math.max(0, Math.min(280, down ? below : above)) + "px";
        if (down) menu.style.top = lowerEdge + 6 + "px";
        else menu.style.bottom = window.innerHeight - rect.top + 6 + "px";
        active = {button, menu, anchorTop:rect.top, anchorLeft:rect.left};
        button.setAttribute("aria-expanded", "true");
        button.setAttribute("aria-controls", menu.id);
        const enabled = choices.filter((x) => !x.disabled);
        const first = enabled.find(item => item.getAttribute("aria-selected") === "true") || enabled[0];
        if (!first) return close(true);
        function highlight(item) {
          item.focus({preventScroll: true});
          const top = item.offsetTop, bottom = top + item.offsetHeight;
          if (top < menu.scrollTop) menu.scrollTop = top;
          if (bottom > menu.scrollTop + menu.clientHeight) menu.scrollTop = bottom - menu.clientHeight;
        }
        highlight(first);
        menu.addEventListener("keydown", (e) => {
          if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(true); }
          if (e.key === "Tab") { close(true); }
          if (["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) {
            e.preventDefault();
            const index = enabled.indexOf(document.activeElement);
            const next = e.key === "Home" ? 0 : e.key === "End" ? enabled.length - 1 : (index + (e.key === "ArrowDown" ? 1 : -1) + enabled.length) % enabled.length;
            highlight(enabled[next]);
          }
        });
      }
      button.addEventListener("click", (e) => { e.preventDefault(); active?.button === button ? close() : open(); });
      button.addEventListener("keydown", (e) => {
        if (["ArrowDown", "ArrowUp"].includes(e.key)) {e.preventDefault(); open();}
      });
    });
  }
  document.addEventListener("close", (e) => {
    if (active && e.target.contains(active.menu)) close();
  }, true);
  document.addEventListener("pointerdown", (e) => {
    if (active && !active.menu.contains(e.target) && !active.button.contains(e.target)) close();
  });
  window.addEventListener("resize", () => close());
  document.addEventListener("scroll", (e) => {
    if (active && !active.menu.contains(e.target)) {
      const rect=active.button.getBoundingClientRect();
      // A queued scroll event from bringing the control into view should not
      // close a menu that was positioned after that scroll already happened.
      if(Math.abs(rect.top-active.anchorTop)>1 || Math.abs(rect.left-active.anchorLeft)>1) close();
    }
  }, true);
  document.querySelectorAll(".nav").forEach((button) => {
    button.insertAdjacentHTML("afterbegin", icon(button.dataset.view));
    button.title = button.getAttribute("aria-label");
  });
  document.querySelector('.skip-link').addEventListener('click', (event) => {
    event.preventDefault();
    document.querySelector('#main').focus();
  });
  const bottom = document.querySelector(".sidebar-bottom");
  bottom.innerHTML = '<span>个人研究空间</span><button type="button" id="sidebar-toggle"></button>';
  const toggle = document.querySelector("#sidebar-toggle");
  function collapse(value) {
    document.body.classList.toggle("sidebar-collapsed", value);
    toggle.innerHTML = icon(value ? "right" : "left");
    toggle.setAttribute("aria-expanded", String(!value));
    toggle.setAttribute("aria-label", value ? "展开菜单栏" : "收起菜单栏");
    toggle.title = toggle.getAttribute("aria-label");
  }
  let saved = false;
  try {saved = localStorage.getItem("macrolichi-sidebar-collapsed") === "true";} catch {}
  collapse(saved);
  toggle.addEventListener("click", () => {
    const value = !document.body.classList.contains("sidebar-collapsed");
    collapse(value);
    try {localStorage.setItem("macrolichi-sidebar-collapsed", String(value));} catch {}
  });
  const top = document.createElement("button");
  top.id = "back-top";
  top.title = "回到顶部";
  top.setAttribute("aria-label", "回到顶部");
  top.innerHTML = icon("up");
  top.hidden = true;
  document.body.append(top);
  window.addEventListener("scroll", () => {top.hidden = window.scrollY < 240;}, {passive: true});
  top.addEventListener("click", () => {
    window.scrollTo({top: 0, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth"});
    document.querySelector("#main").focus({preventScroll: true});
  });
  function fxChart(fx, cutoff) {
    const end = Display.dayKey(cutoff), start = Display.shiftDay(end, -29);
    const byDay = new Map(fx.series.map((r) => [r.date, r.value]));
    const days = Array.from({length:30}, (_,i) => ({date:Display.shiftDay(start,i), value:byDay.get(Display.shiftDay(start,i))}));
    const observed = days.filter((r) => Number.isFinite(r.value));
    if (!observed.length) return '<p class="muted small">近 30 天没有可得汇率观测。</p>';
    const values = observed.map((r) => r.value);
    const pad = Math.max((Math.max(...values)-Math.min(...values))*.15, .002);
    const min = Math.min(...values)-pad, max = Math.max(...values)+pad;
    const x = (i) => 58+i/29*266, y = (v) => 144-(v-min)/(max-min)*108;
    const points = days.flatMap((r,i) => Number.isFinite(r.value) ? [`${x(i)},${y(r.value)}`] : []).join(' ');
    const ticks = [0,1,2].map((i) => {const v=min+(max-min)*i/2;return `<line x1="58" x2="324" y1="${y(v)}" y2="${y(v)}" class="fx-gridline"/><text x="52" y="${y(v)+4}" text-anchor="end">${v.toFixed(4)}</text>`;}).join('');
    const labels = [0,14,29].map((i) => `<text x="${x(i)}" y="164" text-anchor="${i===0?'start':i===29?'end':'middle'}">${days[i].date.slice(5).replace('-','/')}</text>`).join('');
    return `<div class="fx-interactive"><div class="small muted">近 30 天 · 人民币 / 美元</div><div class="fx-plot"><svg viewBox="0 0 340 180" aria-label="${start} 至 ${end} 美元兑人民币日观测，空缺日不填补" role="img"><text x="58" y="19">USD/CNY</text>${ticks}<path d="M58 30V144H324" class="fx-axis"/><polyline points="${points}" class="fx-line"/>${labels}</svg><div class="fx-hit-grid">${days.map((r,i) => `<button type="button" data-fx-day="${r.date}" data-fx-value="${Number.isFinite(r.value)?r.value.toFixed(4):'无发布数据'}" tabindex="${i===29?0:-1}" aria-label="${r.date} ${Number.isFinite(r.value)?r.value.toFixed(4):'无发布数据'}"></button>`).join('')}</div></div><div class="fx-inspect" role="status">悬浮、点击或用方向键查看每日数值</div><p class="small muted">以报告截止日为终点；周末、假日及尚未发布的日期显示无数据，折线仅连接已有观测。</p></div>`;
  }
  function inspectFx(target) {
    const item = target.closest('[data-fx-day]');
    if (!item) return;
    const chart = item.closest('.fx-interactive');
    chart.querySelector('.fx-inspect').classList.add('visible');
    chart.querySelector('.fx-inspect').textContent = item.dataset.fxDay.replaceAll('-', '/') + ' · ' + item.dataset.fxValue;
    chart.querySelectorAll('[data-fx-day]').forEach((b) => {b.classList.toggle('selected', b===item); b.tabIndex=b===item?0:-1;});
  }
  document.addEventListener('pointerout', (e) => {
    const chart=e.target.closest('.fx-interactive');
    if (chart && !chart.contains(e.relatedTarget)) chart.querySelector('.fx-inspect').classList.remove('visible');
  });
  document.addEventListener('pointerover', (e) => inspectFx(e.target));
  document.addEventListener('focusin', (e) => inspectFx(e.target));
  document.addEventListener('click', (e) => inspectFx(e.target));
  document.addEventListener('keydown', (e) => {
    const item=e.target.closest('[data-fx-day]');
    if (item && ['ArrowLeft','ArrowRight'].includes(e.key)) {
      e.preventDefault();
      (e.key==='ArrowLeft'?item.previousElementSibling:item.nextElementSibling)?.focus();
    }
  });
  const clock = document.querySelector('.localbadge');
  function updateClock() {
    clock.textContent = new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).format(new Date()) + ' (GMT+8)';
  }
  updateClock();
  setInterval(updateClock, 1000);
  return {icon, country, enhanceSelects, fxChart};
})();
