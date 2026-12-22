"use strict";
const Catalog = (() => {
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const labels={events:'事件与历史摘录',prices:'证券日行情',fx:'汇率观测'};
  const sourceLabel=s=>({'Tushare · npr':'Tushare · 国家政策法规库','Tushare · news':'Tushare · 新闻短讯','Tushare · major_news':'Tushare · 长篇通讯'}[s]||s);
  const sourceOrder=s=>{
    const official=['中国人民银行','国家统计局','Federal Reserve','BEA','BLS','纽约联储经济日历','Federal Reserve H.10'];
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
  function view(offline=false) {
    return `<section id="catalog-app"><div class="pagehead"><div><h1>数据启动台</h1><div class="muted small">${offline?'浏览合成事件、行情和住宅样例':'核对来源、采集状态与入库记录'}</div></div><span class="pill gray">本机数据</span></div><div id="catalog-summary" aria-live="polite"><div class="panel">正在读取本地库存…</div></div><section id="catalog-browser" hidden><div class="sectionhead"><h2>浏览已入库记录</h2><span class="small muted">每页 25 条</span></div><form id="catalog-filters" class="panel catalog-filters"><label>数据类别<select id="catalog-kind">${Object.entries(labels).map(([v,n])=>`<option value="${v}">${n}</option>`).join('')}</select></label><label id="catalog-source-label">来源<select id="catalog-source"><option value="">全部来源</option></select></label><label>关键词<input id="catalog-query" maxlength="120" placeholder="标题、摘要或记录编号"></label><button type="submit">搜索</button><button type="button" id="catalog-clear">重置</button></form><div id="catalog-records" aria-live="polite"></div></section><details id="catalog-import-head" class="panel secondary-tool"><summary>补充事件或行情<span>导入 JSON / CSV，最大 2 MB</span></summary><section id="catalog-import"><p class="small muted">事件必须含来源链接和资料可得时间；人工导入会单独标识，与联网采集的记录分开追溯。</p><label>数据类型<select id="import-type"><option value="events">宏观事件</option><option value="prices">收盘行情</option></select></label><label>选择文件<input id="import-file" type="file" accept=".json,.csv"></label><button class="primary" data-action="import">导入并校验</button><p class="small"><a href="/api/example?type=events">下载事件 JSON 示例</a><br><a href="/api/example?type=prices">下载行情 CSV 示例</a></p><div class="divider"></div><h3>事件后更新</h3><p class="small muted">尚未有结构化实际值的事件显示“等待数据”；可导入同一 ID 的公布值或修订值，旧版本保留。导入后可到历史页按资料可得时间生成回放。港股未复权价格仅保存为原始行情，不生成受除权影响的事件收益。</p></section></details><dialog id="catalog-detail" aria-labelledby="catalog-detail-title"><div id="catalog-detail-content"></div></dialog></section>`;
  }
  async function mount(root, channelStart="") {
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
    const corpus = {key:'',day:'',q:'',page:1,request:0};
    const corpusDate = value => value ? esc(value.slice(0,10).replaceAll('-','/')) : '暂无';
    const corpusTime = value => value ? '<span class="corpus-date">'+corpusDate(value)+'</span> '+esc(value.slice(11,19)) : '暂无';
    function checkStatus(row) {
      if (row.status==='error') return '<span class="source-error">'+esc(row.detail)+'</span>';
      if (row.partial) return '<span class="source-error">'+esc(row.detail)+'</span>';
      if (["美联储公告","BLS 统计数据","SEC 公司披露"].includes(row.name)) return esc(row.detail);
      if (row.alternate) return '备用来源 · '+esc(row.alternate);
      if (row.pending_close) return esc(row.pending_close)+' 收盘价待补';
      if (row.pending_intervals || row.backfill_warning) return esc(row.detail);
      if (row.status==='empty') return '窗口内无记录';
      if (row.name.startsWith('资讯')) return '新增 '+count(row.count)+' 条'+(row.backfilled?' · 补录 '+count(row.backfilled)+' 条':'');
      return '已检查';
    }
    function archiveSection() {
      const sources = overview.corpus || [], checks = overview.checks || [];
      const failures = checks.filter(r=>r.status==='error');
      const pending = checks.filter(r=>r.pending_close || r.pending_intervals || r.backfill_warning);
      const alternate = checks.filter(r=>r.alternate);
      const known = sources.filter(x=>x.articles);
      const unreadable = sources.filter(x=>x.error);
      const countAll = known.reduce((n,x)=>n+x.articles,0);
      const latest = known.map(x=>x.latest).sort().at(-1);
      return `<section class="panel channels">
        <div class="sectionhead"><div><h2>资讯与政策档案</h2>
        <p class="small muted">${known.length ? `${count(known.length)} 路 · ${count(countAll)} 条清洗记录 · 最近资料 ${esc(latest?.slice(0,16).replaceAll('-','/'))}` : state.demo_mode?'离线演示使用合成事件，不含付费语料。':'可在「数据来源」选择资讯渠道。官方公告保存在下方事件记录中。'}</p></div>
        <div class="actions">${sources.some(r=>r.key==="broadcast" && r.articles) ? '<button data-channel="broadcast">新闻联播整理稿</button>' : ''}${known.length ? '<button id="browse-corpus">按日期查阅</button>' : ''}</div></div>
        ${unreadable.length ? `<p class="source-error">索引暂不可读 · ${esc(unreadable.map(x=>x.name).join('、'))}</p>` : ''}
        ${known.length ? `<details id="corpus-details"><summary>各路覆盖与清洗结果</summary>
          <p class="muted small">含命令行归档。联播按播出日展示，其他来源查询截止为已查时段的最晚终点（北京时间，不含该秒）。历史可能有空档，按日期查阅可核对当天覆盖。</p>
          <p class="muted small">原始行含重叠查询。按来源、发布时间和内容去重，保留改稿。隔离行只保留源本。</p>
          <div class="catalog-table-wrap"><table class="catalog-table corpus-table"><thead>
            <tr><th>来源</th><th>最早发布</th><th>最新发布</th><th>查询截止</th><th>原始行</th><th>已入索引</th><th>隔离</th><th>查阅</th></tr></thead>
            <tbody>${sources.map(x=>`<tr><td>${esc(x.name)}</td><td class="corpus-date">${corpusDate(x.first)}</td><td>${corpusTime(x.latest)}</td><td>${corpusTime(x.through)}</td>
              <td>${count(x.raw_rows || 0)}</td><td>${count(x.articles || 0)}</td><td>${count(x.rejected || 0)}</td>
              <td>${x.articles ? `<button class="textbutton" data-channel="${esc(x.key)}">浏览</button>` : esc(x.error||'暂无')}</td></tr>`).join('')}</tbody>
          </table></div></details>` : ''}
        ${checks.length ? `<details id="check-details"><summary>工作台更新记录 · ${failures.length ? `<span class="source-error">${failures.length} 路未更新，${esc(failures.map(x=>x.name).join('、'))}</span>` : '各路已检查'}${pending.length?' · '+pending.length+' 路待补':''}${alternate.length?' · '+alternate.length+' 路使用备用来源':''}</summary>
          <div class="catalog-table-wrap"><table class="catalog-table corpus-table"><thead><tr><th>来源</th><th>最近检查</th><th>最新有效日期</th><th>状态</th></tr></thead>
          <tbody>${checks.map(x=>`<tr><td>${esc(x.name)}</td><td>${stamp(x.checked_at)}</td><td>${x.latest?.includes('T') ? stamp(x.latest) : esc(x.latest||'暂无')}</td>
            <td>${checkStatus(x)}</td></tr>`).join('')}</tbody></table></div></details>` : ''}
        <div id="channel-reader" hidden></div>
      </section>`;
    }
    function openChannel(key) {
      const rows=overview.corpus.filter(x=>x.articles);
      const s=rows.find(x=>x.key===key)||rows[0];
      if (!s) return;
      const hostReader=find('#channel-reader');
      Object.assign(corpus,{key:s.key,day:s.latest.slice(0,10),q:'',page:1});
      hostReader.hidden=false;
      hostReader.innerHTML=`<form id="channel-filters" class="channel-filters">
        <label>语料来源<select id="channel-key">${rows.map(x=>`<option value="${esc(x.key)}" ${x.key===s.key?'selected':''}>${esc(x.name)}</option>`).join('')}</select></label>
        <label>发布日期<input type="date" required id="channel-day" value="${corpus.day}" max="${Display.dayKey(new Date())}"></label>
        <label>关键词<input id="channel-query" maxlength="120" placeholder="标题或正文前 180 字"></label>
        <button type="submit">查询</button><button type="button" id="channel-close">收起</button></form><div id="channel-rows" aria-live="polite"></div>`;
      UI.enhanceSelects(hostReader);
      find('#channel-filters').onsubmit=e=>{
        e.preventDefault();e.stopPropagation();
        Object.assign(corpus,{key:find('#channel-key').value,day:find('#channel-day').value,q:find('#channel-query').value.trim(),page:1});
        void queryChannel();
      };
      // Keep the day and query when comparing coverage across publishers.
      // Invalid dates must not leave the old source's results under the new label.
      find('#channel-key').onchange=()=>{
        const form=find('#channel-filters');
        if (!form.checkValidity()) {
          corpus.request++;
          find('#channel-rows').textContent='请选择有效的发布日期。';
        }
        form.requestSubmit();
      };
      find('#channel-close').onclick=()=>{ corpus.request++;hostReader.hidden=true; };
      hostReader.scrollIntoView({block:'start'});
      void queryChannel();
    }
    async function queryChannel(){
      const seq=++corpus.request;
      const dest=find('#channel-rows');
      dest.innerHTML='<p class="muted">正在读取本地语料…</p>';
      try {
        const data=await get('/corpus?'+new URLSearchParams({source:corpus.key,day:corpus.day,q:corpus.q,page:corpus.page}));
        if (!dest.isConnected || seq!==corpus.request) return;
        corpus.page=data.page;
        const clear=corpus.q ? '<button type="button" class="textbutton" id="clear-channel-query">清空关键词</button>' : '';
        const coverage = data.coverage === 'checked' ? (data.date_only ? '已按播出日复查' : '已查询全天')
          : data.coverage === 'unseen' ? '本机尚未采集这一天的资料'
          : data.date_only ? '当晚暂存，待按日复查'
          : data.through ? '仅查到 ' + esc(data.through.slice(11)) + ' 之前' : '仅查询部分时段';
        if (!data.total) {
          const {previous, following} = data.empty;
          const note = data.coverage === 'unseen' ? '' : data.date_only && !corpus.q ? '，无可展示稿件' : '，未找到匹配记录';
          dest.innerHTML=`<p class="muted">${esc(data.day)} · ${coverage}${note}。</p><div class="actions">
            ${clear}
            ${corpus.q && (previous || following) ? '<span class="small muted">查相邻有记录日期的全部内容</span>' : ''}
            ${previous ? `<button data-channel-day="${previous}">往前查 · ${corpusDate(previous)}</button>` : ''}
            ${following ? `<button data-channel-day="${following}">往后查 · ${corpusDate(following)}</button>` : ''}</div>`;
          return;
        }
        dest.innerHTML=`<p class="small muted">${esc(data.day)} · ${count(data.total)} 条结果 · ${coverage} ${clear}</p>${data.rows.map(r=>`<div class="corpus-item">
          <span>${esc(data.date_only ? r.style : r.published.slice(11))}</span><span>${esc(r.publisher)}</span>
          <button class="textbutton" data-article="${esc(r.id)}">${esc(r.title)}</button></div>`).join('')}
          <div class="catalog-pagination"><button data-channel-page="${data.page-1}" ${data.page<=1?'disabled':''}>上一页</button>
          <span>第 ${data.page} / ${data.pages} 页</span><button data-channel-page="${data.page+1}" ${data.page>=data.pages?'disabled':''}>下一页</button></div>`;
      } catch(e) { if(seq===corpus.request) dest.textContent=e.message; }
    }
    async function readArticle(id) {
      const seq=++detailSeq;
      const source=corpus.key;
      const dialog=find('#catalog-detail'),dest=find('#catalog-detail-content');
      dest.innerHTML='<div class="dialogcontent"><span id="catalog-detail-title">正在读取正文…</span> <button id="catalog-close">关闭</button></div>';
      dialog.showModal();
      try {
        const a=await get('/article?'+new URLSearchParams({source,id,layout:'1'}));
        if(!host.isConnected||seq!==detailSeq||!dialog.open)return;
        dest.innerHTML=`<div class="dialoghead"><div><span class="small muted">${esc(a.publisher)} · ${esc(a.published)}</span><h2 id="catalog-detail-title">${esc(a.title)}</h2></div><button id="catalog-close">关闭</button></div>
          <div class="dialogcontent"><p><a href="${esc(a.url)}" target="_blank" rel="noopener noreferrer">${a.cleaned_only?'新闻联播栏目页 · Tushare 供稿，荔观整理':a.url.startsWith('https://tushare.pro/document/')?'Tushare 接口说明 · 未提供原文链接':'查看原文'} ↗</a></p>
          ${Article.render(a.layout, a.content || '来源仅提供标题')}
          <p class="small muted">${a.truncated?'超长正文已截取，完整源本保存在本机。':''}${a.flags.includes('derived_title')?'标题取自正文。':''}本机首次取得 ${stamp(a.known_at)} · 清洗版本 ${esc(a.cleaner)}</p>
          ${a.cleaned_only ? `<p class="small muted">${esc(a.style)} · 仅提供播出日，原始响应独立保留。${a.style==='合辑'?'原稿缺少可靠分隔，保留整辑顺序。':''}</p>` : `<details><summary>核对源本</summary><p class="small digest">SHA-256 · ${esc(a.digest)}<br>响应内序号 ${a.position+1}</p>
          <p class="small muted">清洗可能省略表格格式或代码标签，可对照本机保存的原始正文字段。</p>
          <button type="button" id="compare-source">查看清洗前正文</button>
          <div id="original-text" class="quote" aria-live="polite" hidden></div></details>`}</div>`;
        if (a.cleaned_only) return;
        const toggle=find('#compare-source'), original=find('#original-text');
        toggle.onclick=async()=>{
          if (!original.hidden && original.dataset.loaded) {
            original.hidden=true;
            toggle.textContent='查看清洗前正文';
            return;
          }
          original.hidden=false;
          if (original.dataset.loaded) {
            toggle.textContent='收起清洗前正文';
            return;
          }
          toggle.disabled=true;
          original.textContent='正在核对响应摘要和行号…';
          try {
            const raw=await get('/article?'+new URLSearchParams({source,id,original:'1'}));
            if(!dest.isConnected||seq!==detailSeq||!dialog.open)return;
            if (raw.digest !== a.digest || raw.position !== a.position) throw new Error('源本位置有变化，请关闭后重新打开。');
            // Provider markup is evidence. Never parse it or request its embedded resources.
            original.textContent=(raw.source_text || '来源未提供正文。') +
              (raw.truncated?'\n仅显示前 60,000 字，完整内容保存在源本中。':'');
            original.dataset.loaded='1';
            toggle.textContent='收起清洗前正文';
          } catch(error) {
            original.textContent=error.message;
            toggle.textContent='重试核对';
          } finally {
            toggle.disabled=false;
          }
        };
      }catch(e){if(seq===detailSeq) dest.innerHTML=`<div class="dialogcontent">${esc(e.message)} <button id="catalog-close">关闭</button></div>`;}
    }

    function showOverview() {
      const warning=overview.quality.find(x=>x.quality_status==='warning')?.count || 0;
      find('#catalog-summary').innerHTML=`${archiveSection()}${overview.housing ? `<section class="panel"><div class="sectionhead"><h3>70城住宅价格与房产资料</h3><button data-view="housing">进入房产观察 →</button></div><p>${count(overview.housing.months)} 个统计月 · ${count(overview.housing.facts)} 条版本事实 · ${count(overview.housing.documents)} 份利率／政策资料</p><p class="small muted">${date(overview.housing.first)} — ${date(overview.housing.last)}。在房产观察中按城市、房型、面积浏览逐月原值、官方链接和覆盖缺口。</p></section>` : ''}<div class="sectionhead"><h2>基础资料库</h2><span class="small muted">含旧版资讯摘录，新增资讯与政策见上方档案</span></div><div class="catalog-stats">${Object.entries(labels).map(([k,n])=>`<button class="panel catalog-stat" data-category="${k}"><span>${n}</span><strong>${count(overview.counts[k])}</strong><small>${k==='events'?'按事件去重':k==='prices'?'按证券与日期去重':'按货币对与日期去重'}</small></button>`).join('')}<div class="panel catalog-stat"><span>基础资料来源</span><strong>${count(overview.sources.length)}</strong><small>不同类别与接口分别计数</small></div></div><div class="catalog-baseline small muted"><span>基础资料采集于 ${stamp(overview.latest_collection)}</span><span>本页读取于 ${stamp(overview.read_at)}</span></div><p class="notice">${count(warning)} 条事件有质量提示；${count(overview.event_versions)} 个保存事件版本已保留（含示例）。覆盖范围不代表逐日完整，也不代表事实已全面核实。日历与历史周报仍沿用各自的资料截止时间。</p><details class="panel secondary-tool"><summary>按来源浏览<span>${count(overview.sources.length)} 个来源</span></summary><div class="catalog-sources">${overview.sources.map(s=>`<button class="panel catalog-source" data-source="${esc(s.source)}" data-category="${s.category}"><span class="small muted">${labels[s.category]}</span><strong>${esc(sourceLabel(s.source))}</strong><span>${count(s.count)} 条<span class="catalog-arrow">↗</span></span><small>${date(s.first)} — ${date(s.last)}</small></button>`).join('')}</div></details>`;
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
        const r=await get('/event?'+new URLSearchParams({id,layout:'1'}));
        if (!host.isConnected||!modal.open||request!==detailSeq) return;
        const link=r.source_url?.startsWith("https://example.com/")?"合成样例":/^https:\/\//.test(r.source_url)?`<a href="${esc(r.source_url)}" target="_blank" rel="noopener noreferrer">${r.source_url.startsWith("https://tushare.pro/document/") ? "接口说明（无原文链接）" : "查看来源链接"} ↗</a>`:'';
        find('#catalog-detail-content').innerHTML=`<div class="dialoghead"><div><span class="small muted">库存资料 · ${quality[r.quality_status]||'待核验'}</span><h2 id="catalog-detail-title">${esc(r.title)}</h2></div><button id="catalog-close" aria-label="关闭库存详情">关闭</button></div><div class="dialogcontent"><p>${esc(sourceLabel(r.source))} · ${date(r.date)} · ${UI.country(r.country === "CN" ? "CN" : r.country === "US" ? "US" : "")}</p><p class="small muted">资料可得时间：${stamp(r.known_at)}<br>清洗版本：${esc(r.cleaner_version)}</p>${r.flags.length?`<p class="notice">${r.flags.map(f=>esc(flags[f]||f)).join('；')}</p>`:''}<h3>来源正文</h3>${Article.render(r.layout, r.quote_clean)}<p>${link}</p><p class="small muted">此处浏览已入库资料，不生成资产影响分析。派生清洗正文不等于完整原始网页。</p></div>`;
      } catch(e) { if(host.isConnected&&modal.open&&request===detailSeq) find('#catalog-detail-content').innerHTML=`<div class="dialogcontent">${esc(e.message)} <button id="catalog-close">关闭</button></div>`; }
    }
    host.addEventListener('submit',e=>{e.preventDefault();kind=find('#catalog-kind').value;source=find('#catalog-source').value;query=find('#catalog-query').value.trim();page=1;void browse();});
    host.addEventListener('change',e=>{
      if(e.target.id==='catalog-kind'&&e.target.value!==kind) {kind=e.target.value;source='';page=1;filterSources();void browse();}
      else if(e.target.id==='catalog-source') {source=e.target.value;page=1;void browse();}
    });
    host.addEventListener('click',e=>{
      const b=e.target.closest('button');if(!b) return;
      if(b.id==='browse-corpus'||b.dataset.channel) openChannel(b.dataset.channel);
      if (b.dataset.channelDay || b.id==='clear-channel-query') {
        if (b.dataset.channelDay) find('#channel-day').value=b.dataset.channelDay;
        find('#channel-query').value='';
        find('#channel-filters').requestSubmit();
      }
      if(b.dataset.channelPage) {
        corpus.page=Number(b.dataset.channelPage);
        find('#channel-reader').scrollIntoView({block:'start'});
        void queryChannel();
      }
      if(b.dataset.article) void readArticle(b.dataset.article);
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
      showOverview();find('#catalog-browser').hidden=false;filterSources();
      if (channelStart==="broadcast") openChannel("broadcast");
      await browse();
    } catch(e) {
      if(host.isConnected) {find('#catalog-summary').innerHTML=`<div class="panel">${esc(e.message)} <button id="catalog-retry">重试</button></div>`;find('#catalog-retry').addEventListener('click',()=>{render();});}
    }
  }
  return {view,mount};
})();
