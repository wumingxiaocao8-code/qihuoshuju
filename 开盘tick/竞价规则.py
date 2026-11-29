"""59 分集合竞价判断纯规则、首笔区间回归、换月/薄大/腿2标记与历史回放计算。

纯确定性计算模块（不含天勤实时订阅循环、NTP 校时与浮层进程拉起），
供 竞价判断.py、开盘复盘.py、色块对账.py、委托复盘.py、回放数据.py 共同调用，
使各业务规则与挂价比例常量只在此处单一定义。
"""
import math
from datetime import datetime, timedelta
from pathlib import Path

import 开盘基础 as rv
import 看板配置 as fl
import 出界 as ob
import pandas as pd

CSV_NAME, JSON_NAME = "竞价判断.csv", "竞价判断.json"
# ---- 判断规则 v1 ----
RATIO_LO, RATIO_HI = rv.RATIO_BINS[0][0], rv.RATIO_BINS[1][0]
CLOSE_OUT = 0.5
HOLD_HI, HOLD_LO = 0.75, 0.40
BIG = 1.5
RET_MIN, RET_N, RET_KIND_N = 3, 10, 8
RET_DEFAULT = (0.17, 1.31)
# ---- 混合版与挂价比例权威定义 ----
MIX_RATIO = 0.9
MIX = {p: MIX_RATIO for p in rv.NEEDLE_GATE}
SLACK = {p: round(g / 3) for p, g in rv.NEEDLE_GATE.items()}
NEAR = 0.2
HALF = 0.5
HALF_BY = {"ag": 1 / 3, "sn": 1 / 3, "ni": 1 / 3}
FAR = {"sc": (0.55, 5, 5), "nr": (0.6, 7, 3), "fu": (0.55, 5, 5), "bu": (0.55, 5, 5), "ag": (0.5, 7, 3),
       "cu": (0.65, 5, 5), "al": (0.6, 5, 5), "zn": (0.6, 5, 5), "pb": (0.6, 5, 5), "sn": (0.5, 5, 5), "ni": (0.5, 5, 5),
       "ao": (0.55, 5, 5), "br": (0.6, 5, 5), "sp": (0.65, 5, 5), "rb": (0.6, 5, 5), "hc": (0.6, 3, 7), "ru": (0.6, 5, 5),
       "ss": (0.6, 5, 5)}
FIT = tuple(rv.NEEDLE_GATE)
FIT_N, FIT_MIN, FIT_Q = 150, 60, (0.1, 0.9)
FIT_Q_BY = {p: (0.05, 0.95) for p in ("fu", "bu", "ao", "br", "sp", "rb", "hc", "ru", "ss")}
SEED = rv.REVIEW / "两年回放_{}.csv"
# ---- 重仓、放宽、换月、小针、腿2、交割月、薄大 ----
HEAVY = 2.0
HEAVY_SHOW = ("sc", "nr", "fu", "bu", "ag", "cu", "al", "zn", "pb", "sn", "ni", "ao", "br", "sp", "rb", "hc", "ru", "ss", "nr-ru")
FEE_SKIP = ("cu",)
RELAX = ("ag", "al", "zn", "pb", "br", "rb", "hc", "ao")
TAG_STYLE = {"腿2秒进": "快", "量少": "少", "不重": "灰", "小针": "针", "换月": "换", "交割月": "灰", "界内": "灰"}
ROLL_OFF = {"br": 1.0}
ROLL_ALL = True
ROLL_VOL, ROLL_SHRINK, ROLL_DAYS = 0.75, 0.2, 5
SMALL = {}  # 11-08 他定的：fu 小针关闭（同事版配置同步校验此项必须为空字典）
LEG2_ALWAYS = True
LEG2_STRONG = 2.0
DELIVERY_SKIP = True
BOOK_SHOW = ("sc",)
THIN_STEP = 5
THIN_N, THIN_MIN = 40, 10
BOOK_SEED = rv.REVIEW / "腿2盘口_{}.csv"
SYMBOL = rv.SYMBOL
SAY = {"真": "大概率整根开到", "半真": "大概率开到一部分", "假": "大概率开不到（假）"}
KINDS = tuple(SYMBOL)
LEVELS = [(1, "一"), (2, "二"), (3, "三"), (4, "四"), (5, "五")]
CSV_COLS = ["色块字段版本", "重仓倍数", "重仓量少", "开盘", "组合", "腿1", "腿2", "品种", "档", "符号", "首笔下沿", "首笔上沿", "理由", "昨收价差", "腿1竞价", "腿2竞价",
            "针", "针偏几档", "门槛", "冷门腿", "冷门腿竞价手数", "冷门腿竞价占持仓‰", "冷门腿竞价持仓变化", "竞价量分",
            "立刻能卖", "立刻能买", "托住几成", "盘口分", "合计", "保留比例下", "保留比例上", "保留比例依据", "腿1盘口宽档",
            "腿1竞价手数", "腿1卖一量", "腿1买一量", "腿2竞价手数", "腿2卖一量", "腿2买一量", "一档", "文字", "快照时间", "算好时间", "来源",
            "v1档", "猜首笔", "区间依据", "立刻能成交几倍门槛", "腿1跳空档", "腿2跳空档", "主力动得少", "重仓标记", "近", "首笔半",
            "腿2台阶2", "腿2要吃五档", "腿2五档均", "腿2平时", "腿2厚薄倍", "腿2平时依据", "薄大", "不重", "远档", "两层手数", "小针", "持仓比", "量比", "换月条件", "换月", "换月缺数", "昨收来源", "交割月", "出界", "近40节高", "近40节低", "出界节数", "出界依据"]

num = rv.num


def half_up(x: float) -> int:
    return int(math.copysign(math.floor(abs(x) + 0.5), x))


def decimals(t: float) -> int:
    return max(0, math.ceil(-math.log10(t) - 1e-9))


def price(x, t: float) -> str:
    return "" if x is None else f"{x:.{decimals(t)}f}"


def half_of(prod) -> float:
    return HALF_BY.get(prod, HALF)


def judge(a: dict | None, b: dict | None, close1, close2, t: float, gate, names=("腿1", "腿2"), mix=None, slack=0,
          relax=False, small=None) -> dict:
    out = {"档": "不判断", "色块字段版本": 1, "重仓倍数": None, "重仓量少": False}
    if a is None or b is None:
        out["理由"] = "、".join(f"{n} 没收到竞价快照" for n, x in zip(names, (a, b)) if x is None)
        return out
    out["腿1竞价"], out["腿2竞价"] = a["竞价价"], b["竞价价"]
    if a["买一"] is not None and b["卖一"] is not None:
        out["立刻能卖"] = round(a["买一"] - b["卖一"], 6)
    if a["卖一"] is not None and b["买一"] is not None:
        out["立刻能买"] = round(a["卖一"] - b["买一"], 6)
    if a["买一"] is not None and a["卖一"] is not None:
        out["腿1盘口宽档"] = round((a["卖一"] - a["买一"]) / t, 1)
    if close1 is None or close2 is None:
        out["理由"] = "没有昨收价"
        return out
    base = round(close1 - close2, 6)
    out["昨收价差"] = base
    if a["竞价价"] is None or b["竞价价"] is None:
        out["理由"] = "、".join(f"{n} 竞价没成交" for n, x in zip(names, (a, b)) if x["竞价价"] is None)
        return out
    needle = round(a["竞价价"] - b["竞价价"], 6)
    dev = (needle - base) / t
    d = half_up(dev)
    out |= {"针": needle, "针偏几档": round(dev, 1), "门槛": gate}
    g1, g2 = round((a["竞价价"] - close1) / t, 6), round((b["竞价价"] - close2) / t, 6)
    out |= {"腿1跳空档": round(g1, 1), "腿2跳空档": round(g2, 1), "主力动得少": abs(g2) < abs(g1)}
    if gate is None:
        out["理由"] = f"还没定门槛（针偏 {d:+d} 档）"
        return out
    if abs(d) < gate:
        k = "立刻能卖" if d > 0 else "立刻能买"
        e = half_up(round((out[k] - base) / t, 6)) * (1 if d > 0 else -1) if small and d and k in out else None
        if e is not None and e >= small:
            guess = base + (mix or MIX_RATIO) * (out[k] - base)
            out |= {"档": "半真", "小针": "小针", "猜首笔": round(guess, decimals(t) + 1),
                    "理由": f"针偏 {d:+d} 档，没出门槛 {gate} 档；但竞价后{k}的价差 {price(out[k], t)}，顺着针偏 {e} 档（≥ {small} 档），"
                            f"算小针 ▲（两年回放这种针挂首笔半也赚，测试/2026-11-06_fu专项/小结.md）"}
            return out
        out |= {"档": "没针", "理由": f"针偏 {d:+d} 档，没出门槛 {gate} 档"}
        return out
    why, vol, few = [], 0, False
    legs = []
    for n, x in zip(names, (a, b)):
        if x["持仓"] is not None and x["持仓变化"] is not None and x["持仓"] - x["持仓变化"] > 0:
            legs.append((x["持仓"] - x["持仓变化"], n, x))
    if legs:
        oi, n, x = min(legs, key=lambda z: z[0])
        ratio = round(x["竞价手数"] * 1000 / oi, 6)
        vol = 1 if ratio >= RATIO_HI else -1 if ratio < RATIO_LO else 0
        few = ratio < RATIO_LO
        out |= {"冷门腿": n, "冷门腿竞价手数": int(x["竞价手数"]), "冷门腿竞价占持仓‰": round(ratio, 2),
                "冷门腿竞价持仓变化": int(x["持仓变化"])}
        why.append(f"冷门腿 {n} 竞价 {int(x['竞价手数'])} 手、占持仓 {ratio:.2f}‰（{vol:+d}）")
        if x["持仓变化"] < -CLOSE_OUT * x["竞价手数"]:
            vol = -1
            why.append(f"竞价后持仓少了 {-int(x['持仓变化'])} 手，平仓为主，竞价量分算 -1")
    else:
        why.append("没有持仓数，竞价量不打分（0）")
    out["竞价量分"] = vol
    k = "立刻能卖" if d > 0 else "立刻能买"
    book, times = 0, None
    if k in out:
        hold = round((out[k] - base) / (needle - base), 6)
        book = 1 if hold >= HOLD_HI else 0 if hold >= HOLD_LO else -1
        out["托住几成"] = round(hold, 2)
        times = round((out[k] - base) / t, 6) * (1 if d > 0 else -1) / gate
        out["立刻能成交几倍门槛"] = round(times, 2)
        why.append(f"竞价后{k}的价差 {price(out[k], t)}，托住针 {hold * 100:.0f}%（{book:+d}），偏出门槛 {times:.1f} 倍")
    else:
        why.append(f"盘口缺一边，看不到{k}的价差（0）")
    out["盘口分"] = book
    out["合计"] = vol + book
    heavy = times is not None and times >= HEAVY - 1e-9
    soft = relax and vol == -1 and book == 0 and mix is not None
    if vol + book <= -1 and k in out and not heavy and not soft:
        out["档"] = out["v1档"] = "假"
        why.append(f"合计 {vol + book:+d} → 大概率假")
        out["理由"] = "；".join(why)
        return out
    locked = ("" if vol + book > -1 else
              f"，但立刻能成交那边偏出门槛 {times:.1f} 倍（≥ {HEAVY:g} 倍，两年回放里这样的全开到了门槛外），不判 ❌" if heavy else
              "，但只是竞价量少、盘口还托得住，不直接判 ❌（冷门腿竞价量本来就少，这时量分分不出真假），按猜首笔判" if soft else
              "，但盘口缺一边（多半是涨跌停锁住），光凭竞价量分不判 ❌")
    v1 = out["v1档"] = "真" if abs(d) < BIG * gate else "半真"
    v1_why = f"针偏 {abs(d)} 档，{'不到' if v1 == '真' else '到了'}门槛 {gate} 档的 {BIG} 倍"
    if mix is not None and k in out:
        g = round(mix * round((out[k] - base) / t, 6), 6)
        guess = base + g * t
        kind = rv.needle_truth(dev, g, gate)
        out["档"] = "假" if kind == "反向" else kind
        m = half_up(g) if d > 0 else -half_up(g)
        near = out["档"] == "假" and m >= gate - slack
        if near:
            out["档"] = "半真"
        out["猜首笔"] = round(guess, decimals(t) + 1)
        why.append(f"合计 {vol + book:+d}{locked}；猜首笔 = 昨收价差 + {mix} ×（{k} − 昨收价差）= {guess:.{decimals(t) + 1}f}，偏 {half_up(g):+d} 档"
                   f"（针 {d:+d} 档、门槛 {gate} 档{f'，差门槛 {gate - m} 档、在 {slack} 档以内，不判 ❌' if near else ''}）"
                   f"→ {SAY[out['档']]}；v1 会判 {SYMBOL[v1]}（{v1_why}）")
    else:
        out["档"] = v1
        why.append(f"合计 {vol + book:+d}{locked}；{v1_why} → {SAY[v1]}" + ("（盘口缺一边，按 v1）" if mix is not None else ""))
    if heavy and out["档"] in ("真", "半真"):
        out["重仓倍数"] = math.floor(times * 10 + 1e-9) / 10
        out["重仓量少"] = bool(few)
        out["重仓标记"] = " ".join([f"重{out['重仓倍数']:.1f}"] + ["腿2秒进"] * out["主力动得少"] + ["量少"] * few)
        why.append(f"重仓标记「{out['重仓标记']}」：立刻能成交那边偏出门槛 {times:.1f} 倍"
                   + (f"；主力竞价跳了 {g2:+.0f} 档、腿1 {g1:+.0f} 档，主力动得少，腿2 要秒进" if out["主力动得少"] else "")
                   + (f"；冷门腿竞价只占持仓 {out['冷门腿竞价占持仓‰']:.2f}‰，能成交的手数少" if few else ""))
    out["理由"] = "；".join(why)
    return out


def retention(past, before: datetime, kind: str | None = None, product: str | None = None) -> tuple:
    if past is None or not len(past) or "首笔偏几档" not in past:
        return RET_DEFAULT + ("默认（还没有开盘复盘）",)
    p = past[pd.to_datetime(past["开盘"], format="%Y-%m-%d %H:%M", errors="coerce") < pd.Timestamp(before)]
    p = p[~p["品种"].astype(str).str.contains("-") & p["针偏几档"].notna() & p["首笔偏几档"].notna()]
    if product is not None:
        p = p[p["品种"].astype(str) == product]
    p = p[p["针偏几档"].abs() >= RET_MIN]
    r = p["首笔偏几档"] / p["针偏几档"]
    if kind and "59分判断" in p:
        k = r[p["59分判断"] == kind]
        if len(k) >= RET_KIND_N:
            return float(k.quantile(.1)), float(k.quantile(.9)), f"过去判成 {SYMBOL[kind]} 的 {len(k)} 根针"
    if len(r) >= RET_N:
        return float(r.quantile(.1)), float(r.quantile(.9)), f"过去 {len(r)} 根针"
    return RET_DEFAULT + (f"默认（过去只有 {len(r)} 根针，不够 {RET_N} 根）",)


def snap_out(lo: float, hi: float, t: float) -> tuple:
    nd = decimals(t)
    return round(math.floor(lo / t + 1e-6) * t, nd), round(math.ceil(hi / t - 1e-6) * t, nd)


def first_range(j: dict, t: float, ret: tuple) -> tuple | None:
    bands = []
    if "立刻能卖" in j and "立刻能买" in j:
        bands.append((min(j["立刻能卖"], j["立刻能买"]) - t, max(j["立刻能卖"], j["立刻能买"]) + t))
    if "针" in j and "昨收价差" in j:
        m = j["针"] - j["昨收价差"]
        x, y = j["昨收价差"] + m * ret[0], j["昨收价差"] + m * ret[1]
        bands.append((min(x, y), max(x, y)))
    if not bands:
        return None
    lo, hi = min(b[0] for b in bands), max(b[1] for b in bands)
    return snap_out(lo, hi, t)


def axes(dev, base, sell, buy, t: float) -> tuple:
    s = -1 if dev < 0 else 1
    e = num(sell if s > 0 else buy)
    return s, abs(dev), None if e is None else s * (e - base) / t


_FITS = {}


def qreg(A: list, y: list, q: float) -> list:
    import numpy as np
    from scipy.optimize import linprog
    A, y = np.asarray(A, float), np.asarray(y, float)
    n, p = A.shape
    c = np.r_[np.zeros(p), q * np.ones(n), (1 - q) * np.ones(n)]
    r = linprog(c, A_eq=np.c_[A, np.eye(n), -np.eye(n)], b_eq=y, bounds=[(None, None)] * p + [(0, None)] * (2 * n),
                method="highs")
    if not r.success:
        raise RuntimeError(r.message)
    return [float(v) for v in r.x[:p]]


def range_fit(past, before: datetime, product: str) -> dict | None:
    key = (product, before)
    if key in _FITS:
        return _FITS[key]
    _FITS[key] = None
    t = rv.TICK.get(product)
    try:
        live = past is not None and {"立刻能卖", "立刻能买", "针偏几档", "首笔偏几档"} <= set(past.columns)
        seed_path = rv.REVIEW / f"两年回放_{product}.csv"
        parts = [p for p in (rv.read_csv(seed_path), past[past["品种"] == product] if live else None)
                 if p is not None and len(p)]
        if not parts or not t:
            return None
        d = pd.concat(parts, ignore_index=True)
        d = d[pd.to_datetime(d["开盘"], format="%Y-%m-%d %H:%M", errors="coerce") < pd.Timestamp(before)]
        d = d.dropna(subset=["昨收价差", "针偏几档", "首笔偏几档", "立刻能卖", "立刻能买"])
        d = d.drop_duplicates(["开盘", "组合"], keep="last").sort_values("开盘")
        openings = d["开盘"].drop_duplicates().tail(FIT_N)
        if len(openings) < FIT_MIN:
            return None
        d = d[d["开盘"].isin(openings)]
        rows = [axes(r["针偏几档"], r["昨收价差"], r["立刻能卖"], r["立刻能买"], t) + (r["首笔偏几档"],) for _, r in d.iterrows()]
        A = [[1.0, e, x] for s, x, e, y in rows]
        Y = [s * y for s, x, e, y in rows]
        qs = FIT_Q_BY.get(product, FIT_Q)
        lo, hi = (qreg(A, Y, q) for q in qs)
    except Exception as e:
        print(f"{product} 首笔区间的分位回归没算出来，用老办法：{type(e).__name__} {e}")
        return None
    _FITS[key] = {"下": lo, "上": hi, "次数": len(openings), "起": d["开盘"].iloc[0], "止": d["开盘"].iloc[-1],
                  "几成": f"{'零一二三四五六七八九十'[round((qs[1] - qs[0]) * 10)]}成"}
    return _FITS[key]


def fit_range(j: dict, t: float, fit: dict | None) -> tuple | None:
    if fit is None or "针" not in j or "昨收价差" not in j:
        return None
    base = j["昨收价差"]
    s, x, e = axes((j["针"] - base) / t, base, j.get("立刻能卖"), j.get("立刻能买"), t)
    if e is None:
        return None
    lo, hi = (c[0] + c[1] * e + c[2] * x for c in (fit["下"], fit["上"]))
    a, b = base + s * min(lo, hi) * t, base + s * max(lo, hi) * t
    return snap_out(min(a, b), max(a, b), t)


def fit_note(fit: dict) -> str:
    a, b = fit["下"], fit["上"]
    return (f"最近 {fit['次数']} 次开盘（{fit['起'][:10]} ~ {fit['止'][:10]}）的{fit.get('几成', '八成')}范围：顺着针的方向，"
            f"下沿 {a[0]:+.1f} {a[1]:+.2f}×E {a[2]:+.2f}×X 档、上沿 {b[0]:+.1f} {b[1]:+.2f}×E {b[2]:+.2f}×X 档"
            "（E = 立刻能成交那边偏几档，X = 针偏几档）")


def trade_day(o: datetime):
    d = o.date()
    if o.hour >= 18:
        d += timedelta(days=1)
        while d.weekday() >= 5:
            d += timedelta(days=1)
    return d


def delivery_legs(o: datetime, c1: str, c2: str) -> list[str]:
    if not DELIVERY_SKIP:
        return []
    ym = f"{trade_day(o):%y%m}"
    return [c for c in (c1, c2) if c[-4:].isdigit() and c[-4:] <= ym]


def snap_from_ticks(df, o: datetime) -> dict | None:
    r = rv.auction_snapshot(df, o)
    if r is None:
        return None
    vol = num(r.get("成交手数")) or 0
    return {"时间": r.name.to_pydatetime(), "竞价价": num(r["最新价"]) if vol > 0 else None, "竞价手数": vol,
            "持仓": num(r.get("持仓量")), "持仓变化": num(r.get("持仓变化")), "买一": num(r.get("买一价")),
            "卖一": num(r.get("卖一价")), "买一量": num(r.get("买一量")), "卖一量": num(r.get("卖一量")),
            **{f"{w}{k}{x}": num(r.get(f"{w}{c}{x}")) for k, c in LEVELS for w in ("买", "卖") for x in ("价", "量")}}


def five_avg(x: dict | None):
    if not x:
        return None
    v = [x.get(f"{w}{k}量") for k, _ in LEVELS for w in ("买", "卖")]
    if any(y is None for y in v) or not sum(v):
        return None
    return sum(v) / 2


_NORM = {}


def book_norm(o: datetime, product: str) -> tuple:
    key = (o, product)
    if key in _NORM:
        return _NORM[key]
    night = o.hour >= 20
    vals = {}
    seed = rv.read_csv(rv.REVIEW / f"腿2盘口_{product}.csv")
    if seed is not None and len(seed):
        for _, r in seed.iterrows():
            t = datetime.strptime(str(r["开盘"]), "%Y-%m-%d %H:%M")
            if num(r.get("腿2五档均")):
                vals[t] = num(r["腿2五档均"])
    for d in sorted(rv.DATA.glob("20??-??-??_????")):
        try:
            t = datetime.strptime(d.name, "%Y-%m-%d_%H%M")
        except ValueError:
            continue
        if t >= o or (t.hour >= 20) != night:
            continue
        j = rv.read_csv(d / CSV_NAME)
        if j is None or "品种" not in j:
            continue
        j = j[(j["品种"] == product) & j["腿2"].notna()]
        if not len(j):
            continue
        v = num(j.iloc[0].get("腿2五档均")) if "腿2五档均" in j else None
        if v is None:
            files = list(d.glob(f"*.{j.iloc[0]['腿2']}.csv"))
            v = five_avg(snap_from_ticks(rv.read_ticks(files[0]), t)) if files else None
        if v:
            vals[t] = v
    past = [v for t, v in sorted(vals.items()) if t < o and (t.hour >= 20) == night][-THIN_N:]
    out = (None, f"同场次只有 {len(past)} 次开盘（要 {THIN_MIN} 次）") if len(past) < THIN_MIN else (
        float(pd.Series(past).median()), f"{'夜盘' if night else '日盘'}前 {len(past)} 次开盘的中位数")
    _NORM[key] = out
    return out


def leg2_book(j: dict, x: dict | None, t: float, o: datetime, product: str) -> dict:
    out = {}
    avg = five_avg(x)
    if avg is not None:
        out["腿2五档均"] = round(avg, 1)
    dev = j.get("针偏几档")
    if not x or dev is None or dev == 0:
        return out
    w = "卖" if dev > 0 else "买"
    p1, p2 = x.get(f"{w}1价"), x.get(f"{w}2价")
    if p1 is not None and p2 is not None:
        out["腿2台阶2"] = round((p2 - p1) / t * (1 if dev > 0 else -1), 1)
    vol = [x.get(f"{w}{k}量") for k, _ in LEVELS]
    if all(v is not None for v in vol):
        out["腿2要吃五档"] = int(sum(vol))
    if product not in BOOK_SHOW:
        return out
    norm, why = book_norm(o, product)
    out["腿2平时依据"] = why
    if norm is None or "腿2要吃五档" not in out:
        return out
    out["腿2平时"] = round(norm, 1)
    out["腿2厚薄倍"] = round(out["腿2要吃五档"] / norm, 2)
    if (j.get("档") in ("真", "半真") and out.get("腿2台阶2") is not None and out["腿2台阶2"] >= THIN_STEP - 1e-9
            and out["腿2厚薄倍"] < 1):
        out["薄大"] = "薄大"
    return out


def oi_ratio(a: dict | None, b: dict | None) -> float | None:
    pre = []
    for x in (a, b):
        if not x or x.get("持仓") is None or x.get("持仓变化") is None or x["持仓"] - x["持仓变化"] <= 0:
            return None
        pre.append(x["持仓"] - x["持仓变化"])
    return pre[0] / pre[1]


def roll_conds(p: str, c1: str, c2: str, o, a: dict | None, b: dict | None) -> dict:
    import 主力表 as zl
    out = {"条件": [], "说明": [], "持仓比": None, "量比": None, "缺数": ""}
    m1, m2 = c1[-4:], c2[-4:]
    ds, why = zl.ref_day(o)
    if not ds:
        out["缺数"] = f"换月 B、C 未知：{why}"
    day = zl._raw(ds).get(p, {}) if ds else {}
    v1, o1 = day.get(m1, (None, None))
    v2, o2 = day.get(m2, (None, None))
    ratio = oi_ratio(a, b)
    if ratio is None and o1 and o2:
        ratio = o1 / o2
    if ratio is not None:
        out["持仓比"] = round(ratio, 2)
        if ratio >= 1:
            out["条件"].append("A")
            out["说明"].append(f"{c1} 开盘前持仓是 {c2} 的 {ratio:.2f} 倍")
    if v1 is not None and v2:
        out["量比"] = round(v1 / v2, 2)
        if v1 / v2 >= ROLL_VOL:
            out["条件"].append("B")
            out["说明"].append(f"{ds} 成交量 {c1} 是 {c2} 的 {v1 / v2:.0%}")
        days = zl._days()
        if ds not in days:
            zl._days.cache_clear()
            days = zl._days()
        i = days.index(ds)
        past = days[max(0, i - ROLL_DAYS):i]

        def avg(m):
            v = [zl._raw(d).get(p, {}).get(m, (None,))[0] for d in past]
            v = [x for x in v if x is not None]
            return sum(v) / len(v) if len(v) >= 3 else None

        a1, a2 = avg(m1), avg(m2)
        if a1 and a2 and v2 <= a2 * (1 - ROLL_SHRINK) and v1 >= a1 * (1 + ROLL_SHRINK):
            out["条件"].append("C")
            out["说明"].append(f"{ds} 收盘 {c2} 缩量到前 {ROLL_DAYS} 日均量的 {v2 / a2:.0%}、{c1} 放量到 {v1 / a1:.0%}")
    return out


def roll_label(conds: list) -> str | None:
    ab = sum(c in conds for c in ("A", "B"))
    if ab == 0:
        return None
    if ab == 2:
        return "换月！" if "C" in conds else "换月2"
    return "换月"


def leg2_slow(r: dict) -> bool:
    return r.get("档") in ("真", "半真", "假") and r.get("主力动得少") == True  # noqa: E712


def leg2_strong(r: dict) -> bool:
    g2, gate = r.get("腿2跳空档"), r.get("门槛")
    try:
        return LEG2_STRONG is not None and leg2_slow(r) and float(gate) > 0 and abs(float(g2)) >= LEG2_STRONG * float(gate)
    except (TypeError, ValueError):
        return False


def leg2_times(r: dict) -> float | None:
    g2, gate = r.get("腿2跳空档"), r.get("门槛")
    try:
        return math.floor(abs(float(g2)) / float(gate) * 10 + 1e-9) / 10 if leg2_slow(r) and float(gate) > 0 else None
    except (TypeError, ValueError):
        return None


def book_of(r: dict) -> list:
    legs = [[r[n], r.get(f"{n}竞价手数")] for n in ("腿1", "腿2")]
    return legs if any(x[1] is not None for x in legs) else []


def grouped(d: dict) -> dict:
    out = {}
    for p, v in d.items():
        out.setdefault(v, []).append(p)
    return out


def tags_of(r: dict) -> list:
    if r.get("档") == "不判断" and isinstance(r.get("交割月"), str) and r.get("交割月"):
        return [["交割月", TAG_STYLE["交割月"]]]
    t = r.get("重仓标记")
    if r.get("品种") in BOOK_SHOW and r.get("薄大") == "薄大":
        out = [["薄大", "薄"]]
    elif r.get("品种") in FEE_SKIP and r.get("不重") == "不重":
        out = [["不重", "灰"]]
    elif r.get("品种") in HEAVY_SHOW and isinstance(t, str) and t:
        out = [[w, "重" if w.startswith("重") else TAG_STYLE.get(w, "少")] for w in t.split()]
    else:
        out = []
    if r.get("小针") == "小针":
        out.append(["小针", TAG_STYLE["小针"]])
    if r.get("换月") in ("换月", "换月2", "换月！"):
        out.append([r["换月"], TAG_STYLE["换月"]])
    if LEG2_ALWAYS and leg2_slow(r) and "腿2秒进" not in [w for w, _ in out]:
        out.append(["腿2秒进", TAG_STYLE["腿2秒进"]])
    if leg2_strong(r):
        out = [["腿2秒进！", st] if w == "腿2秒进" else [w, st] for w, st in out]
    if ob.ON and r.get("出界") == "界内" and r.get("档") in ("真", "半真"):
        out.append(["界内", TAG_STYLE["界内"]])
    return out


def sizing_facts(r: dict):
    from 色块规则 import Facts, from_tags
    if num(r.get("色块字段版本")) != 1:
        return from_tags(r["组合"], r["档"], tags_of(r), leg2_times(r))
    p, kind = r["品种"], r["档"]
    thin = p in BOOK_SHOW and r.get("薄大") == "薄大"
    light = not thin and p in FEE_SKIP and r.get("不重") == "不重"
    heavy = not thin and not light and p in HEAVY_SHOW and num(r.get("重仓倍数")) is not None
    leg2 = (heavy and r.get("主力动得少") == True) or (LEG2_ALWAYS and leg2_slow(r))
    return Facts(rv.product_of(r["组合"]), kind, num(r["重仓倍数"]) if heavy else None,
                 bool(leg2), leg2_times(r), thin, light, heavy and r.get("重仓量少") == True,
                 r.get("小针") == "小针", r.get("换月") if r.get("换月") in ("换月", "换月2", "换月！") else None,
                 bool(ob.ON and r.get("出界") == "界内" and kind in ("真", "半真")))


def evaluate(o: datetime, pairs: list, snaps: dict, closes: dict, ticks: dict, past, source: str,
             missing: dict | None = None, out_cache: dict | None = None) -> list[dict]:
    rows, missing = [], missing or {}
    for s1, s2 in pairs:
        c1, c2 = s1.split(".")[-1], s2.split(".")[-1]
        p1, p2 = rv.product_of(s1), rv.product_of(s2)
        key = p1 if p1 == p2 else f"{p1}-{p2}"
        t = ticks.get(s1) or rv.TICK.get(p1) or 1
        if p1 != p2:
            t = min(t, ticks.get(s2) or rv.TICK.get(p2) or t)
        bad = [f"{s.split('.')[-1]} {missing[s]}" for s in (s1, s2) if s in missing]
        dlv = delivery_legs(o, c1, c2)
        if bad:
            j = {"档": "不判断", "理由": "、".join(bad)}
        elif dlv:
            j = {"档": "不判断", "交割月": "、".join(dlv),
                 "理由": f"{'、'.join(dlv)} 已进交割月，不判断：规则没在交割月腿上验过（两年回放定规则时去掉了交割月腿）"}
            bad = True
        else:
            j = judge(snaps.get(s1), snaps.get(s2), closes.get(s1), closes.get(s2), t,
                      rv.NEEDLE_GATE.get(key), (c1, c2), MIX.get(key), SLACK.get(key, 0), key in RELAX, SMALL.get(key))
            if p1 == p2 and p1 in FEE_SKIP and j.get("档") in ("真", "半真") and not j.get("重仓标记"):
                j["不重"] = "不重"
                j["理由"] = (j.get("理由", "") + f"；不重：{p1} 一组开平手续费约 3.3 档，两年回放不重的每手扣费后约 1 档、腿2 晚半秒就亏，"
                            "浮层贴灰框「不重」")
        if p1 == p2 and not bad and (ROLL_ALL or p1 in ROLL_OFF):
            try:
                rc = roll_conds(p1, c1, c2, o, snaps.get(s1), snaps.get(s2))
            except Exception as e:
                rc = {"条件": [], "说明": [], "持仓比": None, "量比": None, "缺数": f"换月没算成（{type(e).__name__}）"}
            j |= {k: rc[k] for k in ("持仓比", "量比") if rc.get(k) is not None}
            if rc.get("缺数"):
                j["换月缺数"] = rc["缺数"]
                if j.get("档") in ("真", "半真"):
                    j["理由"] = j.get("理由", "") + f"；{rc['缺数']}"
            if rc["条件"]:
                j["换月条件"] = "+".join(rc["条件"])
            label = roll_label(rc["条件"]) if (ROLL_ALL or "A" in rc["条件"]) else None
            if label and j.get("档") in ("真", "半真"):
                j["换月"] = label
                off = label != "换月" or p1 in ROLL_OFF
                j["理由"] = (j.get("理由", "") + f"；{label}：" + "、".join(rc["说明"])
                            + "，两年回放换月时判 ✅▲ 的针腿2 头半秒跑得多、现实成交偏亏（条件越多越亏），"
                            + ("浮层色块关" if off else "浮层色块降一级"))
        if p1 == p2 and not bad:
            j |= leg2_book(j, snaps.get(s2), t, o, p1)
            if j.get("薄大"):
                side = "卖" if j["针偏几档"] > 0 else "买"
                j["理由"] = (j.get("理由", "") + f"；薄大：腿2 要吃{side}盘，第二档离第一档 {j['腿2台阶2']:g} 档（≥ {THIN_STEP}），"
                            f"{side}一到{side}五 {j['腿2要吃五档']} 手、是平时（{j['腿2平时']:g} 手）的 {j['腿2厚薄倍']:.2f} 倍"
                            "（sc 两年回放这种腿2 晚半秒多半亏，浮层顶替「重」）")
        if not bad:
            try:
                ox = ob.judge(j, f"{c1}-{c2}", p1, p2, o, out_cache)
            except Exception as e:
                ox = {"出界": "不够", "出界依据": f"没算成（{type(e).__name__}）"}
            j |= ox
            if ox.get("出界") == "界内":
                j["理由"] = (j.get("理由", "") + f"；界内：竞价价差 {j['针']:g} 没顺着针冲出前 {ox['出界节数']} 节昨收价差"
                            f"（{ox['近40节低']:g} ~ {ox['近40节高']:g}，{ox['出界依据']}），两年回放界内的 ✅▲ 正滑只拿一半时每个半年都亏，"
                            "浮层贴灰框「界内」、色块降一级")
        fit = range_fit(past, o, key) if key in FIT else None
        rg = fit_range(j, t, fit)
        row = {"开盘": f"{o:%Y-%m-%d %H:%M}", "组合": f"{c1}-{c2}", "腿1": c1, "腿2": c2,
               "品种": key, **j, "符号": SYMBOL[j["档"]], "一档": t, "来源": source}
        if rg:
            row["区间依据"] = fit_note(fit)
        elif not dlv:
            ret = retention(past, o, j["档"] if j["档"] in ("真", "半真", "假") else None, key)
            rg = first_range(j, t, ret)
            row |= {"保留比例下": round(ret[0], 2), "保留比例上": round(ret[1], 2), "保留比例依据": ret[2],
                    "区间依据": f"盘口立刻能成交的价差两头各 1 档 + 保留比例（{ret[2]}）"}
        if rg:
            row |= {"首笔下沿": rg[0], "首笔上沿": rg[1]}
        name = fl.label_name(s1, s2)
        guess = f"{j['猜首笔']:.{decimals(t) + 1}f}" if j.get("猜首笔") is not None else ""
        if guess:
            row["首笔半"] = round(j["昨收价差"] + (j["猜首笔"] - j["昨收价差"]) * half_of(key), decimals(t) + 1)
            row["近"] = round(j["昨收价差"] + (j["猜首笔"] - j["昨收价差"]) * NEAR, decimals(t) + 1)
            far = FAR.get(key)
            if far:
                row["远档"] = round(j["昨收价差"] + (j["猜首笔"] - j["昨收价差"]) * far[0], decimals(t) + 1)
                row["两层手数"] = f"首笔半 {far[1]} 手 + 远档 {far[2]} 手"
        nd = decimals(t) + 1
        row["文字"] = (f"{name}  首笔 {guess}  首笔估 {row['首笔半']:.{nd}f}\n"
                      f"首笔区间 ({price(rg[0], t)} ~ {price(rg[1], t)})" if rg and guess else
                      f"{name}  首笔 {price(rg[0], t)} ~ {price(rg[1], t)}" if rg else
                      f"{name}  " if dlv else f"{name}  {j['理由']}")
        for n, s in (("腿1", s1), ("腿2", s2)):
            x = snaps.get(s) or {}
            row[f"{n}竞价手数"], row[f"{n}卖一量"], row[f"{n}买一量"] = x.get("竞价手数"), x.get("卖一量"), x.get("买一量")
        snap_t = [x["时间"] for x in (snaps.get(s1), snaps.get(s2)) if x and x.get("时间")]
        if snap_t:
            row["快照时间"] = f"{max(snap_t):%H:%M:%S.%f}"[:-5]
        rows.append(row)
    return rows


def replay_pair(folder: Path, o: datetime, s1: str, s2: str, closes: dict, past) -> dict:
    snaps = {s: snap_from_ticks(rv.read_ticks(folder / f"{s}.csv"), o) for s in (s1, s2)}
    cl = {s: closes.get(s, {}).get("收盘价") for s in (s1, s2)}
    tk = {s: closes.get(s, {}).get("最小变动价位") for s in (s1, s2)}
    return evaluate(o, [(s1, s2)], snaps, cl, tk, past, "回放")[0]


def read_live(folder: Path) -> dict:
    df = rv.read_csv(folder / CSV_NAME)
    if df is None or "来源" not in df:
        return {}
    return {r["组合"]: r.to_dict() for _, r in df.iterrows() if r["来源"] == "实盘"}


def review_cols(j: dict, first, prod=None) -> dict:
    lo, hi = num(j.get("首笔下沿")), num(j.get("首笔上沿"))
    v1 = j.get("v1档")
    guess, base = num(j.get("猜首笔")), num(j.get("昨收价差"))
    half = round(base + (guess - base) * half_of(prod), 4) if guess is not None and base is not None else None
    far = round(base + (guess - base) * FAR[prod][0], 4) if half is not None and prod in FAR else None
    out = {"59分判断": j.get("档", ""), "判断得分": num(j.get("合计")), "托住几成": num(j.get("托住几成")),
           "判断来源": j.get("来源", ""), "首笔下沿": lo, "首笔上沿": hi,
           "v1判断": v1 if isinstance(v1, str) and v1 else j.get("档", ""),
           "立刻能卖": num(j.get("立刻能卖")), "立刻能买": num(j.get("立刻能买")),
           "猜首笔": guess, "首笔半": half, "远档": far, "判断昨收价差": base,
           "实盘首笔半": num(j.get("首笔半")) if j.get("来源") == "实盘" else None,
           "实盘远档": num(j.get("远档")) if j.get("来源") == "实盘" else None}
    if lo is not None and hi is not None:
        out["预计首笔区间"] = f"{rv.fmt(lo, 4)} ~ {rv.fmt(hi, 4)}"
        f = num(first)
        if f is not None:
            out["首笔在区间里"] = "是" if lo - 1e-9 <= f <= hi + 1e-9 else "否"
    return out
