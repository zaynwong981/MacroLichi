"use strict";
const Housing = (() => {
  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const percent=v=>v==null?'官方缺值 / 未入库':`${v-100>=0?'+':''}${(v-100).toFixed(1)}%`;
  const money=v=>v==null?'未填写':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2});
  const link=(url,text)=>/^https?:\/\/example\.(?:com|org|net)\//.test(url)?'合成示例':`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(text)} ↗</a>`;
  let draft=null,dirty=false,city='深圳',market='second',area='all',metric='auto',scenarioDraft=null;
  function reportPanel(h) {
    return `<section class="housing-report"><div class="sectionhead"><h2>房产观察</h2><button class="textbutton" data-view="housing">城市趋势与房贷情景 →</button></div><div class="panel">${!h?'<p class="muted">该快照尚未包含房产模块。进入房产观察可查看最新本地基线，保存关注城市后生成新快照。</p>':!h.release?'<p class="muted">该截止时刻尚无已入库的住宅价格公报。</p>':`<div class="sectionhead"><strong>${esc(h.month)} · 关注城市背景</strong><span class="small muted">${link(h.release.source_url,h.release.source_name||'国家统计局')}</span></div><div class="housing-comparison">${h.profile.cities.map(c=>`<div><strong>${esc(c)}</strong>${h.facts.filter(f=>f.city===c).map(f=>`<p class="small">${f.market==='new'?'新房':'二手房'} · 环比 ${colored(f.mom)} / 同比 ${colored(f.yoy)}</p>`).join('')}</div>`).join('')}</div>${propertyPaths(h.profile,h.facts,h.documents)}<p class="small muted">公报 ${esc(Display.date(h.release.published_at))} · 本机可得 ${esc(Display.date(h.release.known_at))}。这是最近可得的月度背景，是否本周新发布以公报时间为准；不推算个人房产市值。</p>`}</div></section>`;
  }
  function propertyPaths(conf,facts,docs=[]) {
    if(!conf?.properties?.length)return '';
    return `<div class="housing-property-paths"><h3>与你已保存房产的关联</h3>${conf.properties.map(p=>{
      const fact=facts.find(f=>f.city===p.city&&f.market===p.market);
      const policies=docs.filter(d=>d.kind==='policy'&&(d.city==='全国'||d.city===p.city));
      const loan=p.loan;
      const loanNote=!loan?'未声明贷款，暂不判断LPR对个人月供的影响。':loan.kind==='fixed'?'固定利率商业房贷，当前合同不随LPR自动调整。':`浮动商业房贷 · 已录入年利率 ${loan.rate}% · 下次重定价 ${esc(loan.reset_date||'待补充')}。需核对${loan.tenor==='1y'?'1年期':'5年期以上'}LPR、合同加点 ${loan.spread_bp}bp 与银行执行日期，可在下方带入余额比较利率情景。`;
      return `<div class="housing-property-path"><strong>${esc(p.alias)} · ${esc(p.city)} · ${{self:'自住',rent:'出租',watch:'待购 / 关注'}[p.use]}</strong><p class="small">城市价格背景：${fact?`环比 ${percent(fact.mom)}，同比 ${percent(fact.yoy)}`:'尚无对应公报'}。城市整体变化不能直接换算为这套房的涨跌。</p><p class="small">${loanNote}</p><p class="small muted">${policies.length?`已保存 ${policies.length} 份全国／本地政策样本，可能有关，个人资格待核对。`:'该城市暂无已保存的地方政策样本，不能据此判断无政策变化。'} ${p.use==='watch'?'待购关注不计入持有资产。':''}</p></div>`;
    }).join('')}</div>`;
  }
  function view(offline=false) {
    return `<section id="housing-app"><div class="pagehead"><div><h1>房产观察</h1><div class="small muted">查看城市房价、贷款利率和月供变化</div></div>${offline?'':'<button id="housing-collect">检查官方来源</button>'}</div><p id="housing-status" class="small muted" role="status"></p><div id="housing-loading" class="panel">正在读取本机住宅价格…</div><div id="housing-content" hidden><section class="panel housing-controls"><label>城市<select id="housing-city"></select></label><label>住宅类型<select id="housing-market"></select></label><label>面积档<select id="housing-area"></select></label><label>曲线指标<select id="housing-metric"><option value="auto">样本均价优先</option><option value="yoy">同比变化（%）</option><option value="mom">环比变化（%）</option></select></label></section><div id="housing-market-view" aria-live="polite"></div><section><div class="sectionhead"><h2>我的关注与房产</h2><span class="small muted">只存本机 · 无需提供具体地址</span></div><div class="panel"><form id="housing-profile"><div id="housing-profile-fields"></div><div class="actions"><button type="button" id="housing-add">＋ 添加房产档案</button><button class="primary" type="submit" id="housing-save">保存并刷新周报</button><span id="housing-dirty" class="small muted"></span></div></form></div></section><details class="panel secondary-tool" id="housing-loan"><summary>商业房贷情景<span>比较利率变化前后的月供</span></summary><div><p class="small muted">填写当前剩余本金和期限，比较假设利率变化后的还款。公积金及组合贷暂不支持；LPR变化不等于合同立即重定价。</p><label>从已保存的房产带入<select id="housing-loan-select"><option value="">手动填写</option></select></label><form id="housing-scenario"><div id="housing-scenario-fields" class="housing-form-grid"></div><button class="primary" type="submit">计算情景</button></form><div id="housing-scenario-result" aria-live="polite"></div></div></details><details class="panel secondary-tool"><summary>政策与利率资料<span>全国与深圳的公开资料</span></summary><p class="small muted">资料截至各自公布日，后续是否修订、个人适用资格仍需核对原文。其他城市暂未建立地方政策库。</p><div id="housing-documents"></div></details><div id="housing-coverage-slot"></div></div></section>`;
  }
  const regions = {
    '华南': '广州 深圳 南宁 海口 韶关 湛江 惠州 桂林 北海 三亚',
    '华北': '北京 天津 石家庄 太原 呼和浩特 唐山 秦皇岛 包头',
    '华东': '上海 南京 杭州 宁波 合肥 福州 厦门 南昌 济南 青岛 无锡 徐州 扬州 温州 金华 蚌埠 安庆 泉州 九江 赣州 烟台 济宁',
    '华中': '郑州 武汉 长沙 洛阳 平顶山 宜昌 襄阳 岳阳 常德',
    '西北': '西安 兰州 西宁 银川 乌鲁木齐',
    '东北': '沈阳 大连 长春 哈尔滨 丹东 锦州 吉林 牡丹江',
    '西南': '重庆 成都 贵阳 昆明 泸州 南充 遵义 大理',
  };
  function cityGroups(cities) {
    return `<div class="housing-city-groups">${Object.entries(regions).map(([name,list])=>`<fieldset class="housing-city-region"><legend>${name}</legend><div class="housing-city-grid">${list.split(' ').filter(c=>cities.includes(c)).map(c=>`<label><input type="checkbox" data-hcity value="${esc(c)}" ${draft.cities.includes(c)?'checked':''}>${esc(c)}</label>`).join('')}</div></fieldset>`).join('')}</div>`;
  }
  function options(map,value) {return Object.entries(map).map(([v,n])=>`<option value="${esc(v)}" ${v===value?'selected':''}>${esc(n)}</option>`).join('');}
  const input=(label,key,value,type='text',extra='')=>`<label>${label}<input data-hfield="${key}" type="${type}" value="${esc(value??'')}" ${extra}></label>`;
  function loanFields(p,prefix='loan.') {
    return input('剩余本金（元）',prefix+'balance',p.balance,'number','min="0" max="1000000000000" step="0.01" required')+input('剩余期数（月）',prefix+'months',p.months,'number','min="1" max="600" step="1" required')+input('当前年利率（%）',prefix+'rate',p.rate,'number','min="0" max="30" step="0.0001" required')+`<label>还款方式<select data-hfield="${prefix}method">${options({annuity:'等额本息',principal:'等额本金'},p.method||'annuity')}</select></label><label>利率方式<select data-hfield="${prefix}kind">${options({floating:'浮动利率',fixed:'固定利率'},p.kind||'floating')}</select></label>`;
  }
  const colored = v => `<span class="${Display.changeClass(v==null ? null : v-100)}">${percent(v)}</span>`;
  function chart(rows, key) {
    const values=rows, w=920,h=240,p=40;
    if(!values.length)return '<p class="empty-text">该筛选下尚无已入库数据。</p>';
    const price = key==='price', unit=price?'元/㎡':'%';
    const value=r=>r[key]-(price?0:100);
    const points=values.filter(r=>r[key]!=null).map(value);
    if(!points.length)return '<p class="empty-text">该指标暂无观测。</p>';
    const min=price?Math.min(...points):Math.min(0,...points),max=Math.max(price?min:0,...points),range=Math.max(1,max-min);
    const X=i=>p+i*(w-2*p)/Math.max(1,values.length-1),Y=v=>h-p-(v-min)*(h-2*p)/range;
    // Separate paths at missing months rather than inventing observations.
    let paths=[],current=[];
    values.forEach((v,i)=>{if(v[key]==null){paths.push(current);current=[];return;}const prev=values[i-1];if(prev){const [y,m]=v.month.split('-').map(Number),[a,b]=prev.month.split('-').map(Number);if(y*12+m-a*12-b!==1 || !!prev.community!==!!v.community){paths.push(current);current=[];}}current.push(`${X(i)},${Y(value(v))}`);});paths.push(current);
    const ticks=[min,(max+min)/2,max];
    return `<div class="housing-chart-wrap"><svg class="housing-chart" viewBox="0 0 ${w} ${h}" role="group" aria-label="${esc(city)}${price?'样本均价':key==='yoy'?'同比变化':'环比变化'}，单位${unit}"><line x1="${p}" y1="${Y(price?min:0)}" x2="${w-p}" y2="${Y(price?min:0)}" class="housing-zero"/>${ticks.map(v=>`<text x="0" y="${Y(v)+4}">${price?v.toFixed(0):v.toFixed(1)+unit}</text>`).join('')}${paths.map(s=>`<polyline points="${s.join(' ')}" fill="none" class="housing-line"/>`).join('')}${values.flatMap((v,i)=>v[key]==null?[]:[`<circle cx="${X(i)}" cy="${Y(value(v))}" r="3" class="housing-dot ${Display.changeClass(price?(i && values[i-1].price!=null?v.price-values[i-1].price:null):value(v))}"/>`]).join('')}${values.map((v,i)=>{const step=(w-2*p)/Math.max(1,values.length-1),left=i===0?p:X(i)-step/2,right=i===values.length-1?w-p:X(i)+step/2;return `<rect class="housing-chart-hit" data-housing-point="${i}" x="${left}" y="${p}" width="${Math.max(1,right-left)}" height="${h-2*p}" role="button" tabindex="${i===values.length-1?0:-1}" aria-label="${esc(v.month)}，${price?money(v.price)+unit:percent(v[key])}"/>`;}).join('')}<text x="${p}" y="${h-8}">${esc(values[0].month)}</text><text x="${w-p}" y="${h-8}" text-anchor="end">${esc(values.at(-1).month)}</text></svg><div id="housing-chart-tooltip" class="housing-chart-tooltip" role="tooltip" hidden></div><p class="small muted housing-chart-hint">悬浮或点击查看每月数据 · 聚焦图表后可用左右方向键切换</p></div>`;
  }
  async function mount(root,api,onSaved,notice) {
    const host=root.querySelector('#housing-app'),find=s=>host.querySelector(s);
    let data,seq=0,busy=false;
    const offline=!host.querySelector("#housing-collect");
    const chartKey=()=>metric==='auto' ? (data.sample_prices?.length?'price':'yoy') : metric;
    const chartRows=()=>chartKey()==='price'?data.sample_prices:data.history;
    const say=m=>{if(host.isConnected)find('#housing-status').textContent=m;};
    function hideChartPoint() {
      const tip=find('#housing-chart-tooltip');
      if(tip)tip.hidden=true;
      host.querySelectorAll('[data-housing-point]').forEach(p=>{p.classList.remove('is-active');p.removeAttribute('aria-describedby');});
    }
    function showChartPoint(point,event) {
      const row=chartRows()[Number(point.dataset.housingPoint)];
      const tip=find('#housing-chart-tooltip'),wrap=point.closest('.housing-chart-wrap');
      if(!row||!tip||!wrap)return;
      hideChartPoint();
      const index=v=>v==null?'官方缺值':v.toFixed(1);
      tip.innerHTML=`<strong>${esc(row.month)} · ${esc(data.city)}</strong><div class="small muted">${esc(data.types[data.market])} · ${esc(data.areas[data.area])}</div><dl>${[['mom','环比'],['yoy','同比']].map(([key,label])=>`<div class="${metric===key?'is-selected':''}"><dt>${label}</dt><dd>${colored(row[key])}<small>原始指数 ${index(row[key])}</small></dd></div>`).join('')}</dl>`;
      if(chartKey()==='price')tip.innerHTML=`<strong>${esc(row.month)} · ${esc(data.city)}</strong><p>样本均价 ${money(row.price)} 元/㎡</p>`;
      tip.hidden=false;
      const bounds=wrap.getBoundingClientRect(),hit=point.getBoundingClientRect();
      const x=event?.clientX ?? (hit.left+hit.width/2),y=event?.clientY ?? hit.top;
      tip.style.left=Math.max(8,Math.min(x-bounds.left+12,bounds.width-tip.offsetWidth-8))+'px';
      tip.style.top=Math.max(0,Math.min(y-bounds.top-tip.offsetHeight-12,bounds.height-tip.offsetHeight))+'px';
      point.classList.add('is-active');point.setAttribute('aria-describedby',tip.id);
    }
    host.addEventListener('pointermove',e=>{
      const point=e.target.closest('[data-housing-point]');
      if(point)showChartPoint(point,e);
    });
    host.addEventListener('pointerout',e=>{
      if(e.target.closest('.housing-chart-wrap')&&!e.relatedTarget?.closest?.('.housing-chart-wrap'))hideChartPoint();
    });
    host.addEventListener('focusin',e=>{
      if(e.target.matches('[data-housing-point]'))showChartPoint(e.target);
    });
    host.addEventListener('focusout',e=>{
      if(e.target.matches('[data-housing-point]'))hideChartPoint();
    });
    host.addEventListener('click',e=>{
      const point=e.target.closest('[data-housing-point]');
      if(point)showChartPoint(point,e);
    });
    host.addEventListener('keydown',e=>{
      if(!e.target.matches('[data-housing-point]'))return;
      if(e.key==='Escape'){hideChartPoint();return;}
      if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
      e.preventDefault();
      const points=[...host.querySelectorAll('[data-housing-point]')],i=points.indexOf(e.target);
      const next=e.key==='Home'?0:e.key==='End'?points.length-1:Math.max(0,Math.min(points.length-1,i+(e.key==='ArrowRight'?1:-1)));
      points.forEach((p,n)=>p.setAttribute('tabindex',n===next?'0':'-1'));
      points[next].focus();
    });
    async function watchCollection() {
      if(!host.isConnected)return;
      const button=find('#housing-collect');
      try{
        const job=await api('job');say(job.message);
        if(job.status==='running'){busy=true;button.disabled=true;setTimeout(watchCollection,1800);}
        else{busy=false;button.disabled=false;await load();say(job.message);await onSaved(null);}
      }catch(e){busy=false;button.disabled=false;say(e.message+'；可重新进入房产观察读取任务状态');}
    }
    function readProfile() {
      if(!draft)return;
      const checked=[...host.querySelectorAll('[data-hcity]:checked')].map(x=>x.value);
      draft.cities=[...draft.cities.filter(c=>checked.includes(c)),...checked.filter(c=>!draft.cities.includes(c))];
      const summary=find('[data-hcities-summary]');
      if(summary)summary.textContent='关注城市（1–5个） · '+(draft.cities.join('、')||'尚未选择');
      host.querySelectorAll('[data-property]').forEach(box=>{
        const p=draft.properties[Number(box.dataset.property)];
        box.querySelectorAll('[data-hfield]').forEach(el=>{
          const key=el.dataset.hfield,value=el.type==='number'?(el.value===''?null:Number(el.value)):el.value;
          if(key.startsWith('loan.')){p.loan ||= {};p.loan[key.slice(5)]=value;}else p[key]=value;
        });
        if(!box.querySelector('[data-loan-toggle]').checked)p.loan=null;
      });
    }
    function mark() {dirty=true;find('#housing-dirty').textContent='有未保存修改（草稿保留至本页关闭）';}
    function showProfile() {
      find('#housing-profile-fields').innerHTML=`<details><summary data-hcities-summary>关注城市（1–5个） · ${draft.cities.map(esc).join('、')||'尚未选择'}</summary>${cityGroups(data.cities)}</details><p class="small muted">房产估值为本人录入的参考值，城市指数不会自动改写它。持有和待购分开记录。</p>${draft.properties.map((p,i)=>`<fieldset data-property="${i}" class="housing-property"><legend>${esc(p.alias||'新房产档案')}</legend><div class="housing-form-grid">${input('别名（不填门牌）','alias',p.alias,'text','maxlength="60" required')}<label>城市<select data-hfield="city">${options(Object.fromEntries(data.cities.map(c=>[c,c])),p.city)}</select></label><label>用途<select data-hfield="use">${options({self:'自住（持有）',rent:'出租（持有）',watch:'待购 / 关注'},p.use)}</select></label><label>参考市场<select data-hfield="market">${options(data.types,p.market)}</select></label>${input('本人参考估值（元，可空）','value',p.value,'number','min="0" step="0.01"')}${input('估值日期','value_date',p.value_date,'date')}${input('估值依据（填写估值时必填）','value_basis',p.value_basis,'text','maxlength="300"')}</div><label><input type="checkbox" data-loan-toggle="${i}" ${p.loan?'checked':''}>记录商业房贷（无贷款可填余额0）</label>${p.loan?`<div class="housing-form-grid">${loanFields(p.loan)}<label>挂钩LPR期限<select data-hfield="loan.tenor">${options({'1y':'1年期','5y':'5年期以上'},p.loan.tenor||'5y')}</select></label>${input('合同加点（bp）','loan.spread_bp',p.loan.spread_bp,'number','min="-1000" max="2000" step="0.01" required')}${input('下次重定价日（可空）','loan.reset_date',p.loan.reset_date,'date')}<label>重定价周期<select data-hfield="loan.reset_months">${options({'3':'3个月','6':'6个月','12':'12个月'},String(p.loan.reset_months||12))}</select></label></div>`:''}<button type="button" data-hremove="${i}" class="textbutton">删除该草稿档案</button></fieldset>`).join('')||'<p class="empty-text">还没有房产档案。只关注城市也可以保存和使用。</p>'}`;
      UI.enhanceSelects(find('#housing-profile-fields'));
      find('#housing-dirty').textContent=dirty?'有未保存修改（草稿保留至本页关闭）':'';
    }
    function scenarioFields(p={}) {
      find('#housing-scenario-fields').innerHTML=loanFields(p,'')+input('假设LPR变化（bp，-10 = 降10bp）','delta_bp',p.delta_bp??-10,'number','min="-1000" max="1000" step="0.01" required');
      UI.enhanceSelects(find('#housing-scenario-fields'));
    }
    function scenarioRead() {return Object.fromEntries([...find('#housing-scenario').querySelectorAll('[data-hfield]')].map(el=>[el.dataset.hfield,el.type==='number'?(el.value===''?null:Number(el.value)):el.value]));}
    function showMarket() {
      const rows=data.history,last=rows.at(-1),c=data.coverage,t=data.totals;
      const relatedCities=new Set([...data.profile.cities,...data.profile.properties.map(p=>p.city)]);
      const docs=data.documents.filter(d=>d.city==='全国'||relatedCities.has(d.city));
      find('#housing-market-view').innerHTML=`<div class="housing-stats">${[['环比',last?.mom],['同比',last?.yoy]].map(([n,v])=>`<div class="panel"><span class="small muted">${esc(city)} · ${esc(data.types[market])} · ${esc(data.areas[area])}</span><strong class="housing-number">${colored(v)}</strong><span>${n} · ${esc(last?.month||'暂无数据')}</span></div>`).join('')}<div class="panel"><span class="small muted">${offline?'合成样例覆盖':'官方公报覆盖'}</span><strong class="housing-number">${c.months}</strong><span>${esc(c.first||'—')} — ${esc(c.last||'—')}</span></div></div><section class="panel"><div class="sectionhead"><h2>${esc(city)}价格趋势</h2><span class="small muted">${chartKey()==='price'?'固定样本均价 · 元/㎡':'指数变化 · %'}</span></div>${chart(chartRows(),chartKey())}<p class="small muted">${chartKey()==='price'?`截至 ${esc(data.sample_prices.at(-1).month)} · ${link(data.sample_prices[0].source_url,'FBMQuant 百城固定样本')}，非官方样本均价。`:rows.some(r=>r.community)?'2006–2010 年取自 70cityprice 社区整理，属非官方口径。2011 年起采用国家统计局公报，两段分开绘制。':offline?'合成住宅价格指数，仅用于试读。':'国家统计局住宅价格指数。缺值与缺月留空。'}</p>${chartKey()==='price'?`<details><summary>查看各月样本均价（${data.sample_prices.length} 个月）</summary><div class="catalog-table-wrap"><table class="catalog-table"><thead><tr><th>统计月</th><th>元/㎡</th></tr></thead><tbody>${[...data.sample_prices].reverse().map(r=>`<tr><td>${esc(r.month)}</td><td>${money(r.price)}</td></tr>`).join('')}</tbody></table></div></details>`:`<details><summary>查看每月原值、发布时间与来源（${rows.length}个月）</summary><div class="catalog-table-wrap"><table class="catalog-table"><thead><tr><th>统计月</th><th>环比指数</th><th>同比指数</th><th>第三列原指标</th><th>基期</th><th>公布 / 本机可得</th><th>原文</th></tr></thead><tbody>${[...rows].reverse().map(r=>`<tr><td>${esc(r.month)}</td><td class="${Display.changeClass(r.mom==null?null:r.mom-100)}">${r.mom==null?'缺值':r.mom.toFixed(1)}</td><td class="${Display.changeClass(r.yoy==null?null:r.yoy-100)}">${r.yoy==null?'缺值':r.yoy.toFixed(1)}</td><td>${esc(r.extra_label||'未提供')} ${r.extra??''}</td><td>${r.base_year || '—'}</td><td><small>${esc(Display.date(r.published_at))}<br>${esc(Display.date(r.known_at))}</small></td><td>${(r.source_urls||[r.source_url]).map((url,i)=>link(url,r.community?'社区整理':i?'补表':'原表')).join(' / ')}</td></tr>`).join('')}</tbody></table></div></details>`}</section><section class="panel"><div class="sectionhead"><h2>关注城市对比</h2><span class="small muted">总体 · ${esc(c.last||'—')}</span></div><div class="housing-comparison">${draft.cities.map(city=>`<div><h3>${esc(city)}</h3>${data.latest.filter(f=>f.city===city).map(f=>`<p class="small">${esc(data.types[f.market])}<br>环比 ${colored(f.mom)} / 同比 ${colored(f.yoy)}</p>`).join('')||'<p>暂无数据</p>'}</div>`).join('')}</div><p class="small muted">比较变化幅度，可用样本均价见上方曲线。70城环比上涨／持平／下降：新房 <span class="change-up">${data.counts.new.up}</span> / <span class="change-flat">${data.counts.new.flat}</span> / <span class="change-down">${data.counts.new.down}</span>；二手房 <span class="change-up">${data.counts.second.up}</span> / <span class="change-flat">${data.counts.second.flat}</span> / <span class="change-down">${data.counts.second.down}</span>。</p></section>${propertyPaths(data.profile,data.latest,docs)}<section class="panel"><h3>已录入人民币资产范围</h3><div class="housing-comparison"><p>房产参考估值<br><strong>${money(t.property_value)} 元</strong></p><p>证券金额<br><strong>${money(t.financial_cny)} 元</strong></p><p>已声明房贷余额<br><strong>${money(t.loan_balance)} 元</strong></p>${t.complete?`<p>已录入总额 / 净额<br><strong>${money(t.gross)} / ${money(t.net)} 元</strong></p>`:'<p class="muted">金额、币种或贷款信息不完整<br>暂不展示总额与净额</p>'}</div><p class="small muted">${esc(t.note)} 此处统计已保存档案，草稿保存后更新。</p></section>`;
      find('#housing-coverage-slot').innerHTML=`<details class="panel" id="housing-coverage"><summary>数据覆盖与采集情况 · ${c.facts.toLocaleString()} 条事实 · ${c.missing.length} 个缺月</summary><p class="small">目标 ${esc(c.target_start)} — ${esc(c.target_end)}；官方原始缺值 ${c.official_missing_values||0} 项，保留为空。${c.missing.length?'缺月：'+c.missing.map(esc).join('、'):'目标区间连续覆盖，完整月份均为70城 × 2类住宅 × 4档。'}</p><p class="small muted">政策/LPR最近检查：${esc(Display.date(data.documents_collection?.checked_at))}，${data.documents_collection?.errors?.length||0} 项来源未更新。住房公报最近检查：${esc(Display.date(data.collection.ended_at||data.collection.checked_at))} · ${esc(data.collection.status||'尚未采集')}。每次采集保留原始HTML、哈希与版本；解析不完整时拒收整月，保留已有基线。本次公报失败 ${(data.collection.errors||[]).length} 项。${(data.collection.errors||[]).slice(0,10).map(x=>esc(x.month)+': '+esc(x.error)).join('；')}</p></details>`;
      const lprs=docs.filter(d=>d.kind==='lpr').sort((a,b)=>b.published_at.localeCompare(a.published_at));
      find('#housing-documents').innerHTML=`${lprs.length?`<article class="panel"><h3>贷款市场报价利率（LPR）</h3><p>${esc(lprs[0].date)} · 1年期 <strong>${lprs[0].rates['1y']}%</strong> · 5年期以上 <strong>${lprs[0].rates['5y']}%</strong></p><p class="small muted">本地最新已核验报价，${link(lprs[0].source_url,'中国货币网')}。不是银行合同执行利率。</p><details><summary>历史报价（${lprs.length}期）</summary>${lprs.map(d=>`<p class="small">${esc(d.date)} · 1年 ${d.rates['1y']}% / 5年以上 ${d.rates['5y']}%</p>`).join('')}</details></article>`:'<p class="panel muted">尚无已核验的LPR数据。情景计算可使用本人合同利率。</p>'}${docs.filter(d=>d.kind==='policy').map(d=>`<article class="panel"><span class="pill gray">${esc(d.city)} · 官方政策样本</span><h3>${esc(d.title)}</h3><p>${esc(d.summary)}</p><p class="small"><strong>适用条件：</strong>${esc(d.conditions)}</p><p class="small muted">公布 ${esc(Display.date(d.published_at))} · 生效 ${esc(d.effective_at||'以原文为准')}<br>个人适用资格待核对，尚未覆盖所有后续修订。</p><details><summary>查看保存的正文与核验范围</summary><p class="quote">${esc(d.quote)}</p><p class="small muted">${esc(d.verification)}</p></details><p>${link(d.source_url,d.source_name)}</p></article>`).join('')}`;
    }
    async function load(initial=false) {
      const current=++seq;say('正在读取…');
      try {
        const next=await api('housing?'+new URLSearchParams({city,market,area}));
        if(!host.isConnected||current!==seq)return;
        data=next;
        const loanSelect=find('#housing-loan-select'),previousLoan=loanSelect.value;
        const loans='<option value="">手动填写</option>'+data.profile.properties.filter(p=>p.loan).map(p=>`<option value="${esc(p.id)}">${esc(p.alias)}</option>`).join('');
        if(loanSelect.innerHTML!==loans){loanSelect.innerHTML=loans;loanSelect.value=previousLoan;}
        if(initial){
          if(!draft){draft=structuredClone(data.profile);city=draft.cities[0]||city;}
          for(const [id,map,val] of [['city',Object.fromEntries(data.cities.map(c=>[c,c])),city],['market',data.types,market],['area',data.areas,area]]) find('#housing-'+id).innerHTML=options(map,val);
          find('#housing-metric').value=metric;
          showProfile();scenarioFields(scenarioDraft||{});
          find('#housing-loading').hidden=true;find('#housing-content').hidden=false;
          // Initial default city can follow the saved watchlist.
          if(data.city!==city){void load();return;}
        }
        showMarket();say('');
      }catch(e){say(e.message);if(initial)find('#housing-loading').innerHTML=`<p>${esc(e.message)}</p><button id="housing-retry">重新读取</button>`;}
    }
    host.addEventListener('input',e=>{
      if(e.target.closest('#housing-profile')){readProfile();mark();}
      if(e.target.closest('#housing-scenario')){scenarioDraft=scenarioRead();find('#housing-scenario-result').replaceChildren();}
    });
    host.addEventListener('change',e=>{
      const id=e.target.id;
      if(['housing-city','housing-market','housing-area'].includes(id)){city=find('#housing-city').value;market=find('#housing-market').value;area=find('#housing-area').value;void load();}
      if(id==='housing-metric'){metric=e.target.value;if(data)showMarket();}
      if(e.target.hasAttribute('data-loan-toggle')){readProfile();const p=draft.properties[Number(e.target.dataset.loanToggle)];if(e.target.checked&&!p.loan)p.loan={tenor:'5y',method:'annuity',kind:'floating',spread_bp:0,reset_months:12};mark();showProfile();}
      if(e.target.closest('#housing-profile')){readProfile();mark();if(data)showMarket();}
      if(e.target.closest('#housing-scenario')){scenarioDraft=scenarioRead();find('#housing-scenario-result').replaceChildren();}
      if(id==='housing-loan-select'){const p=data.profile.properties.find(p=>p.id===e.target.value);scenarioDraft=p?.loan?{...p.loan,delta_bp:-10}:null;scenarioFields(scenarioDraft||{});find('#housing-scenario-result').innerHTML='';}
    });
    host.addEventListener('click',async e=>{
      const b=e.target.closest('button');if(!b)return;
      try {
        if(b.id==='housing-retry')void load(true);
        if(b.id==='housing-add'){readProfile();if(draft.properties.length>=20)throw Error('最多20项房产档案');draft.properties.push({alias:'',city,market,use:'watch',value:null,loan:null});mark();showProfile();host.querySelector('[data-property]:last-child input')?.focus();}
        if(b.hasAttribute('data-hremove')){readProfile();draft.properties.splice(Number(b.dataset.hremove),1);mark();showProfile();}
        if(b.id==='housing-collect'){
          if(busy)return;busy=true;b.disabled=true;
          try{await api('housing/collect',{});say('正在检查来源；可继续编辑，草稿保留。');setTimeout(watchCollection,1200);}catch(e){busy=false;b.disabled=false;throw e;}
        }
      }catch(e){notice(e.message);say(e.message);}
    });
    host.addEventListener('submit',async e=>{
      e.preventDefault();const form=e.target;
      if(form.id==='housing-profile'){
        readProfile();const outgoing=structuredClone(draft);
        outgoing.properties.forEach(p=>{if(p.loan)p.loan.reset_months=Number(p.loan.reset_months);});
        const controls=[...form.querySelectorAll('input,select,button')];controls.forEach(c=>c.disabled=true);
        try{const saved=await api('housing/profile',outgoing);draft=structuredClone(saved.profile);dirty=false;await onSaved(saved);if(host.isConnected){showProfile();await load();}notice('房产关注已保存，首页周报已更新为本地快照');}catch(e){say(e.message);notice(e.message);}finally{controls.forEach(c=>c.disabled=false);}
      }
      if(form.id==='housing-scenario'){
        const b=form.querySelector('button[type=submit]');if(b.disabled)return;b.disabled=true;
        try{const snapshot=scenarioDraft=scenarioRead();const r=await api('housing/scenario',snapshot);if(!host.isConnected||scenarioDraft!==snapshot)return;find('#housing-scenario-result').innerHTML=`<div class="notice"><strong>${r.current_rate}% → ${r.scenario_rate}% ${!r.applies?'（固定利率不受影响）':''}</strong><div class="housing-comparison"><p>首期月供<br>${money(r.current.first)} → ${money(r.scenario.first)} 元</p><p>末期月供<br>${money(r.current.last)} → ${money(r.scenario.last)} 元</p><p>剩余期总利息<br>${money(r.current.interest)} → ${money(r.scenario.interest)} 元</p></div><p>首期月供变化 <span class="${Display.changeClass(r.change_first)}">${money(r.change_first)} 元</span> · 总利息变化 <span class="${Display.changeClass(r.change_interest)}">${money(r.change_interest)} 元</span></p><p class="small">${esc(r.note)}</p></div>`;}catch(e){find('#housing-scenario-result').textContent=e.message;}finally{b.disabled=false;}
      }
    });
    await load(true);
    try{const job=await api('job');if(host.isConnected&&job.status==='running'&&job.kind==='housing')void watchCollection();}catch(e){say(e.message);}
  }
  return {view,mount,reportPanel};
})();
