"""Unit tests for data extraction, plus local-index integration checks."""
import unittest

from engine import Engine, numbers, identify
from build_index import INDEX


def cell(text):
    return {'type':'table','text':text,'code':'sample','page':12}


class RowTests(unittest.TestCase):
    def test_quarter_title(self):
        chunk=cell('报告期内分季度主要会计数据\n营业收入 | 63,414 | 68,243')
        self.assertIn(('营业收入','sample'),numbers([chunk],initial=True))
        self.assertNotIn(('营业收入','sample'),numbers([chunk]))

    def test_quarter_ranges(self):
        chunk=cell('1-3月 | 4-6月 | 7-9月 | 10-12月\n营业收入 | 63,414 | 68,243')
        self.assertFalse(numbers([chunk]))

    def test_note_column(self):
        chunk=cell('不良贷款率（%） | 16 | 1.23 | 1.25')
        self.assertEqual(numbers([chunk])['不良贷款率','sample'][0][1],1.23)

    def test_joined_amounts(self):
        chunk=cell('资产总额 |  | 15,548,388 14,900,717 | 4.35 | 14,060,472')
        self.assertEqual(numbers([chunk])['总资产','sample'][0][1],15548388)

    def test_aliases(self):
        self.assertEqual(identify('核心一级资本充足率'),'核心一级资本充足率')
        self.assertEqual(identify('净利息收益率'),'净息差')
        self.assertEqual(identify('净利差'),'净利差')


@unittest.skipUnless((INDEX/'meta.json').exists(),'需要先建索引')
class Queries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=Engine()

    def test_compare(self):
        r=self.engine.ask('工行和建行的归母净利润谁高？')
        self.assertEqual([x['code'] for x in r['items']],['601398','601939'])
        self.assertGreater(r['items'][0]['value'],r['items'][1]['value'])
        self.assertEqual([x['id'] for x in r['items']],[h['id'] for h in r['hits'][:2]])

    def test_scope(self):
        for q in ['招商银行2024年的净息差是多少？','平安银行的净息差是多少？']:
            self.assertEqual(self.engine.ask(q)['kind'],'notice')

    def test_trace(self):
        a=self.engine.ask('交行全年归母净利润是多少？')
        self.assertEqual(a['items'][0]['page'],11)
        self.assertIn('95,622',a['hits'][0]['text'])

    def test_open(self):
        a=self.engine.ask('招商银行2025年净息差为什么下降？')
        self.assertEqual(a['kind'],'extract')
        self.assertIn(a['answer'],a['hits'][0]['text'])


if __name__=='__main__':
    unittest.main()
