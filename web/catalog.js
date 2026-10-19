"use strict";
const Catalog = (() => {
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const labels={events:'宏观事件与资讯',prices:'证券日行情',fx:'汇率观测'};
  const sourceLabel=s=>({'Tushare · npr':'Tushare · 国家政策法规库','Tushare · news':'Tushare · 新闻短讯','Tushare · major_news':'Tushare · 长篇通讯'}[s]||s);
  const sourceOrder=s=>{
    const official=['中国人民银行','国家统计局','Federal Reserve','BEA','BLS','Federal Reserve H.10'];
    if(official.includes(s)) return official.indexOf(s);
    if(s.startsWith('Tushare')) return 10+(['Tushare · npr','Tushare · news','Tushare · major_news'].includes(s)?['Tushare · npr','Tushare · news','Tushare · major_news'].indexOf(s):3);
    return 30;
  };
  const quality={valid:'基础校验通过',warning:'有质量提示',excluded:'已停用来源'};
  const flags={legacy_excerpt_only:'首次留存仅有摘录',missing_original_url:'缺少原文链接',excluded_source:'来源已停用',excerpt_truncated:'正文为截取内容'};
  const count=(n)=>Number(n).toLocaleString('zh-CN');
  const date=(s)=>s?esc(s.replaceAll('-','/')):'未知';
  const stamp=(s)=>s?esc(Display.date(s)):'未知';
  async function get(path) {
    return Net.json('/api/catalog'+path);
  }
  function view() {
    return `<section id="catalog-app"><div class="pagehead"><div><h1>数据启动台</h1><div class="muted small">本地库存浏览与人工导入 · 不触发自动采集或模型调用</div></div><span class="pill gray">静态数据基线</span></div><div id="catalog-summary" aria-live="polite"><div class="panel">正在读取本地库存…</div></div><section id="catalog-browser" hidden><div class="sectionhead"><h2>浏览已入库记录</h2><span class="small muted">每页 25 条</span></div><form id="catalog-filters" class="panel catalog-filters"><label>数据类别<select id="catalog-kind">${Object.entries(labels).map(([v,n])=>`<option value="${v}">${n}</option>`).join('')}</select></label><label id="catalog-source-label">来源<select id="catalog-source"><option value="">全部来源</option></select></label><label>关键词<input id="catalog-query" maxlength="120" placeholder="标题、摘要或记录编号"></label><button type="submit">搜索</button><button type="button" id="catalog-clear">重置</button></form><div id="catalog-records" aria-live="polite"></div></section><section id="catalog-import-head" class="sectionhead"><h2>补充事件或行情</h2><span class="small muted">人工导入 · JSON / CSV，最大 2 MB</span></section><section id="catalog-import" class="panel"><p class="small muted">事件必须含来源链接和资料可得时间；人工导入会单独标识，与联网采集的记录分开追溯。</p><label>数据类型<select id="import-type"><option value="events">宏观事件</option><option value="prices">收盘行情</option></select></label><label>选择文件<input id="import-file" type="file" accept=".json,.csv"></label><button class="primary" data-action="import">导入并校验</button><p class="small"><a href="/api/example?type=events">下载事件 JSON 示例</a><br><a href="/api/example?type=prices">下载行情 CSV 示例</a></p><div class="divider"></div><h3>事件后更新</h3><p class="small muted">尚未有结构化实际值的事件显示“等待数据”；可导入同一 ID 的公布值或修订值，旧版本保留。导入后到历史页按当前时间生成回放以查看。港股未复权价格仅保存为原始行情，不生成受除权影响的事件收益。</p></section><dialog id="catalog-detail" aria-labelledby="catalog-detail-title"><div id="catalog-detail-content"></div></dialog></section>`;
  }
  async function mount(root) {
    const host=root.querySelector('#catalog-app');
    let overview,kind='events',source='',query='',page=1,seq=0,detailSeq=0;
    const find=(s)=>host.querySelector(s);
    function filterSources() {
      find('#catalog-kind').value=kind;
      // Refresh both controls so their custom triggers reflect the chosen source.
      find('#catalog-kind').dispatchEvent(new Event('change'));
      find('#catalog-source-label').innerHTML=`来源<select id="catalog-source"><option value="">全部来源</option>${overview.sources.filter(s=>s.category===kind).map(s=>`<option ${s.source===source?'selected':''} value="${esc(s.source)}">${esc(sourceLabel(s.source))}</option>`).join('')}</select>`;
      find('#catalog-query').placeholder=kind==='events'?'标题、摘要或事件编号':'证券代码、货币对或日期';
      UI.enhanceSelects(find('#catalog-filters'));
    }
    function showOverview() {
      const warning=overview.quality.find(x=>x.quality_status==='warning')?.count || 0;
      find('#catalog-summary').innerHTML=`${overview.housing ? `<section class="panel"><div class="sectionhead"><h3>70城住宅价格与房产资料</h3><button data-view="housing">进入房产观察 →</button></div><p>${count(overview.housing.months)} 个统计月 · ${count(overview.housing.facts)} 条版本事实 · ${count(overview.housing.documents)} 份利率／政策资料</p><p class="small muted">${date(overview.housing.first)} — ${date(overview.housing.last)}。在房产观察中按城市、房型、面积浏览逐月原值、官方链接和覆盖缺口。</p></section>` : ''}<div class="catalog-stats">${Object.entries(labels).map(([k,n])=>`<button class="panel catalog-stat" data-category="${k}"><span>${n}</span><strong>${count(overview.counts[k])}</strong><small>${k==='events'?'按事件去重':k==='prices'?'按证券与日期去重':'按货币对与日期去重'}</small></button>`).join('')}<div class="panel catalog-stat"><span>已入库来源</span><strong>${count(overview.sources.length)}</strong><small>不同类别与接口分别计数</small></div></div><div class="catalog-baseline small muted"><span>最近采集：${stamp(overview.latest_collection)}</span><span>本页读取：${stamp(overview.read_at)}</span></div><p class="notice">${count(warning)} 条事件有质量提示；${count(overview.event_versions)} 个保存事件版本已保留（含示例）。覆盖范围不代表逐日完整，也不代表事实已全面核实。日历与历史周报仍沿用各自的资料截止时间。</p><div class="sectionhead"><h2>已有数据来源</h2><span class="small muted">点击来源浏览记录</span></div><div class="catalog-sources">${overview.sources.map(s=>`<button class="panel catalog-source" data-source="${esc(s.source)}" data-category="${s.category}"><span class="small muted">${labels[s.category]}</span><strong>${esc(sourceLabel(s.source))}</strong><span>${count(s.count)} 条<span class="catalog-arrow">↗</span></span><small>${date(s.first)} — ${date(s.last)}</small></button>`).join('')}</div>`;
    }
    async function browse() {
      const request=++seq;
      find('#catalog-records').innerHTML='<div class="panel muted">正在读取记录…</div>';
      try {
        const data=await get('/records?'+new URLSearchParams({kind,source,q:query,page}));
        if (!host.isConnected||request!==seq) return;
        page=data.page;
        const headers=kind==='events'?['日期','事件与资讯','来源','质量状态','操作']:kind==='prices'?['日期','证券代码','收盘价','币种 / 口径','来源']:['日期','货币对','观测值','资料可得时间','来源'];
        const rows=data.rows.map(r=>kind==='events'?`<tr><td>${date(r.date)}</td><td><strong>${esc(r.title)}</strong><small>${esc(r.calendar_summary)}</small></td><td>${esc(sourceLabel(r.source))}</td><td><span class="pill ${r.quality_status==='warning'?'amber':'gray'}">${quality[r.quality_status]||'待核验'}</span></td><td><button data-catalog-event="${esc(r.id)}">详情</button></td></tr>`:kind==='prices'?`<tr><td>${date(r.date)}</td><td>${esc(r.id)}</td><td>${Number(r.value).toFixed(4)}</td><td>${esc(r.currency)} · ${r.adjustment==='adjusted'?'复权':'未复权'}</td><td>${esc(sourceLabel(r.source))}</td></tr>`:`<tr><td>${date(r.date)}</td><td>${esc(r.id)}</td><td>${Number(r.value).toFixed(4)}</td><td>${stamp(r.known_at)}</td><td>${esc(sourceLabel(r.source))}</td></tr>`).join('');
        find('#catalog-records').innerHTML=`<div class="panel"><div class="sectionhead"><h3>${labels[kind]}${source?' · '+esc(sourceLabel(source)):''}</h3><span class="small muted">${count(data.total)} 条结果</span></div>${data.total?`<div class="catalog-table-wrap"><table class="catalog-table"><thead><tr>${headers.map(h=>`<th scope="col">${h}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`:'<p class="empty-text">没有匹配记录。可更换来源或缩短关键词。</p>'}<div class="catalog-pagination"><button data-catalog-page="${page-1}" ${page<=1?'disabled':''}>上一页</button><span>第 ${page} / ${data.pages} 页</span><button data-catalog-page="${page+1}" ${page>=data.pages?'disabled':''}>下一页</button></div></div>`;
      } catch(e) {
        if (host.isConnected&&request===seq) find('#catalog-records').innerHTML=`<div class="panel">${esc(e.message)} <button id="catalog-retry-records">重试</button></div>`;
      }
    }
    async function openEvent(id) {
      const request=++detailSeq;
      const modal=find('#catalog-detail');
      find('#catalog-detail-content').innerHTML='<div class="dialogcontent"><span id="catalog-detail-title">正在读取正文…</span> <button id="catalog-close">关闭</button></div>';
      modal.showModal();
      try {
        const r=await get('/event?'+new URLSearchParams({id}));
        if (!host.isConnected||!modal.open||request!==detailSeq) return;
        const link=/^https:\/\//.test(r.source_url)?`<a href="${esc(r.source_url)}" target="_blank" rel="noopener noreferrer">${r.source_url.startsWith("https://tushare.pro/document/") ? "接口说明（无原文链接）" : "查看来源链接"} ↗</a>`:'';
        find('#catalog-detail-content').innerHTML=`<div class="dialoghead"><div><span class="small muted">库存资料 · ${quality[r.quality_status]||'待核验'}</span><h2 id="catalog-detail-title">${esc(r.title)}</h2></div><button id="catalog-close" aria-label="关闭库存详情">关闭</button></div><div class="dialogcontent"><p>${esc(sourceLabel(r.source))} · ${date(r.date)} · ${UI.country(r.country === "CN" ? "CN" : r.country === "US" ? "US" : "")}</p><p class="small muted">资料可得时间：${stamp(r.known_at)}<br>清洗版本：${esc(r.cleaner_version)}</p>${r.flags.length?`<p class="notice">${r.flags.map(f=>esc(flags[f]||f)).join('；')}</p>`:''}<h3>来源正文（清洗版）</h3><div class="quote">${esc(r.quote_clean)}</div><p>${link}</p><p class="small muted">此处浏览已入库资料，不生成资产影响分析。派生清洗正文不等于完整原始网页。</p></div>`;
      } catch(e) { if(host.isConnected&&modal.open&&request===detailSeq) find('#catalog-detail-content').innerHTML=`<div class="dialogcontent">${esc(e.message)} <button id="catalog-close">关闭</button></div>`; }
    }
    host.addEventListener('submit',e=>{e.preventDefault();kind=find('#catalog-kind').value;source=find('#catalog-source').value;query=find('#catalog-query').value.trim();page=1;void browse();});
    host.addEventListener('change',e=>{
      if(e.target.id==='catalog-kind'&&e.target.value!==kind) {kind=e.target.value;source='';page=1;filterSources();void browse();}
      else if(e.target.id==='catalog-source') {source=e.target.value;page=1;void browse();}
    });
    host.addEventListener('click',e=>{
      const b=e.target.closest('button');if(!b) return;
      if(b.dataset.category) {kind=b.dataset.category;source=b.dataset.source||'';query='';page=1;find('#catalog-query').value='';filterSources();void browse();find('#catalog-browser').scrollIntoView({behavior:'smooth',block:'start'});}
      if(b.dataset.catalogPage) {page=Number(b.dataset.catalogPage);void browse();find('#catalog-browser').scrollIntoView({behavior:'smooth',block:'start'});}
      if(b.dataset.catalogEvent) void openEvent(b.dataset.catalogEvent);
      if(b.id==='catalog-close') find('#catalog-detail').close();
      if(b.id==='catalog-retry-records') void browse();
      if(b.id==='catalog-clear') {kind='events';source='';query='';page=1;find('#catalog-query').value='';filterSources();void browse();}
    });
    try {
      overview=await get('');
      overview.sources.sort((a,b)=>sourceOrder(a.source)-sourceOrder(b.source)||a.source.localeCompare(b.source,'zh-CN'));
      if(!host.isConnected) return;
      showOverview();find('#catalog-browser').hidden=false;filterSources();await browse();
    } catch(e) {
      if(host.isConnected) {find('#catalog-summary').innerHTML=`<div class="panel">${esc(e.message)} <button id="catalog-retry">重试</button></div>`;find('#catalog-retry').addEventListener('click',()=>{root.innerHTML=view();void mount(root);});}
    }
  }
  return {view,mount};
})();
