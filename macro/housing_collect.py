"""Resumable official monthly releases. No model, credentials or synthetic fill."""
import gzip
import hashlib
import json
import re
import time
import zlib
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
from . import core, housing, sources, governance

DIRECTORY = 'https://www.stats.gov.cn/sj/zxfb/'
SOURCE = '国家统计局70城'


def months(start='2011-01', end=None):
    now = core.dt(core.now())
    index = now.year*12 + now.month-2
    end = end or f'{index//12:04d}-{index%12+1:02d}'
    y,m = map(int,start.split('-')); result=[]
    while f'{y:04d}-{m:02d}' <= end:
        result.append(f'{y:04d}-{m:02d}');m+=1
        if m==13:y+=1;m=1
    return result


def discover(store, capture, progress, max_pages=150):
    seed=Path(__file__).resolve().parents[1]/'resources'/'housing_sources.json'
    manifest=json.loads(seed.read_text()) if seed.exists() else {}
    manifest.update(store.get('housing_manifest',{}))
    manifest = {m:('https://' + url[7:] if url.startswith('http://www.stats.gov.cn/') else url) for m,url in manifest.items()}
    targets=set(months())
    # Re-read first page for new releases. Saved old links survive restarts.
    checkpoint=store.get('housing_discovery_page',0)
    for page in [0,*range(max(1,checkpoint),max_pages)]:
        if page and targets <= set(manifest):break
        url=DIRECTORY+('index.html' if page==0 else f'index_{page}.html')
        progress(f'发现官方月报：目录 {page+1}，已定位 {len(targets & set(manifest))}/{len(targets)} 月')
        try:
            raw=sources.request(url,timeout=25)
        except sources.SourceError as exc:
            # A migrated archive can end before the target. Still ingest all
            # discovered releases and expose the remaining months as gaps.
            capture.issue('housing_directory',str(page),'directory_unavailable',str(exc))
            break
        capture.raw(SOURCE,url,None,raw)
        soup=BeautifulSoup(raw,'html.parser')
        for a in soup.find_all('a',href=True):
            title=re.sub(r'\s+','',a.get('title') or a.get_text())
            m=re.search(r'(20\d{2})年(\d{1,2})月份?70个大中城市.*价格变动情况',title)
            if not m:continue
            month=f'{int(m[1]):04d}-{int(m[2]):02d}'
            link=urljoin(url,a['href'])
            if month in targets and urlparse(link).hostname=='www.stats.gov.cn' and '解读' not in title:
                manifest[month]=link
        store.put('housing_manifest',manifest)
        if page:store.put('housing_discovery_page',page)
        capture.heartbeat()
        time.sleep(.12)
    return manifest


def collect(store, progress=lambda msg:None, discover_pages=150, refresh=False, latest_only=False):
    capture=governance.Capture(store);accepted=[];errors=[]
    status={'status':'running','started_at':core.now(),'accepted':[],'errors':[]}
    store.put('housing_collection',status)
    try:
        manifest=discover(store,capture,progress,discover_pages)
        have={r['month'] for r in housing.release_rows(store)}
        latest=max((m for m in manifest if m in months()),default=None)
        # Recheck the latest release for official revisions; old complete
        # months are resumed from SQLite unless a full refresh is requested.
        todo=sorted(m for m in manifest if m in months() and (refresh or m not in have or m==latest))
        if latest_only:
            todo = [latest] if latest else []
        consecutive_network_errors=0
        for i,month in enumerate(todo):
            progress(f'采集70城：{month} · {i+1}/{len(todo)}')
            try:
                cached = None
                if not refresh and month != latest:
                    with store.connect() as c:
                        cached = c.execute('SELECT r.id,o.gzip_body FROM raw_responses r JOIN raw_objects o USING(sha256) WHERE r.url=? ORDER BY r.rowid DESC LIMIT 1',(manifest[month],)).fetchone()
                if cached:
                    import gzip
                    raw_id = cached['id']; raw = gzip.decompress(cached['gzip_body']).decode('utf-8')
                else:
                    raw=sources.request(manifest[month],timeout=25)
                    raw_id=capture.raw(SOURCE,manifest[month],None,raw)
                release,facts=housing.parse_release(raw,manifest[month])
                if release['month']!=month:raise ValueError('目录与公报月份不一致')
                housing.save_release(store,release,facts,raw_id,run_id=capture.id)
                accepted.append(month)
                consecutive_network_errors=0
            except (ValueError,sources.SourceError) as exc:
                errors.append({'month':month,'error':str(exc)})
                capture.issue('housing',month,'release_rejected',str(exc))
                consecutive_network_errors=consecutive_network_errors+1 if isinstance(exc,sources.SourceError) else 0
            status.update(accepted=accepted,errors=errors,checked_at=core.now())
            store.put('housing_collection',status)
            if consecutive_network_errors>=3:
                progress('官方来源连续连接失败，本次暂停；已有月份保留，下次从缺月继续')
                break
            time.sleep(.12)
        if not latest_only:
            complete_january_2011(store, capture)
        missing=[m for m in months() if m not in {r['month'] for r in housing.release_rows(store)}]
        status.update(status='partial' if errors or missing else 'complete',ended_at=core.now(),missing=missing,run_id=capture.id)
        with store.connect() as c:
            c.execute('UPDATE ingest_runs SET ended_at=?,status=?,summary=?,heartbeat_at=? WHERE id=?',(core.now(),status['status'],json.dumps(status,ensure_ascii=False),core.now(),capture.id))
        store.put('housing_collection',status)
        return status
    except Exception as exc:
        capture.fail(type(exc).__name__)
        status.update(status='error',ended_at=core.now(),error=str(exc))
        store.put('housing_collection',status)
        raise


def complete_january_2011(store, capture):
    """January area breakdowns were published with February's bulletin.

    Keep January's overall table, and use March's publication time for the
    combined revision. Do not make the late supplement available in February.
    """
    import gzip
    releases = {r['month']:r for r in housing.release_rows(store)}
    jan, feb = releases.get('2011-01'), releases.get('2011-02')
    if not jan or not feb: return
    if json.loads(jan['body']).get('available_areas') != ['all']: return
    with store.connect() as c:
        original = c.execute('SELECT * FROM housing_facts WHERE month=? AND version=?',('2011-01',jan['version'])).fetchall()
        raw = c.execute('SELECT r.id,o.gzip_body FROM raw_responses r JOIN raw_objects o USING(sha256) WHERE r.id=?',(feb['raw_id'],)).fetchone()
    if not raw: return
    inherited = [{k:f[k] for k in ('month','city','market','area','mom','yoy','extra','extra_label','base_year')} for f in original]
    release, facts = housing.parse_release(gzip.decompress(raw['gzip_body']).decode(), feb['source_url'], reference_month='2011-01', inherited_facts=inherited)
    release['source_urls'] = [jan['source_url'],feb['source_url']]
    release['method_note'] += ' 一月总体来自一月原表，面积分类随二月公报补发；组合版本按补发日可得，襄樊规范为襄阳。'
    release['version'] = core.digest([release,facts])
    housing.save_release(store,release,facts,raw['id'],run_id=capture.id)

LPR_HISTORY='https://www.chinamoney.com.cn/ags/ms/cm-u-bk-currency/LprHis?lang=CN'
LPR_PAGE='https://www.chinamoney.com.cn/chinese/bklpr/'
SZ_POLICY='https://www.sz.gov.cn/cn/xxgk/zfxxgj/tzgg/content/mpost_12759894.html'
NATIONAL_POLICY='https://www.pbc.gov.cn/goutongjiaoliu/113456/113469/2025092212554346308/index.html'


def lpr_evidence(store, days, cutoff):
    """Confirm only the two published levels against the as-of local official receipt."""
    if not days:
        return {}
    evidence = {}
    with store.connect() as c:
        for doc in housing.documents(store, cutoff.isoformat()):
            day = doc.get("date")
            if (day not in days or doc.get("kind") != "lpr" or doc.get("source_url") != LPR_PAGE
                    or doc.get("data_url") != LPR_HISTORY or doc.get("source_name") != "中国货币网"):
                continue
            row = c.execute("""SELECT r.fetched_at,r.sha256,o.raw_bytes,o.gzip_body
                            FROM raw_responses r JOIN raw_objects o USING(sha256)
                            WHERE r.id=? AND r.source='中国货币网' AND r.url=?""",
                            (doc.get("raw_id"), LPR_HISTORY)).fetchone()
            if not row:
                continue
            try:
                if not (core.dt(row["fetched_at"]) <= core.dt(doc["known_at"]) <= cutoff
                        and core.dt(doc["published_at"]) <= cutoff):
                    continue
                raw = gzip.decompress(row["gzip_body"])
                if len(raw) != row["raw_bytes"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
                    continue
                result = json.loads(raw)
                if str(result["head"]["rep_code"]) != "200":
                    continue
                item, = (r for r in result["records"] if r["showDateCN"] == day)
                levels = tuple(Decimal(str(item[k])) for k in ("1Y", "5Y"))
                if (not all(v.is_finite() and 0 <= v <= 30 for v in levels)
                        or levels != tuple(Decimal(str(doc["rates"][k])) for k in ("1y", "5y"))):
                    continue
            except (OSError, EOFError, zlib.error, ValueError, TypeError, KeyError, InvalidOperation):
                continue
            evidence[day] = levels, dict(source_name="中国货币网", source_url=LPR_PAGE,
                known_at=doc["known_at"], digest=row["sha256"],
                quote=f"{day} · 1 年期 {levels[0]:f}% · 5 年期以上 {levels[1]:f}%")
    return evidence


def collect_documents(store, kinds=None):
    capture=governance.Capture(store);accepted=0;errors=[]
    # Store exact HTML/JSON in raw evidence; the public adapter has no secrets.
    for kind,url in [('lpr',LPR_HISTORY),('sz',SZ_POLICY),('national',NATIONAL_POLICY)]:
        if kinds is not None and kind not in kinds:
            continue
        try:
            raw=sources.request(url,timeout=25);raw_id=capture.raw('中国货币网' if kind=='lpr' else '深圳市政府' if kind=='sz' else '中国人民银行',url,None,raw)
            if kind=='lpr':
                result=json.loads(raw)
                if str(result.get('head',{}).get('rep_code'))!='200' or not result.get('records'):raise ValueError('LPR源未返回可用报价：'+str(result.get('data',{}).get('message','')))
                observed = core.dt(core.now()).astimezone(core.CN)
                today = observed.date().isoformat()
                saved = {d['date']: d for d in housing.documents(store) if d['kind'] == 'lpr'}
                for r in result.get('records',[]):
                    day=r['showDateCN'];core.dt(day+'T23:59:59+08:00')
                    if not '2020-01-01'<=day<=today:continue
                    rates={'1y':float(r['1Y']),'5y':float(r['5Y'])}
                    for v in rates.values():housing.number(v,'LPR',0,30)
                    doc=dict(id='lpr-'+day,kind='lpr',city='全国',title=day+'贷款市场报价利率',date=day,rates=rates,published_at=day+'T23:59:59+08:00',source_url=LPR_PAGE,data_url=url,source_name='中国货币网',verification='直接解析官网历史报价端点；端点来自页面脚本，日期仅精确到日，保守采用当日结束。')
                    # Day-only publications are observable once the official response arrives.
                    # Reuse that bound on repeated checks instead of inventing new revisions.
                    prior = saved.get(day)
                    if prior and prior.get('time_basis') == 'first_observation' and prior['rates'] == rates:
                        for field in ('time_basis', 'published_at', 'verification'):
                            doc[field] = prior[field]
                    elif day == today:
                        doc.update(time_basis='first_observation', published_at=observed.isoformat(),
                                   verification='中国货币网仅标注报价日期。当日已从官网取得报价，以本机首次取得时间作为发布时间上限。')
                    housing.save_document(store,doc,raw_id,run_id=capture.id);accepted+=1
            else:
                soup=BeautifulSoup(raw,'html.parser');text=soup.get_text(' ',strip=True)
                if kind=='sz':
                    title='深圳市住房和建设局关于进一步优化调整本市房地产相关政策的通知'
                    if title not in text or '2026-04-29 18:22' not in text or '2026年4月30日起施行' not in text:raise ValueError('深圳政策原文结构或日期变更，需重新核验')
                    quote=text[text.index('深建字〔2026〕86号'):text.index('相关稿件')]
                    doc=dict(id='sz-2026-86',kind='policy',city='深圳',title=title,published_at='2026-04-29T18:22:00+08:00',effective_at='2026-04-30',summary='优化部分区域住房限购条件，并调整公积金贷款额度及特定家庭上浮比例。',conditions='福田、南山、宝安新安街道；分别涉及符合商品住房购买条件家庭及持有效居住证非户籍家庭。公积金额度另有单独/共同申请、首套、子女和保障房条件，不自动累加。',quote=quote,verification='原文标题、发布日期、文号与生效日已核验；不是个人购房资格认定，公积金不进入本轮商业房贷计算。',source_name='深圳市住房和建设局',source_url=url)
                else:
                    title='中国人民银行有关负责人就完善商业性个人住房贷款利率定价机制有关问题答记者问'
                    if title not in text or '2024-09-29 21:24:42' not in text or '2024年11月1日' not in text:raise ValueError('全国房贷政策正文或日期变更，需重新核验')
                    start=text.index('1.此次公告');end=text.find('打印本页',start);quote=text[start:end if end>start else None]
                    doc=dict(id='pbc-mortgage-2024-11-qa',kind='policy',city='全国',title=title,published_at='2024-09-29T21:24:42+08:00',effective_at='2024-11-01（重定价周期规定）',summary='官方解读2024年第11号公告：借贷双方可协商调整LPR加点，取消房贷重定价周期最短一年的限制。',conditions='浮动利率商业性个人住房贷款；新合同及符合条件的存量贷款分别以政策、承贷银行细则和协商后的合同为准。固定利率不自动套用。',quote=quote,verification='官方政策解读样本，非新发布政策；历史批量调整期限不作为今天的申请窗口，个人适用与后续修订仍需核对。',source_name='中国人民银行',source_url=url)
                housing.save_document(store,doc,raw_id,run_id=capture.id);accepted+=1
        except (ValueError,KeyError,TypeError,sources.SourceError) as exc:
            errors.append({'source':kind,'error':str(exc)});capture.issue('housing_document',kind,'document_rejected',str(exc))
    summary={'documents_accepted':accepted,'errors':errors}
    with store.connect() as c:c.execute('UPDATE ingest_runs SET ended_at=?,status=?,summary=?,heartbeat_at=? WHERE id=?',(core.now(),'partial' if errors else 'complete',json.dumps(summary,ensure_ascii=False),core.now(),capture.id))
    store.put('housing_documents_collection',dict(summary,checked_at=core.now()))
    return summary


def discover_archive(store, progress=print, max_pages=50):
    """NBS's own public site-search API; regular directory ends in 2021.

    Save candidate URLs only. A result is not accepted as a housing fact until
    its original official article passes the full monthly parser.
    """
    capture = governance.Capture(store)
    candidates = store.get('housing_archive_candidates', {})
    manifest = store.get('housing_manifest', {})
    try:
        seen = set()
        # Exact phrases use the same advanced-search syntax as the public UI.
        # One year normally returns twelve releases, avoiding unstable broad ranking.
        for year in range(2011, core.dt(core.now()).year + 1):
            for page in range(1, max_pages + 1):
                query = f'("70个大中城市") AND ("{year}年")'
                raw = sources.request('https://api.so-gov.cn/query/s',
                    dict(siteCode='bm36000002', qt=query, page=page, pageSize=20, adv=1, keyPlace=1),
                    timeout=25, form=True)
                raw_id = capture.raw('国家统计局站内检索', 'https://api.so-gov.cn/query/s', {'year':year,'page':page}, raw)
                result = json.loads(raw)
                if result.get('ok') is not True:
                    raise ValueError('官方检索未返回成功状态')
                docs = result.get('resultDocs', [])
                if not docs: break
                signature = core.digest([d.get('id') for d in docs])
                if signature in seen: raise ValueError('检索重复返回同一页，拒绝假定已遍历')
                seen.add(signature)
                for d in docs:
                    body = d.get('data', {}); title = body.get('titleO', ''); url = body.get('url', '')
                    if url.startswith('http://www.stats.gov.cn/'): url = 'https://' + url[7:]
                    if urlparse(url).hostname != 'www.stats.gov.cn' or '解读' in title: continue
                    match = re.search(r'(20\d{2})年(\d{1,2})月份?70个大中城市.*价格变动情况', title)
                    if match:
                        candidates[url] = dict(title=title, search_raw_id=raw_id)
                        month = f'{int(match[1]):04d}-{int(match[2]):02d}'
                        manifest.setdefault(month, url)
                store.put('housing_manifest', manifest)
                store.put('housing_archive_candidates', candidates)
                progress(f'官方历史检索 {year}年/{page}页，已定位月份 {len(manifest)}')
                capture.heartbeat()
                if page * 20 >= result.get('totalHits', 0): break
                time.sleep(.2)
        summary = dict(pages=len(seen), candidates=len(candidates), located_months=len(manifest))
        with store.connect() as c:
            c.execute('UPDATE ingest_runs SET ended_at=?,status=?,summary=?,heartbeat_at=? WHERE id=?',
                      (core.now(),'complete',json.dumps(summary),core.now(),capture.id))
        return summary
    except Exception as exc:
        capture.fail(type(exc).__name__)
        raise
