import copy
import csv
import io
import re
import tempfile
import unittest
from macro import housing, housing_archive
from macro.store import Store
from tests.test_housing import fixture, URL


class HistoricalHousingTests(unittest.TestCase):
    def test_semantic_roles_ignore_table_numbers_and_hotspot_subset(self):
        raw=fixture('2016-10',duplicate=False)
        labels=['新建商品住宅价格指数','二手住宅价格指数','新建商品住宅分类价格指数','二手住宅分类价格指数']
        for i,label in enumerate(labels,1):
            raw=raw.replace(f'表{i}：住宅销售价格指数',f'表{i+3}：2016年10月70个大中城市'+label)
        raw=raw.replace('</body>','<p>表1:15个热点城市新建商品住宅价格变动对比表</p><table><tr><td>北京</td><td>199.9</td></tr></table></body>')
        raw=raw.replace('襄阳','襄樊')
        release,facts=housing.parse_release(raw,URL)
        self.assertEqual(len(facts),560)
        self.assertEqual(release['base_year'],2015)
        self.assertTrue(all(r['mom']==100.3 for r in facts))

    def test_january_area_supplement_uses_its_later_publication(self):
        raw=fixture('2011-01',duplicate=False)
        tables=re.findall(r'<p>.*?</table>',raw)
        jan=raw.replace(''.join(tables),''.join(tables[:2])).replace('2026/10/19 09:30','2011/02/18 09:30')
        release,inherited=housing.parse_release(jan,URL)
        self.assertEqual(len(inherited),140)
        feb=fixture('2011-02',duplicate=False).replace('2026/10/19 09:30','2011/03/18 09:30')
        supplements=''.join(tables[2:])
        for i,label in [(3,'新建商品住宅'),(4,'二手住宅')]:
            supplements=supplements.replace(f'<p>表{i}：住宅销售价格指数</p><table>',f'<table><tr><th colspan="10">七十个大中城市{label}分类价格指数(2011年1月)</th></tr>')
        feb=feb.replace('</body>',supplements+'</body>')
        current,rows=housing.parse_release(feb,URL)
        self.assertEqual(current['month'],'2011-02');self.assertEqual(len(rows),560)
        revised,rows=housing.parse_release(feb,URL,reference_month='2011-01',inherited_facts=inherited)
        self.assertEqual(revised['published_at'],'2011-03-18T09:30:00+08:00')
        self.assertEqual(len(rows),560)

    def test_community_archive_requires_complete_keys_and_never_writes_official_tables(self):
        stream=io.StringIO();cols=['DATE','CITY','FixedBase',*housing_archive.COLUMNS.values()]
        writer=csv.DictWriter(stream,fieldnames=cols);writer.writeheader()
        for year in range(2006,2011):
            for month in range(1,13):
                for city in housing.CITIES:
                    for base in ['同比','环比']:
                        writer.writerow(dict(DATE=f'{year}/{month}/1',CITY=city,FixedBase=base,CommodityHouseIDX='101.2',SecondHandIDX='99.3'))
        raw=stream.getvalue().encode();report,rows=housing_archive.inspect(raw)
        self.assertEqual(len(rows),8400)
        with tempfile.TemporaryDirectory() as root:
            store=Store(root)
            with self.assertRaisesRegex(ValueError,'Blob'):
                housing_archive.import_archive(store,raw,'wrong-sha')
            housing_archive.import_archive(store,raw,report['git_blob_sha'])
            housing_archive.import_archive(store,raw,report['git_blob_sha'])
            self.assertEqual(len(housing.release_rows(store)),0)
            self.assertEqual(len(housing_archive.overview(store)['history']),60)
            with store.connect() as c:self.assertEqual(c.execute('SELECT count(*) FROM housing_archive_facts').fetchone()[0],8400)
        with self.assertRaisesRegex(ValueError,'主键重复'):
            housing_archive.inspect(raw+stream.getvalue().splitlines()[1].encode()+b'\n')
