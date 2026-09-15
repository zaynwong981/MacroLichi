"use strict";
const UI = (() => {
  const paths = {
    report: '<rect x="4" y="5" width="16" height="16" rx="2"/><path d="M8 3v4m8-4v4M4 11h16m-12 4h3m2 0h3"/>',
    assets: '<path d="M4 20V10h4v10m4 0V4h4v16m4 0H2"/>',
    history: '<path d="M3 10a9 9 0 1 1 2 8M3 4v6h6m3-4v7l4 2"/>',
    sources: '<path d="M5 3h10l4 4v14H5zM14 3v5h5M8 12h8m-8 4h8"/>',
    settings: '<path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="3"/><circle cx="16" cy="17" r="3"/>',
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
    if (focus && button.isConnected) button.focus();
  }
  function enhanceSelects(root) {
    close();
    root.querySelectorAll("select").forEach((select) => {
      if (select.dataset.enhanced) return;
      select.dataset.enhanced = "true";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "select-trigger";
      button.setAttribute("aria-haspopup", "listbox");
      button.setAttribute("aria-expanded", "false");
      const label = select.closest("label")?.firstChild?.textContent?.trim() || "选择选项";
      function sync() {
        button.replaceChildren(document.createTextNode(select.selectedOptions[0]?.textContent || "请选择"));
        button.insertAdjacentHTML("beforeend", icon("down"));
        button.setAttribute("aria-label", label + "：" + button.textContent);
      }
      sync();
      select.hidden = true;
      select.after(button);
      select.addEventListener("change", sync);
      function open() {
        close();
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
            select.selectedIndex = index;
            select.dispatchEvent(new Event("change", {bubbles: true}));
            close(true);
          });
          menu.append(item);
          return item;
        });
        document.body.append(menu);
        const rect = button.getBoundingClientRect();
        const below = window.innerHeight - rect.bottom - 12, above = rect.top - 12;
        const down = below >= Math.min(menu.scrollHeight, 280) || below >= above;
        menu.style.width = Math.min(Math.max(rect.width, 160), window.innerWidth - 24) + "px";
        menu.style.left = Math.max(12, Math.min(rect.left, window.innerWidth - menu.offsetWidth - 12)) + "px";
        menu.style.maxHeight = Math.max(0, Math.min(280, down ? below : above)) + "px";
        if (down) menu.style.top = rect.bottom + 6 + "px";
        else menu.style.bottom = window.innerHeight - rect.top + 6 + "px";
        active = {button, menu};
        button.setAttribute("aria-expanded", "true");
        button.setAttribute("aria-controls", menu.id);
        const enabled = choices.filter((x) => !x.disabled);
        (choices[select.selectedIndex] || enabled[0])?.focus({preventScroll: true});
        menu.addEventListener("keydown", (e) => {
          if (e.key === "Escape") { e.preventDefault(); close(true); }
          if (e.key === "Tab") { close(true); }
          if (["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) {
            e.preventDefault();
            const index = enabled.indexOf(document.activeElement);
            const next = e.key === "Home" ? 0 : e.key === "End" ? enabled.length - 1 : (index + (e.key === "ArrowDown" ? 1 : -1) + enabled.length) % enabled.length;
            enabled[next]?.focus();
          }
        });
      }
      button.addEventListener("click", (e) => { e.preventDefault(); active?.button === button ? close() : open(); });
      button.addEventListener("keydown", (e) => {
        if (["ArrowDown", "ArrowUp"].includes(e.key)) {e.preventDefault(); open();}
      });
    });
  }
  document.addEventListener("pointerdown", (e) => {
    if (active && !active.menu.contains(e.target) && !active.button.contains(e.target)) close();
  });
  window.addEventListener("resize", () => close());
  document.addEventListener("scroll", (e) => {
    if (active && !active.menu.contains(e.target)) close();
  }, true);
  document.querySelectorAll(".nav").forEach((button) => {
    button.insertAdjacentHTML("afterbegin", icon(button.dataset.view));
    button.title = button.getAttribute("aria-label");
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
  return {icon, country, enhanceSelects};
})();
