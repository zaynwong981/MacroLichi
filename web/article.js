"use strict";
// Only data crosses the API. Every string, including chart labels, becomes escaped text.
const Article = (() => {
  function chart(series) {
    if (!series || series.points.length < 3) return "";
    const data = series.points, values = data.map(p => p.value);
    if (!values.every(Number.isFinite)) return "";
    const low = Math.min(...values, 0), high = Math.max(...values, 0);
    const height = high - low || 1;
    const y = v => 106 - (v - low) / height * 84;
    const x = i => 64 + i * 416 / (data.length - 1);
    const coords = data.map((p, i) => [x(i), y(p.value)]);
    const points = coords.map(pair => pair.join(",")).join(" ");
    const label = n => esc(String(Number(n.toPrecision(5))) + series.unit);
    const grid = [...new Set([high, 0, low])].map(v =>
      `<path class="article-axis" d="M60 ${y(v)}H488"/><text x="54" y="${y(v)+4}" text-anchor="end">${label(v)}</text>`).join("");
    return `<figure class="article-plot">
      <figcaption>${esc(series.name)} <span>根据原表绘制</span></figcaption>
      <svg viewBox="0 0 502 138" role="img" aria-label="${esc(series.name)}，数值见原表">
        ${grid}<polyline points="${points}" fill="none"/>
        ${coords.map(([cx,cy], i) => `<circle cx="${cx}" cy="${cy}" r="4"><title>${esc(data[i].label)}　${esc(data[i].display)}</title></circle>`).join("")}
        <text x="64" y="129">${esc(data[0].label)}</text><text x="480" y="129" text-anchor="end">${esc(data.at(-1).label)}</text>
      </svg></figure>`;
  }
  function table(part) {
    const span = (name,v) => Number.isInteger(v) && v > 1 && v <= 160 ? ` ${name}="${v}"` : "";
    const rows = (group, head) => group.map(row => `<tr>${row.map(c => {
      const tag = head || c.header ? "th" : "td";
      return `<${tag}${span("rowspan",c.rowspan)}${span("colspan",c.colspan)}${tag==="th" ? head?' scope="col"':' scope="row"' : ""}>${esc(c.text)}</${tag}>`;
    }).join("")}</tr>`).join("");
    const n = part.headings || 0;
    return `<div class="article-data${part.chart ? " with-plot" : ""}">
      <div class="article-scroll" ${part.rows.length>8 || part.rows.some(r=>r.length>5) ? 'tabindex="0" role="region" aria-label="可滚动数据表"' : ''}>
      <table>${part.caption ? "<caption>" + esc(part.caption) + "</caption>" : ""}
       ${n ? "<thead>" + rows(part.rows.slice(0,n),true) + "</thead>" : ""}
       <tbody>${rows(part.rows.slice(n),false)}</tbody>
      </table></div>${chart(part.chart)}</div>`;
  }
  function render(layout, text) {
    const quote = `<div class="quote" data-raw>${esc(text)}</div>`;
    const note = layout?.notice ? `<p class="article-notice">${esc(layout.notice)}</p>` : "";
    if (!layout?.parts?.length) return quote + note;
    const paragraphs = layout.parts.map(p => p.kind === "table" ? table(p) :
      `<p class="article-paragraph">${esc(p.text)}</p>`).join("");
    return `<div class="article-structure" data-raw>
      ${paragraphs}${note}<div class="article-proof"><span>${esc(layout.origin)}${layout.verified ? " · 已核对源本" : ""}</span>
      <details><summary>对照文本</summary>${quote}</details></div></div>`;
  }
  async function mount(box, snapshot, event, version) {
    if (!box || event.display_excluded || event.status === "conflict" || event.conflicting_sources?.length) return;
    const text = version?.quote || event.quote_clean || event.quote || "";
    const params = new URLSearchParams({report_id:snapshot.id, event_id:event.id, day:event.calendar_date || ""});
    if (version?.version) params.set("version", version.version);
    try {
      const layout = await api("article-layout?" + params);
      if (!box.isConnected || !box.closest("dialog")?.open) return;
      if (layout.parts?.length && !box.querySelector('[aria-expanded="true"]')) {
        box.innerHTML = render(layout, text);
      } else if (layout.notice) {
        box.insertAdjacentHTML("beforeend", `<p class="article-notice">${esc(layout.notice)}</p>`);
      }
    } catch { /* The saved quote is available even when source verification fails. */ }
  }
  return {render, mount};
})();
if (typeof module !== "undefined") module.exports = Article;
