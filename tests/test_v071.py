import tempfile
import unittest
from pathlib import Path

from macro import demo, housing_prices
from macro.service import Service


class WorkspaceRevision(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        demo.prepare(root)
        self.service = Service(root)

    def test_delete_requires_explicit_intent_and_preserves_original_report(self):
        old = self.service.store.report()
        p = self.service.store.get('profile')
        removed = p['assets'].pop(0)['id']
        self.assertIn(removed, [a['id'] for a in self.service.save_profile(p)['assets']])
        saved = self.service.save_profile(dict(p,removed_ids=[removed],refresh_report=True))
        self.assertNotIn(removed, [a['id'] for a in saved['assets']])
        self.assertNotIn('removed_ids',saved)
        self.assertEqual(self.service.store.report(old['id']),old)

    def test_timeline_keeps_official_coverage_and_skips_community_for_area(self):
        with self.service.store.connect() as c:
            c.execute("INSERT INTO housing_archive_sets VALUES ('v','date',null,'{}')")
            c.execute("INSERT INTO housing_archive_facts VALUES ('v','2006-01','深圳','second',100.2,102)")
        for area, expected in [('all',True),('le90',False)]:
            data = self.service.housing_overview('深圳','second',area)
            self.assertEqual(bool(data['history'][0].get('community')),expected)
            self.assertEqual(data['coverage']['months'],3)

    def test_price_parser_rejects_wrong_units_and_keeps_series_scoped(self):
        html = """<section id="city-price-detail">深圳新房样本均价单位：元/平方米
        <table><thead><tr><th>月份</th><th>样本均价</th></tr></thead><tbody>
        <tr><td>2026.03</td><td>50,000元/平方米</td></tr>
        <tr><td>2026.04</td><td>49,500元/平方米</td></tr></tbody></table></section>"""
        for bad in ['元/月','元/平方米/月']:
            with self.assertRaises(ValueError):housing_prices.parse_page(html.replace('元/平方米',bad))
        housing_prices.ingest(self.service.store,html)
        self.assertEqual(self.service.housing_overview('深圳','new')['sample_prices'][0]['price'],50000)
        self.assertEqual(self.service.housing_overview('深圳','second')['sample_prices'],[])
        self.assertEqual(self.service.housing_overview('深圳','new','le90')['sample_prices'],[])
