"""开盘预估与复盘共用的外盘分档、回归系数拟合与历史针查询模型。

纯计算与本地历史表查询模块（仅依赖 开盘基础、报表格式 与 numpy/pandas），
供 开盘预估.py 与 开盘复盘.py 共同调用，消除 开盘预估 对 开盘复盘 入口文件的反向依赖。
"""
import math
from datetime import timedelta
from pathlib import Path

from 报表格式 import CSS, Raw, esc, fmt, num, page, table
from 开盘基础 import (
    DATA, HERE, NEEDLE_GATE, RATIO_BINS, REC_FILE, REVIEW, TICK,
    load_closes, month_no, needle_truth, offset_of, product_of, read_csv, read_ticks, session_of, small,
)
import numpy as np
import pandas as pd

COEF_FILE = REVIEW / "系数历史.csv"
BASE_FILE = REVIEW / "针_日线基线.csv"
PAGE_DIR = HERE / "复盘网页"
FORECAST_DIR = HERE / "预估"
LEAD = timedelta(minutes=7)  # 预估在开盘前 7 分钟（20:53 / 8:53）
BINS = [(1, "没波动"), (3, "小"), (6, "大"), (math.inf, "超大")]  # 外盘涨跌幅绝对值的上限（%）
BUCKETS = [b for _, b in BINS]
DIRS = ("涨", "跌")
COEF_N, BAND_N, ALARM_N = 250, 60, 20
DAY_MIN = 20  # 日盘攒够 20 次才单独算系数，之前借夜盘的
COEF_COLS = ["品种", "开盘时间", "场次", "主力", "昨收", "开盘价", "国内跳空%", "外盘涨跌%", "外盘时段", "来源"]


def opened(rec: pd.DataFrame) -> pd.DataFrame:
    """真开过盘、有 tick 的行（去掉只有预估的）。"""
    return rec[rec["针"].notna() | rec["首笔价差"].notna()]


def bucket(move) -> str:
    if move is None or pd.isna(move):
        return ""
    return next(lab for hi, lab in BINS if abs(move) < hi)


def direction_of(move) -> str:
    """外盘方向：涨 / 跌；没有数或正好没动是空的。"""
    m = num(move)
    return "" if m is None or abs(m) < 1e-9 else ("涨" if m > 0 else "跌")


def side(change, move) -> str:
    """外盘涨、价差比昨收价差往上 = 同向，外盘跌、价差往下也是同向；反过来 = 反向。"""
    c, m = num(change), num(move)
    if c is None or m is None:
        return ""
    if abs(m) < 1e-9:
        return "外盘没动"
    if abs(c) < 1e-9:
        return "不变"
    return "同向" if (c > 0) == (m > 0) else "反向"


def ratio_bin(x) -> str:
    v = num(x)
    return "" if v is None else next(lab for hi, lab in RATIO_BINS if v < hi)


def load_coef() -> pd.DataFrame:
    df = read_csv(COEF_FILE)
    if df is None:
        return pd.DataFrame(columns=COEF_COLS)
    df["开盘时间"] = pd.to_datetime(df["开盘时间"])
    return df.dropna(subset=["国内跳空%", "外盘涨跌%"]).sort_values("开盘时间")


def fit(coef: pd.DataFrame, product: str, session: str, before, move=None) -> dict | None:
    """国内跳空% ≈ 系数 × 外盘涨跌%（不加截距），用这个品种在 before 之前最近 250 次开盘。"""
    rows = coef[(coef["品种"] == product) & (coef["开盘时间"] < pd.Timestamp(before))]
    day = rows[rows["场次"] == "日盘"]
    use = day if session == "日盘" and len(day) >= DAY_MIN else rows[rows["场次"] == "夜盘"]
    note = f"日盘只有 {len(day)} 次（攒够 {DAY_MIN} 次才单独算），先借夜盘的系数" if session == "日盘" and use is not day else ""
    use = use.tail(COEF_N)
    if len(use) < 20:
        return None
    x, y = use["外盘涨跌%"].to_numpy(float), use["国内跳空%"].to_numpy(float)
    beta = float(x @ y / (x @ x))
    res = y - beta * x
    band = np.percentile(res[-BAND_N:], [10, 90])
    r20 = res[-ALARM_N:]
    alarms = []
    if np.median(np.abs(r20)) > 2 * np.median(np.abs(res)):
        alarms.append(f"误差变大：最近 {ALARM_N} 次的误差（中位 {np.median(np.abs(r20)):.2f}%）"
                      f"是 {len(res)} 次（{np.median(np.abs(res)):.2f}%）的两倍多，外盘和国内的关系可能变了")
    up, dn = int((r20 > 0).sum()), int((r20 < 0).sum())
    if max(up, dn) >= 15:
        alarms.append(f"偏一边：最近 {ALARM_N} 次有 {max(up, dn)} 次国内开得比预估{'高' if up > dn else '低'}")
    out = {"系数": beta, "次数": len(use), "误差下沿%": float(band[0]), "误差上沿%": float(band[1]),
           "报警": alarms, "说明": note, "起": use["开盘时间"].iloc[0], "止": use["开盘时间"].iloc[-1],
           "来源": "、".join(dict.fromkeys(s.split("（")[0] for s in use["来源"]))}
    b = bucket(move)
    if b and direction_of(move):
        all_rows = rows[rows["场次"] == use["场次"].iloc[0]]
        a = all_rows["外盘涨跌%"].abs()
        lo = {"没波动": 0.3, "小": 1, "大": 3, "超大": 6}[b]
        hi = {"没波动": 1, "小": 3, "大": 6, "超大": math.inf}[b]
        s = all_rows[(a >= lo) & (a < hi) & ((all_rows["外盘涨跌%"] > 0) == (move > 0))]
        out["这一档次数"] = len(s)
        out["这一档跟了"] = float(np.median(s["国内跳空%"] / s["外盘涨跌%"])) if len(s) else None
    return out


def needle_base(product: str, offset, dirn: str, bkt: str):
    """两年日线粗估（复盘数据/针_日线基线.csv）。"""
    base = read_csv(BASE_FILE)
    if base is None or not bkt or not dirn or "外盘方向" not in base:
        return None
    r = base[(base["品种"] == product) & (base["腿1相对主力"].astype(str) == str(offset))
             & (base["外盘方向"] == dirn) & (base["分档"] == bkt)]
    return r.iloc[0].to_dict() if len(r) else None


def tick_history(rec: pd.DataFrame, product: str, offset: int, dirn: str, bkt: str, before) -> dict:
    """开盘复盘记下的 tick（同品种、腿1 相对主力同样几个月、外盘同方向同一档）：针和首笔方向统计。"""
    if rec is None or not len(rec) or not bkt or not dirn or "外盘方向" not in rec:
        return {"次数": 0}
    s = rec[(rec["品种"] == product) & (rec["腿1相对主力"] == offset) & (rec["外盘方向"] == dirn) & (rec["分档"] == bkt)
            & (pd.to_datetime(rec["开盘"], format="%Y-%m-%d %H:%M") < pd.Timestamp(before))]
    s = opened(s)
    out = {"次数": len(s)}
    for k in ("针方向", "首笔方向"):
        v = s[k].fillna("")
        out[k] = {x: int((v == x).sum()) for x in ("同向", "反向", "不变")}
    return out


def latest_page() -> Path | None:
    """最新的复盘网页（开盘预估页链过来用）。"""
    pages = sorted(PAGE_DIR.glob("????-??-??_????.html"))
    return pages[-1] if pages else None
