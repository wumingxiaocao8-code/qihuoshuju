"""不连接行情、不读账号；所有输入均为合成数据，输出只写测试目录。"""
import csv
from datetime import datetime
import importlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '开盘tick'))
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
OUT = ROOT / '测试/2026-11-17_审查修复/回归输出'
OUT.mkdir(parents=True, exist_ok=True)

import 成交复盘 as cf
import 主力表 as main
import 自检 as check
from 色块规则 import Facts, AUTHOR, COLLEAGUE, decide, from_tags


class PairingTests(unittest.TestCase):
    def pair(self, rows, leg2=None):
        p = OUT / (self._testMethodName + '_测试.csv')
        with p.open('w', newline='', encoding='utf-8-sig') as f:
            w = csv.writer(f)
            w.writerow(['成交编号','成交时间','合约','买卖','开平','成交手数','成交价格','手续费'])
            w.writerows(rows)
        return cf.pair_norm(p, cf.load_skill(), leg2 or {'ss':'ss2612'})

    def switched(self, qty=1, close_qty=1):
        return [
            [1,'2026-11-13 21:00:00','ss2612','买','开仓',qty,13000,qty],
            [2,'2026-11-13 21:00:01','ss2701','卖','开仓',qty,13100,qty],
            [3,'2026-11-16 09:00:00','ss2701','买','平仓',close_qty,13080,close_qty],
            [4,'2026-11-16 09:00:01','ss2612','卖','平仓',close_qty,13000,close_qty]]

    def test_reverse_open_normal_close(self):
        r = self.pair(self.switched())
        self.assertEqual(r['异常'], [])
        self.assertEqual(r['未平仓组合'], [])
        self.assertEqual(r['期初仓位平仓'], [])
        self.assertEqual(len(r['交易明细']), 1)
        t = r['交易明细'][0]
        self.assertEqual((t['组合'],t['开仓方向'],t['开仓点位'],t['平仓点位'],t['手续费']),('ss2701-ss2612','空开',100,80,4))
        self.assertEqual((t['开仓成交编号'],t['平仓成交编号']),([1,2],[3,4]))
        self.assertEqual(t['开仓时间'], '21:00:00')
        self.assertEqual(cf.roll([],r,'2026-11-16'),([],[]))

    def test_partial_close_keeps_real_remaining(self):
        r = self.pair(self.switched(3,2))
        self.assertEqual(r['交易明细'][0]['手数'],2)
        self.assertEqual(r['交易明细'][0]['手续费'],8)
        self.assertEqual(r['未平仓组合'][0]['未平手数'],1)
        self.assertEqual(r['期初仓位平仓'],[])

    def test_normal_open_reverse_close(self):
        rows=self.switched()
        rows[0][2:5]=['ss2701','卖','开仓'];rows[0][6]=13100
        rows[1][2:5]=['ss2612','买','开仓'];rows[1][6]=13000
        rows[2][2:5]=['ss2612','卖','平仓'];rows[2][6]=13000
        rows[3][2:5]=['ss2701','买','平仓'];rows[3][6]=13080
        r=self.pair(rows)
        self.assertEqual(r['未平仓组合'],[])
        self.assertEqual(r['期初仓位平仓'],[])
        self.assertEqual(r['交易明细'][0]['今日开平点数'],20)

    def test_long_reverse_switch(self):
        rows=self.switched()
        for r in rows:r[3]='卖' if r[3]=='买' else '买'
        r=self.pair(rows)
        self.assertEqual(r['交易明细'][0]['开仓方向'],'多开')
        self.assertEqual(r['交易明细'][0]['今日开平点数'],-20)

    def test_prior_close_does_not_consume_future_open(self):
        rows=self.switched()
        for r in rows:r[4]='平昨' if r[4]=='开仓' else '开仓'
        r=self.pair(rows)
        self.assertEqual(r['交易明细'],[])
        self.assertEqual(r['期初仓位平仓'][0]['手数'],1)
        self.assertEqual(r['未平仓组合'][0]['未平手数'],1)

    def test_duplicates_not_removed(self):
        rows=self.switched();rows=[r for r in rows for _ in range(2)]
        r=self.pair(rows)
        self.assertEqual(sum(x['手数'] for x in r['交易明细']),2)
        self.assertEqual(sum(x['手续费'] for x in r['交易明细']),8)

    def test_explicit_cross_product(self):
        rows=self.switched()
        for r in rows:r[2]={'ss2612':'nr2612','ss2701':'ru2701'}[r[2]]
        # 固定正常先 nr 后 ru，两次开平的执行顺序一致。
        rows[2],rows[3]=rows[3],rows[2]
        rows[2][0],rows[3][0]=3,4
        r=self.pair(rows,{'nr':'ru2701'})
        self.assertEqual(r['异常'],[])
        self.assertEqual(r['未平仓组合'],[])
        self.assertEqual(r['交易明细'][0]['组合'],'nr2612-ru2701')


class BoundaryTests(unittest.TestCase):
    def test_environment_cannot_change_production_main(self):
        with patch.object(main,'OLD_OI',True),patch.object(main,'main_month',return_value='2612'):
            self.assertEqual(main.pick('cu',datetime(2026,11,17),['cu2612','cu2701'],lambda x:x),'cu2612')
            self.assertEqual(main.pick_legacy('cu',datetime(2026,11,17),['cu2612','cu2701'],lambda x:x),'cu2701')

    def test_manual_tool_import_does_not_read_data(self):
        sys.modules.pop('看板历史同位',None)
        with patch('gzip.open',side_effect=AssertionError('import 不得读数据')),patch.object(Path,'write_text',side_effect=AssertionError('import 不得写文件')):
            mod=importlib.import_module('看板历史同位')
        with self.assertRaisesRegex(ValueError,'没有历史行情'):
            mod.calculate(OUT/'不存在的行情',OUT/'看板测试.txt')

    def test_missing_module_fails(self):
        result=check.check(OUT,['不存在的测试入口'],[])
        self.assertFalse(result[0][1])
        self.assertEqual(check.run_check(OUT,['不存在的测试入口'],[],OUT/'缺入口测试日志.txt',False,'回归'),1)

    def test_empty_check_fails(self):
        self.assertFalse(check.check(OUT,[],[])[0][1])

    def test_month_boundary_uses_opening_month(self):
        with patch.object(main,'prev_day',return_value='20261030'),patch.object(main,'_raw',return_value={'cu':{'2611':(200,100),'2612':(100,50)}}),patch.object(main,'_holidays',return_value=frozenset()):
            for o in [datetime(2026,11,2,9),datetime(2026,10,30,21)]:
                self.assertEqual(main.ranked('cu',o)[0][0],'2612')
            self.assertEqual(main.ranked('cu',datetime(2026,10,30,9))[0][0],'2611')

    def test_year_boundary(self):
        with patch.object(main,'prev_day',return_value='20261231'),patch.object(main,'_raw',return_value={'cu':{'2701':(200,100),'2702':(100,50)}}),patch.object(main,'_holidays',return_value=frozenset({'20270101'})):
            self.assertEqual(main.ranked('cu',datetime(2026,12,31,21))[0][0],'2702')


class SizingTests(unittest.TestCase):
    def test_exact_thresholds(self):
        self.assertEqual(decide(Facts('fu','真',2.9))[0],'打')
        self.assertEqual(decide(Facts('fu','真',3))[0],'重')
        self.assertEqual(decide(Facts('fu','真',5,True,1.9))[0],'重')
        self.assertEqual(decide(Facts('fu','真',5,True,2))[0],'小')

    def test_rule_precedence_and_profiles(self):
        self.assertEqual(decide(Facts('sc','假',thin=True)),('小','判❌·sc小'))
        self.assertEqual(decide(Facts('fu','真',5,True,1.9,inside=True))[0],'打')
        self.assertEqual(decide(Facts('fu','真',2.9,roll='换月',inside=True))[0],'关')
        f=Facts('cu','真',5,True,1)
        self.assertEqual(decide(f,AUTHOR)[0],'关')
        self.assertEqual(decide(f,COLLEAGUE)[0],'重')
        self.assertEqual(decide(Facts('br','真',5,roll='换月'))[0],'关')

    def test_old_tag_protocol(self):
        f=from_tags('fu2702-fu2701','真',[('重5.0','重'),('腿2秒进！','快'),('界内','灰')],1.2)
        self.assertEqual(decide(f),('打','重5·腿2 1.2倍不降·界内'))


class ModelTests(unittest.TestCase):
    def test_posted_target_and_explicit_legacy(self):
        import pandas as pd
        import 开盘复盘 as rv
        import 成交模型 as qm
        o=pd.Timestamp('2026-11-16 09:00:00')
        ix=pd.DatetimeIndex([o-pd.Timedelta(minutes=1),o+pd.Timedelta(seconds=.5),o+pd.Timedelta(seconds=1)])
        leg=pd.DataFrame({'买一价':[100]*3,'卖一价':[101]*3,'均价':[100]*3},index=ix)
        tp=rv.SIM_TPSL['fu'][0];L,F=100,120
        spread=pd.DataFrame({'买价差':[F-tp,L-tp],'卖价差':[F-tp,L-tp]},index=[o+pd.Timedelta(seconds=1.5),o+pd.Timedelta(seconds=2)])
        fill={'腿1价':220,'腿1秒':.5,'腿2价':100,'成交秒':1,'成交价差':F}
        with patch.object(rv,'read_ticks',return_value=leg),patch.object(qm,'queue_fill',return_value=fill):
            new=rv.simulate_queue(OUT,spread,o,'fu2702','fu2701',L,1,1,'fu')
            old=rv.simulate_queue(OUT,spread,o,'fu2702','fu2701',L,1,1,'fu',model='legacy-fill-v1')
        self.assertEqual(new['程序半出场价差'],L-tp)
        self.assertEqual(old['程序半出场价差'],F-tp)
        self.assertEqual(new['程序半档数'],20+tp)
        self.assertEqual(new['排队模型版本'],'posted-v2')
        self.assertEqual(old['排队模型版本'],'legacy-fill-v1')

    def test_different_models_are_not_mixed(self):
        import pandas as pd
        import 开盘复盘 as rv
        rows=[{'开盘':'2026-11-16 09:00','腿1':'fu2702','腿2':'fu2701','品种':'fu','59分判断':'真','程序半成交':'是','程序半档数':n,'浮层标记':'重3.0','排队模型版本':v}
              for n,v in [(2,'posted-v2'),(100,'legacy-fill-v1'),(200,'')]]
        got,lost=rv.signal_frame(pd.DataFrame(rows))
        self.assertEqual(len(got),1)
        self.assertEqual(lost,2)
        self.assertEqual(got['程序半档数'].iloc[0],2)

    def test_research_snapshot_conversion(self):
        import numpy as np
        import 历史程序回放 as run
        import 回放数据 as data
        a=np.zeros((121,22));b=np.zeros((121,22))
        a[1,data.VOL]=2;a[1,data.AMT]=220
        b[1,data.VOL]=2;b[1,data.AMT]=200
        self.assertEqual(data.first_trade(a,b),10)
        row={'腿1竞价':110,'腿2竞价':100,'腿1竞价手数':2,'腿2竞价手数':2}
        snaps=run.S_of(row,a,b)
        self.assertEqual(len(snaps),121)
        self.assertEqual(snaps[1][1]['均价'],110)
        self.assertEqual(snaps[1][2]['均价'],100)

    def test_depth_model_runs_without_experiment_imports(self):
        import 程序回放 as model
        def book(mid):
            r={'最新价':mid,'均价':mid,'成交手数':100}
            for i,c in enumerate(model.CN):
                r.update({f'买{c}价':mid-i-1,f'卖{c}价':mid+i+1,f'买{c}量':100,f'卖{c}量':100})
            return r
        snaps=[(i*.5,book(210-i*2),book(100),True,True) for i in range(10)]
        trades,opened=model.run2(snaps,1,100,6,1,1,1,a=.7,T=3,open_secs=2,mode='flow')
        self.assertGreater(opened,0)
        self.assertTrue(trades)
        self.assertLessEqual(sum(t['手数'] for t in trades),opened)


class DeploymentAndParsingTests(unittest.TestCase):
    def test_colleague_profile_and_idempotent_note(self):
        import json
        from 维护.同事版配置 import prepare
        inputs = {name: (ROOT/'开盘tick'/name).read_text(encoding='utf-8')
                  for name in ('运行配置.py','色块规则.py','竞价判断.py','说明.md')}
        out = prepare(inputs)
        self.assertEqual(json.loads(out['运行配置.json']), {'版本':'同事'})
        self.assertEqual(set(out), {'运行配置.json','说明.md'})
        self.assertEqual(prepare(inputs | {'说明.md':out['说明.md']}), out)
        with self.assertRaises(ValueError):
            prepare(inputs | {'竞价判断.py': 'SMALL = {"fu": 3}'})

    def test_warehouse_spans_and_total_check(self):
        import 仓储解析 as p
        import futures_brief as entry
        html = '''<table><tr><td>合成日报</td></tr></table>
        <table><thead><tr><th rowspan="2">地区</th><th rowspan="2">仓库</th><th colspan="2">本周库存</th></tr>
        <tr><th>小计</th><th>期货</th></tr></thead><tbody>
        <tr class="special_row_type"><td>铜</td><td>单位：吨</td></tr>
        <tr><td rowspan="2">甲地</td><td>甲库</td><td>10</td><td>5</td></tr>
        <tr><td>乙库</td><td>20</td><td>6</td></tr>
        <tr class="isTotal"><td colspan="2">总计</td><td>30</td><td>11</td></tr>
        </tbody></table>'''
        self.assertIs(entry.parse_stock_html, p.parse_stock_html)
        table = p.parse_stock_html(html)['tables'][0]
        self.assertEqual(table['rows'][1]['地区'], '甲地')
        self.assertEqual(table['columns'][-2:], ['本周库存·小计', '本周库存·期货'])
        self.assertEqual(p.check_totals(table), [])
        table['rows'][-1]['本周库存·小计'] = '31'
        self.assertEqual(p.check_totals(table), ['铜「本周库存·小计」：明细相加 30 ≠ 总计 31'])


if __name__=='__main__':
    unittest.main(verbosity=2)
