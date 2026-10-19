"""Synthetic isolated fixtures exercise real parsing and financial boundaries."""
import copy
import json
import tempfile
import unittest
from unittest.mock import patch
from macro import core, housing
from macro.service import Service, markdown

URL='https://www.stats.gov.cn/test-housing.html'


def fixture(month='2026-09', january=False, duplicate=True):
    y,m=month.split('-');extra='' if january else '<th>定基</th>' if month<'2024-01' else '<th>1-9月平均</th>'
    def cells(n):return '<td>100.3</td><td>99.0</td>'+('<td>98.0</td>' if extra else '')
    tables=[]
    for k in range(1,5):
        header='<tr><th>城市</th><th>环比</th><th>同比</th>'+extra+'</tr>'
        rows=[]
        if k<=2:
            for a,b in zip(housing.CITIES[:35],housing.CITIES[35:]):rows.append('<tr><td>'+a+'</td>'+cells(1)+'<td>'+b+'</td>'+cells(1)+'</tr>')
        else:
            for c in housing.CITIES:rows.append('<tr><td>'+c+'</td>'+cells(1)*3+'</tr>')
        tables.append(f'<p>表{k}：住宅销售价格指数</p><table>'+header+''.join(rows)+'</table>')
    body=''.join(tables)
    return f'<html><head><title>{y}年{int(m)}月份70个大中城市商品住宅销售价格变动情况</title><meta name="PubDate" content="2026/10/19 09:30"></head><body>'+body+(body if duplicate else '')+'</body></html>'


class HousingTests(unittest.TestCase):
    def setUp(self):
        clock=patch('macro.core.now',return_value='2026-10-19T12:00:00+08:00');clock.start();self.addCleanup(clock.stop)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.service=Service(self.tmp.name);self.store=self.service.store
        self.release,self.facts=housing.parse_release(fixture(),URL)

    def save(self,known='2026-10-19T10:00:00+08:00'):
        housing.save_release(self.store,self.release,self.facts,known_at=known)

    def test_complete_duplicate_and_ytd_column(self):
        self.assertEqual(len(self.facts),560)
        self.assertEqual(self.facts[0]['extra_label'],'1-9月平均')
        self.assertEqual(self.facts[0]['base_year'],2025)
        self.assertAlmostEqual(self.facts[0]['mom']-100,.3)

    def test_january_has_no_third_column(self):
        _,rows=housing.parse_release(fixture('2026-01',True),URL)
        self.assertEqual(len(rows),560);self.assertIsNone(rows[0]['extra'])

    def test_old_visible_date_not_migrated_url(self):
        raw=fixture('2021-10').replace('<meta name="PubDate" content="2026/10/19 09:30">','').replace('<body>','<body><div class="detail-title-des">2021/11/15 09:30</div>')
        r,f=housing.parse_release(raw,URL)
        self.assertEqual(r['published_at'],'2021-11-15T09:30:00+08:00');self.assertEqual(f[0]['base_year'],2020);self.assertEqual(f[0]['extra_label'],'定基')

    def test_incomplete_and_conflicting_duplicates_rejected(self):
        for raw in [fixture().replace('<td>北京</td>','<td>未知</td>'),fixture().replace('<td>100.3</td>','<td>101.3</td>',1),fixture().replace('100.3','NaN')]:
            with self.assertRaises(ValueError):housing.parse_release(raw,URL)

    def test_missing_or_future_date_rejected(self):
        for raw in [fixture().replace('2026/10/19 09:30',''),fixture().replace('2026/10/19 09:30','2099/10/19 09:30')]:
            with self.assertRaises(ValueError):housing.parse_release(raw,URL)

    def test_save_idempotence_and_first_known_preserved(self):
        self.save();self.save('2026-10-19T11:00:00+08:00')
        with self.store.connect() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM housing_facts').fetchone()[0],560)
            self.assertEqual(c.execute('SELECT count(*) FROM housing_releases').fetchone()[0],1)
        self.assertEqual(housing.release_rows(self.store)[0]['known_at'],'2026-10-19T10:00:00+08:00')

    def test_save_incomplete_is_atomic(self):
        with self.assertRaises(ValueError):housing.save_release(self.store,self.release,self.facts[:-1])
        self.assertEqual(housing.release_rows(self.store),[])

    def test_cutoff_has_no_backfilled_future_knowledge(self):
        self.save()
        self.assertEqual(housing.release_rows(self.store,'2026-10-19T09:45:00+08:00'),[])
        self.assertEqual(housing.snapshot(self.store,'2026-10-18T23:59:00+08:00')['facts'],[])
        self.assertEqual(len(housing.release_rows(self.store,'2026-10-19T10:00:00+08:00')),1)

    def test_mortgage_known_formula_and_extremes(self):
        q={'balance':1000000,'months':240,'rate':3.5,'delta_bp':-10}
        r=housing.mortgage(q)
        self.assertEqual(r['current']['first'],5799.6)
        self.assertLess(r['change_first'],0)
        zero=housing.mortgage(dict(q,rate=0,delta_bp=0));self.assertEqual(zero['current']['interest'],0);self.assertEqual(zero['current']['first'],4166.67)
        tiny=housing.mortgage(dict(q,rate=1e-15,delta_bp=0));self.assertAlmostEqual(tiny['current']['first'],4166.67)
        self.assertEqual(housing.mortgage(dict(q,balance=0))['scenario']['first'],0)
        fixed=housing.mortgage(dict(q,kind='fixed'));self.assertEqual(fixed['change_interest'],0)
        ep=housing.mortgage(dict(q,method='principal'));self.assertEqual(ep['current']['first'],7083.33);self.assertGreater(ep['current']['first'],ep['current']['last'])

    def test_mortgage_invalid_boundaries(self):
        q={'balance':1000,'months':12,'rate':3}
        for k,v in [('balance',float('nan')),('months',12.5),('months',0),('months',601),('rate',float('inf')),('kind','mixed'),('method','x'),('delta_bp',-1001),('balance',True),('rate',-1)]:
            with self.assertRaises(ValueError):housing.mortgage(dict(q,**{k:v}))

    def test_profile_validation_and_whitelist(self):
        p={'alias':'我的房产','city':'深圳','market':'second','use':'self','value':100,'value_date':'2026-10-18','value_basis':'本人估算','address':'DO NOT STORE'}
        c=housing.validate_profile({'cities':['深圳'],'properties':[p]})
        self.assertNotIn('address',c['properties'][0])
        for invalid in [{'cities':[{}]}, {'cities':['深圳','深圳']},{'cities':[]},{'cities':['纽约']},{'cities':['深圳'],'properties':[dict(p,value_basis='')]},{'cities':['深圳'],'properties':[dict(p,value_date='2099-01-01')]}]:
            with self.assertRaises(ValueError):housing.validate_profile(invalid)

    def test_assets_exclude_watch_unknown_fx_and_undeclared_debt(self):
        conf={'properties':[{'use':'watch','value':999,'loan':{'balance':888}},{'use':'self','value':100,'loan':{'balance':20}}]}
        result=housing.asset_totals(self.store,conf,{'assets':[{'currency':'USD','holding':1000},{'currency':'CNY','holding':10}]})
        self.assertEqual(result['property_value'],100);self.assertEqual(result['net'],90);self.assertFalse(result['complete'])
        conf['properties'][1]['loan']=None
        self.assertFalse(housing.asset_totals(self.store,conf,{'assets':[]})['complete'])

    def test_saved_snapshot_profile_and_original_preserved(self):
        original=self.store.report();equities=self.store.get('profile')
        self.save();saved=self.service.save_housing({'cities':['深圳','广州'],'properties':[]})
        self.assertEqual(saved['report']['housing']['profile']['cities'],['深圳','广州'])
        self.assertEqual(self.store.report(original['id']),original)
        self.assertEqual(self.store.get('profile'),equities)
        cal=self.service.calendar(saved['report']['id'],'2026-10-01','2026-10-31')
        events=[e for e in cal['events'] if e.get('kind')=='housing'];self.assertEqual(len(events),1);self.assertIn('广州',events[0]['analysis']['summary'])

    def test_llm_and_markdown_private_amounts_excluded(self):
        self.service.save_housing({'cities':['深圳'],'properties':[{'alias':'PRIVATE_ALIAS_TEST','city':'深圳','use':'self','market':'second','value':7654321,'value_date':'2026-10-18','value_basis':'本人'}]})
        self.save()
        event=core.sanitize_event(dict(id='privacy-current',title='本轮利率事件',country='CN',source_url=URL,source_name='合成测试',quote='合成事实，不是市场数据',known_at='2026-10-19T10:00:00+08:00',scheduled_at='2026-10-19T10:00:00+08:00',date='2026-10-19',factors=['中国利率']))
        self.store.upsert_events([event])
        with patch('macro.llm.generate',return_value=({}, {'provider':'synthetic-test'})) as generate:
            r=self.service.build(core.now(),True)
        generate.assert_called_once()
        self.assertEqual(r['housing']['profile']['properties'][0]['value'],7654321)
        payload=json.dumps(generate.call_args.args if generate.called else [],ensure_ascii=False)
        self.assertNotIn('7654321',payload);self.assertNotIn('PRIVATE_ALIAS_TEST',payload)
        exported=markdown(r);self.assertNotIn('7654321',exported);self.assertNotIn('PRIVATE_ALIAS_TEST',exported)
        before=housing.snapshot(self.store,'2026-10-18T11:00:00+08:00');self.assertEqual(before['profile']['properties'],[])

    def test_save_busy_preserves_configuration(self):
        self.service.lock.acquire()
        try:
            with self.assertRaises(ValueError):self.service.save_housing({'cities':['广州']})
        finally:self.service.lock.release()
        self.assertEqual(housing.profile(self.store)['cities'],['深圳'])

    def test_legacy_report_export_not_live_attachment(self):
        r=self.store.report();r.pop('housing',None)
        self.assertIn('该快照尚未包含房产模块',markdown(r))


if __name__=='__main__':unittest.main()

class HousingMissingTests(unittest.TestCase):
    def setUp(self):
        clock=patch('macro.core.now',return_value='2026-10-19T12:00:00+08:00');clock.start();self.addCleanup(clock.stop)

    def test_explicit_missing_and_embedded_title_are_preserved(self):
        raw=fixture(duplicate=False).replace('<td>100.3</td>','<td>--</td>',1)
        # Legacy table titles can be a merged first row.
        raw=raw.replace('<p>表2：住宅销售价格指数</p><table>','<table><tr><td colspan="8">表2：住宅销售价格指数</td></tr>')
        release,rows=housing.parse_release(raw,URL)
        self.assertEqual(len(rows),560)
        self.assertEqual(sum(f['mom'] is None for f in rows),1)
        self.assertEqual(release['missing_values'][0]['source_token'],'--')
        with tempfile.TemporaryDirectory() as root:
            from macro.store import Store
            store=Store(root);housing.save_release(store,release,rows)
            self.assertEqual(len(housing.release_rows(store)),1)

    def test_cumulative_column_does_not_masquerade_as_base(self):
        r,rows=housing.parse_release(fixture('2023-01',duplicate=False).replace('定基','累计'),URL)
        self.assertEqual(rows[0]['extra_label'],'累计')
