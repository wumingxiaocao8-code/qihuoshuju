"""两年 L2 × 程序规则 + 到达点 + 手数和盘口深度（程序版.run2）（2026-11-08）。
每次开盘 × 组合：引擎.label 判 ✅▲❌ 和色块（线上那套），按色块定手数（重 = 他的「波动大」手数、打 = 正常、小 = 正常一半、关 / ❌ 不做），
每 = 限 = 手数，开盘后 60 秒（和实盘 tick 一样长），T 秒手动止损，开盘后 2 秒内平完可再开。
止盈档数：11-05 委托单反推的（fu 8、bu 10、hc 4、br 9、sc 6），其余照 开盘复盘.SIM_TPSL 的止盈。
配置见 GROUPS；路径见回放路径.json。跑法：python 历史程序回放.py 配置组 [品种,…]
"""
import sys
from multiprocessing import Pool
from pathlib import Path

import 回放数据 as E  # noqa: E402  先导入：它把 vault 的包加进路径
import numpy as np
import pandas as pd

import 程序回放 as pg

rv, jd, hb = E.rv, E.jd, E.hb
TP_PROG = {"fu": 8, "bu": 10, "hc": 4, "br": 9, "sc": 6}
UNTIL = 120  # 60 秒 = 120 格


def tp_of(prod):
    return TP_PROG.get(prod, rv.SIM_TPSL.get(prod, (rv.SIM_TP, rv.SIM_SL))[0])


def leg_rows(r, n, b):
    """一条腿的 S 行：第 0 张 = 竞价后（开盘表里的竞价价、竞价手数、五档），之后每 0.5 秒一格。"""
    auc = {"最新价": hb.f(r.get(f"{n}竞价")), "成交手数": hb.f(r.get(f"{n}竞价手数"))}
    for k in range(1, 6):
        for w, c in (("买", "买"), ("卖", "卖")):
            auc[f"{w}{pg.CN[k - 1]}价"] = hb.f(r.get(f"{n}{c}{k}价"))
            auc[f"{w}{pg.CN[k - 1]}量"] = hb.f(r.get(f"{n}{c}{k}量"))
    out = [auc]
    last = auc["最新价"]
    for i in range(1, UNTIL + 1):
        x = b[i]
        v = float(x[E.VOL])
        avg = float(x[E.AMT]) / v if v > 0 else np.nan
        if v > 0:
            last = avg
        row = {"成交手数": v, "均价": avg, "最新价": last}
        for k in range(5):
            row[f"买{pg.CN[k]}价"], row[f"卖{pg.CN[k]}价"] = float(x[E.BID + k]), float(x[E.ASK + k])
            row[f"买{pg.CN[k]}量"], row[f"卖{pg.CN[k]}量"] = float(x[E.BQ + k]), float(x[E.AQ + k])
        out.append(row)
    return out


def S_of(r, b1, b2):
    a, c = leg_rows(r, "腿1", b1), leg_rows(r, "腿2", b2)
    return [(0.0, a[0], c[0], False, False)] + [(i * 0.5, a[i], c[i], a[i]["成交手数"] > 0, c[i]["成交手数"] > 0) for i in range(1, UNTIL + 1)]


PROG = dict(close="B30", ratio=None, a=0.7, T=30.0, lots="plan", mode="flow", open_secs=2.0, gate=None, tp=None, gate_mult=None, relax=None)
RATIOS = {"0.1": 0.1, "0.2": 0.2, "0.3": 0.3, "0.33": 1 / 3, "0.5": 0.5, "0.65": 0.65}
TPS = (3, 4, 5, 6, 8, 10, 12, 15)
GROUPS = {
    "主": {"a0.7": {}, "a0.55": {"a": 0.55}, "a0.85": {"a": 0.85}, "15秒": {"T": 15.0},
           "不限量": {"mode": "none"}, "每针1手": {"lots": "1", "mode": "none"}, "最后一笔昨收": {"close": "A"}},
    "挂几成": {f"挂{k}": {"ratio": v} for k, v in RATIOS.items()},
    "止盈": {f"止盈{t}": {"tp": t} for t in TPS},
    "信号": {"全做正常手": {"lots": "normal"}},
    "信号a": {"正常手a0.55": {"lots": "normal", "a": 0.55}, "正常手a0.85": {"lots": "normal", "a": 0.85}},
    "门槛": {"门槛×0.7": {"gate_mult": 0.7}, "门槛×1.3": {"gate_mult": 1.3}, "门槛×1.6": {"gate_mult": 1.6}, "放宽反过来": {"relax": "flip"}},
    "手动止损": {"止损10秒": {"T": 10.0}, "止损20秒": {"T": 20.0}, "止损45秒": {"T": 45.0}, "止损60秒": {"T": 59.0}},
}


def run(prod, cfgs):
    data = E.load(prod)
    d, books = data
    cache = {}
    rows = []
    for _, r in d.iterrows():
        b1, b2 = books.get((r["开盘"], r["腿1"])), books.get((r["开盘"], r["腿2"]))
        if b1 is None or b2 is None:
            continue
        T = float(r["一档"])
        yuan = T * float(r.get("腿1乘数", np.nan))
        fee = hb.FEE_KIND.get((prod, r.get("配对")), hb.FEES[prod])
        fst = E.first_trade(b1, b2)
        S = None
        for name, c in cfgs.items():
            cfg = PROG | c
            g = cfg["gate"] if cfg["gate"] is not None else rv.NEEDLE_GATE[prod]
            if cfg["gate_mult"]:
                g = max(1, round(rv.NEEDLE_GATE[prod] * cfg["gate_mult"]))
            relax = None if cfg["relax"] is None else (prod not in jd.RELAX)
            key = (r["开盘"], r["组合"], cfg["close"], g, relax)
            if key not in cache:
                cache[key] = E.label(r, prod, cfg["close"], g, relax)
            j = cache[key]
            base = j["腿1昨收用"] - j["腿2昨收用"]
            row = {"品种": prod, "开盘": r["开盘"], "组合": r["组合"], "配对": r.get("配对"), "配置": name, "一档": T, "一档元": yuan,
                   "费": fee, "门槛": g, "档": j.get("档"), "针偏": j.get("针偏几档"), "几倍": j.get("立刻能成交几倍门槛"),
                   "腿2秒进": bool(j.get("主力动得少")), "标签": j.get("标签"), "色块": j.get("色块"), "换月条件": j.get("换月条件"),
                   "涨跌停": int(r["涨跌停"]), "昨收价差": base}
            if pd.notna(fst) and j.get("针偏几档") is not None:
                row["首笔偏"] = (fst - base) / T
                row["真假"] = rv.needle_truth(j["针偏几档"], row["首笔偏"], g)
            if j.get("档") in ("真", "半真", "假"):
                s = 1 if j["针偏几档"] > 0 else -1
                E_ = j.get("立刻能卖") if s > 0 else j.get("立刻能买")
                want = E.lots_of(prod, j.get("色块"), cfg["lots"])
                row["要手数"] = want
                if E_ is not None and pd.notna(E_) and want > 0:
                    ratio = cfg["ratio"] if cfg["ratio"] is not None else jd.HALF_BY.get(prod, jd.HALF)
                    L = round(round((base + ratio * 0.9 * (E_ - base)) / T) * T, 6)
                    row["挂价"] = L
                    if S is None:
                        S = S_of(r, b1, b2)
                    tp = (cfg["tp"] or {}).get(prod, tp_of(prod)) if isinstance(cfg["tp"], dict) or cfg["tp"] is None else cfg["tp"]
                    rd, opened = pg.run2(S, s, L, tp, want, want, T, cfg["a"], cfg["T"], cfg["open_secs"], cfg["mode"])
                    q = sum(x["手数"] for x in rd)
                    row["成交手数"] = q
                    row["开仓手数"] = opened
                    if q:
                        pts = sum(x["点数"] * x["手数"] for x in rd) / T  # 档 × 手
                        row["毛档"] = pts / q
                        row["净档"] = row["毛档"] - (fee / yuan if yuan == yuan else 0)
                        row["净元"] = pts * yuan - fee * q
                        row["来回"] = len(rd)
            rows.append(row)
    return pd.DataFrame(rows)


def job(args):
    grp, prod = args
    x = run(prod, GROUPS[grp])
    x["模型版本"] = pg.MODEL_VERSION
    x["到期过滤版本"] = "expiry-2026-11-15"
    from 色块规则 import RULE_VERSION
    from 运行配置 import PROFILE
    x["色块规则版本"] = RULE_VERSION
    x["运行版本"] = PROFILE
    out = E.data_paths()["输出"] / grp
    out.mkdir(parents=True, exist_ok=True)
    x.to_pickle(out / f"{prod}.pkl")
    print(grp, prod, len(x), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    grp = sys.argv[1] if len(sys.argv) > 1 else "主"
    ps = sys.argv[2].split(",") if len(sys.argv) > 2 else E.PRODS
    with Pool(8) as p:
        p.map(job, [(grp, x) for x in ps])
