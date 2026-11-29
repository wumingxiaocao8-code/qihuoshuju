"""程序回放的数据适配；路径显式配置，无日期实验代码依赖。"""
import json
import pickle
from pathlib import Path
import 开盘基础 as rv  # 配置当前运行环境，提供门槛、止盈止损与针真假基础函数
import numpy as np
import pandas as pd
import 竞价规则 as jd
import 看板配置 as fl
import 回放口径 as hb
from 色块规则 import decide
from 运行配置 import POLICY

ROOT = Path(__file__).resolve().parent.parent
CONFIG = Path(__file__).with_name('回放路径.json')
BID, ASK, BQ, AQ, VOL, AMT = 0, 5, 10, 15, 20, 21


def data_paths():
    if not CONFIG.is_file():
        raise FileNotFoundError('缺少回放路径.json；按 回放路径.示例.json 配置私有数据目录')
    raw=json.loads(CONFIG.read_text(encoding='utf-8-sig'))
    return {k: ROOT/Path(raw[k]) for k in ('开盘表','盘口','昨收','输出')}

SRC = {**{p: "ine_" + p for p in ("sc", "nr")}, "fu": "fubu", "bu": "fubu",
       **{p: "有色" for p in ("ag", "cu", "al", "zn", "pb", "sn", "ni")},
       **{p: "其余" for p in ("ao", "br", "sp", "rb", "hc", "ru", "ss")}}

PRODS = ["sc", "nr", "fu", "bu", "ag", "cu", "al", "zn", "pb", "sn", "ni", "ao", "br", "sp", "rb", "hc", "ru", "ss"]

def _close_tab(prod, closes):
    c = pd.read_pickle(closes / f"{prod}.pkl")
    for k in ("B5", "B10", "B30", "B60"):
        c[k] = c[k].fillna(c["A"])
    return {s: g.sort_values("收盘").reset_index(drop=True) for s, g in c.groupby("合约")}

def _close_of(tab, s, o):
    g = tab.get(s)
    if g is None:
        return None
    i = g["收盘"].searchsorted(o - pd.Timedelta(minutes=1)) - 1
    if i < 0 or (o - g["收盘"].iloc[i]) > pd.Timedelta(days=4):
        return None
    return g.iloc[i]

def load(prod, *, keep_expiry=False):
    """开盘表（每次开盘 × 组合一行）+ 盘口 {(开盘, 合约): 数组}。样本筛法照 挂价回测.load：去掉腿1 已进交割月的；ao br sp rb hc ru ss 只看看板组合。"""
    paths = data_paths()
    d = pd.read_csv(paths["开盘表"] / SRC[prod] / f"开盘_{prod}.csv", encoding="utf-8-sig", low_memory=False)
    if prod in ("sc", "nr"):
        d["一档"] = 0.1 if prod == "sc" else 5.0
        d["配对"] = "后月"
        d["组合"] = d["腿1"] + "-" + d["腿2"]
        d["乘数"] = 1000 if prod == "sc" else 10
        d["腿1乘数"] = d["乘数"]
        if "涨跌停" not in d:
            d["涨跌停"] = 0
    if prod in hb.BOARD:
        d = d[d["配对"].isin(hb.BOARD[prod])]
    o = pd.to_datetime(d["开盘"])
    td = o + pd.to_timedelta(np.where(o.dt.hour == 21, 1, 0), unit="D")
    ym1 = d["腿1"].str.extract(r"(\d{4})")[0].astype(int)
    d = d[~(ym1 <= (td.dt.year % 100 * 100 + td.dt.month))].copy()
    # 11-15 补：按 11-06 他定的到期规则再排一遍（sc 最后交易日前 8 个、fu 前 5 个交易日起不算；其余交割月整月不算）。
    # 旧结果需另行核对到期口径；新接口显式传 keep_expiry=True 才保留临近到期样本作对照。
    if not keep_expiry:
        import 回放到期 as 到期
        d = d[~到期.mark(d.assign(组合=d["腿1"] + "-" + d["腿2"])).values].copy()
    d["涨跌停"] = d["涨跌停"].fillna(0)
    books = pickle.load(open(paths["盘口"] / f"{prod}.pkl", "rb"))
    tab = _close_tab(prod, paths["昨收"])
    for n in ("腿1", "腿2"):
        b30, a = [], []
        for leg, oo in zip(d[n], pd.to_datetime(d["开盘"])):
            c = _close_of(tab, leg, oo)
            b30.append(np.nan if c is None else float(c["B30"]))
            a.append(np.nan if c is None else float(c["A"]))
        d[f"{n}_B30"], d[f"{n}_A收盘表"] = b30, a
    return d.reset_index(drop=True), books

def label(r, prod, close="A", gate=None, relax=None):
    """线上那一套：judge → 不重（cu）→ 换月 → 薄大（sc）→ 浮层标签 → 色块。返回 dict。"""
    T = float(r["一档"])
    x1, x2 = float(r["腿1昨收"]), float(r["腿2昨收"])
    if close == "B30" and pd.notna(r.get("腿1_B30")) and pd.notna(r.get("腿2_B30")):
        x1, x2 = float(r["腿1_B30"]), float(r["腿2_B30"])
    g = gate if gate is not None else rv.NEEDLE_GATE[prod]
    a, b = hb.snap(r, "腿1"), hb.snap(r, "腿2")
    c1, c2 = r["腿1"], r["腿2"]
    rl = (prod in jd.RELAX) if relax is None else relax
    j = jd.judge(a, b, x1, x2, T, g, (c1, c2), jd.MIX_RATIO, round(g / 3), rl, jd.SMALL.get(prod))
    j["腿1昨收用"], j["腿2昨收用"] = x1, x2
    if prod in jd.FEE_SKIP and j.get("档") in ("真", "半真") and not j.get("重仓标记"):
        j["不重"] = "不重"
    o = pd.Timestamp(r["开盘"]).to_pydatetime()
    try:
        rc = jd.roll_conds(prod, c1, c2, o, a, b)
    except Exception:  # noqa: BLE001
        rc = {"条件": [], "缺数": "出错"}
    j["换月条件"] = "+".join(rc["条件"])
    lab = jd.roll_label(rc["条件"])
    if lab and j.get("档") in ("真", "半真"):
        j["换月"] = lab
    if prod in jd.BOOK_SHOW:
        snap2 = {f"{w}{k}{q}": (hb.f(r.get(f"腿2{w}{k}{q}"))) for w in ("买", "卖") for k in range(1, 6) for q in ("价", "量")}
        snap2 = {k: (None if pd.isna(v) else v) for k, v in snap2.items()}
        j |= jd.leg2_book(j, snap2, T, o, prod)
    rr = {"组合": f"{c1}-{c2}", "品种": prod, "门槛": g, **j}
    tags = jd.tags_of(rr)
    # 11-15 补传腿2 倍数：线上 开盘复盘 / 竞价判断 都传，原来这里漏了，11-14 「重≥5 且腿2<2 倍不降」在回放里没生效
    v = decide(jd.sizing_facts(rr), POLICY) if j.get("档") in ("真", "半真", "假") else None
    j["标签"] = " ".join(t for t, _ in tags)
    j["色块"] = v[0] if v else ""
    return j

def lots_of(prod, block, mode):
    if mode == "1":
        return 1
    n, big, _ = fl.LOTS.get(prod, fl.LOTS_DEFAULT)
    if mode == "normal":  # 每根针（含 ❌、关）都按正常手数做：比信号好坏用
        return n
    return {"重": big, "打": n, "小": max(1, n // 2), "关": 0}.get(block, 0)

def first_trade(b1, b2):
    """首笔价差：开盘后第一个两腿都有成交的半秒，两腿成交均价差（同 整理.py 的首笔价差）。"""
    ok = np.where((b1[1:, VOL] > 0) & (b2[1:, VOL] > 0))[0]
    if not len(ok):
        return np.nan
    i = ok[0] + 1
    return b1[i, AMT] / b1[i, VOL] - b2[i, AMT] / b2[i, VOL]
