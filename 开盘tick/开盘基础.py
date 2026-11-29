"""开盘行情的字段、读取与针真假计算；不依赖复盘/预估入口或浮层。"""
import math
import re
import site
from pathlib import Path
from datetime import datetime, timedelta

VENV_SITE = Path.home()/".venvs/vault/Lib/site-packages"
if VENV_SITE.exists():
    site.addsitedir(str(VENV_SITE))
import pandas as pd
from 报表格式 import num, fmt, esc, table, Raw, page, read_rows, write_rows
from 看板配置 import LIST_FILE, product_of, read_list

HERE = Path(__file__).resolve().parent

DATA = HERE / "数据"

REVIEW = HERE / "复盘数据"

REC_FILE = REVIEW / "开盘复盘.csv"

NEEDLE_GATE = {"sc": 15, "fu": 20, "bu": 20, "ag": 10, "cu": 6, "sp": 5, "nr": 5, "br": 5, "ru": 5, "ss": 5,
               "ao": 8, "hc": 5, "rb": 5, "al": 5, "pb": 5, "zn": 5,
               "sn": 25, "ni": 10, "nr-ru": 8}  # ao 10-31 从 5 改 8（ao 晃得大，5–7 档小针扣费后每手只剩约 1 档，见 分析/2026-10-31/其余品种回放/小结.md 第 5 节）；sn、ni 10-31 加：上期所两年回放，5 档时锡 86% 的开盘都算出门槛（盘口本身就宽），见 分析/2026-10-31/有色开盘/小结.md 第 6 节；

TICK = {"sc": 0.1, "fu": 1, "bu": 1, "ag": 1, "au": 0.02, "cu": 10, "sp": 2, "nr": 5, "br": 5, "ru": 5, "ss": 5,
        "ao": 1, "hc": 1, "rb": 1, "al": 5, "pb": 5, "zn": 5, "ni": 10, "sn": 10, "lu": 1, "nr-ru": 5}

# 合约乘数（每手多少吨 / 千克 / 桶），档数 × 最小变动价位 × 乘数 = 每手元
MULT = {"au": 1000, "ag": 15, "cu": 5, "bc": 5, "al": 5, "zn": 5, "pb": 5, "ni": 1, "sn": 1, "ao": 20,
        "rb": 10, "hc": 10, "ss": 5, "wr": 10, "ru": 10, "nr": 10, "br": 5, "bu": 10, "fu": 10, "lu": 10,
        "sc": 1000, "sp": 10, "nr-ru": 10}

# 每手每腿手续费（元）：开仓、平今（核对记录与说明见 特殊挂法.md / 开盘复盘.py）
FEE_OPEN = {"cu": 27, "ao": 5.14, "br": 1.63, "sp": 0.95, "rb": 3.06, "hc": 3.22, "ru": 3.03, "ss": 2.02,
            "sc": 20.06, "fu": 2.31, "bu": 2.45, "nr": 3.23, "al": 3.02, "nr-ru": 3.19,
            "ag": 5.16, "zn": 3.02, "pb": 3.18, "sn": 3.03, "ni": 3.03}
FEE_CLOSE = {"cu": 54, "ao": 5.14, "br": 1.63, "sp": 0.02, "rb": 3.06, "hc": 3.22, "ru": 0.03, "ss": 0.02,
             "sc": 0.06, "fu": 0.02, "bu": 0.02, "nr": 0.02, "al": 3.02, "nr-ru": 0.025,
             "ag": 5.43, "zn": 0.02, "pb": 0.02, "sn": 3.03, "ni": 3.03}

SYMBOL = {"真": "✅", "半真": "▲", "假": "❌", "没针": "○", "不判断": "？"}

INE = {"sc", "lu", "nr", "bc", "ec"}
EXCHANGE = {c: "INE" for c in INE}

# 复盘模拟与历史程序回放共用的止盈/止损基础参数（11-02 夜定；未列品种用 SIM_TP / SIM_SL）
SIM_VALID, SIM_TP, SIM_SL, SIM_DELAY = 5, 5, 10, 10
SIM_TPSL = {"ag": (8, 8), "cu": (6, 6), "sc": (6, 10), "fu": (6, 20), "bu": (6, 20), "lu": (6, 20),
            **{p: (4, 4) for p in ("al", "pb", "zn", "hc", "rb", "ao", "ru", "br", "nr")}, "nr-ru": (6, 10)}

RATIO_BINS = [(0.7, "0.7‰ 以下"), (1.5, "0.7–1.5‰"), (math.inf, "1.5‰ 以上")]


def full_symbol(contract: str) -> str:
    """ag2612 → SHFE.ag2612；sc2701 → INE.sc2701；已带交易所前缀的原样返回。"""
    if "." in contract:
        return contract
    code = product_of(contract)
    return ("INE." if code in INE else "SHFE.") + contract


def combo_product(combo: str) -> str:
    """sc2702-sc2701 → sc；nr2612-ru2701 → nr-ru。"""
    p = [product_of(c) for c in combo.split("-")]
    return p[0] if len(p) < 2 or p[0] == p[1] else "-".join(p)


def month_no(symbol: str) -> int:
    """SHFE.ag2612 → 2026×12+12，用来算腿1比腿2晚几个月。郑商所三位年月按 202X 年算。"""
    d = re.search(r"(\d{3,4})$", symbol).group(1)
    y, m = (int(d[:2]), int(d[2:])) if len(d) == 4 else (20 + int(d[0]), int(d[1:]))
    return (2000 + y) * 12 + m


def offset_of(s1: str, s2: str) -> int:
    """腿1 比腿2（主力）晚几个月：ag2611 对 ag2612 是 -1。"""
    return month_no(s1) - month_no(s2)

def session_of(open_ts) -> str:
    return "夜盘" if open_ts.hour >= 20 else "日盘"

def needle_truth(dev, first, gate) -> str:
    """dev = 针比昨收价差偏几档，first = 首笔真实成交比昨收价差偏几档，gate = 这个品种的门槛（档）。
    真 = 首笔开在针的位置（离针 1 档以内，或比针走得还远）；半真 = 首笔偏出门槛、但比针小；
    假 = 首笔在门槛以内（几乎没动）；反向 = 首笔往针的反方向偏出门槛；没针 = 针本身没偏出门槛，不评。"""
    if gate is None or dev is None or first is None:
        return ""
    d, m = (int(math.copysign(math.floor(abs(x) + 0.5), x)) for x in (dev, first))  # 首笔是半秒成交均价，四舍五入到整档
    if abs(d) < gate:
        return "没针"
    m = m if d > 0 else -m
    if m >= abs(d) - 1:
        return "真"
    if m >= gate:
        return "半真"
    return "反向" if m <= -gate else "假"

def read_csv(f: Path):
    if not f.exists():
        return None
    return pd.read_csv(f, encoding="utf-8-sig")

def read_ticks(f: Path):
    df = read_csv(f)
    if df is None or not len(df):
        return None
    df["时间"] = pd.to_datetime(df["时间"])
    return df.set_index("时间").sort_index()

def auction_snapshot(leg, open_ts):
    """竞价窗口的成交合计与最新盘口；仅更新盘口的末张不会抹掉此前成交。"""
    if leg is None:
        return None
    o = pd.Timestamp(open_ts)
    w = leg[(leg.index >= o - pd.Timedelta(seconds=60)) & (leg.index < o)].sort_index()
    if w.empty:
        return None
    r = w.iloc[-1].copy()
    traded = w[w["成交手数"] > 0]
    r["最新价"] = traded["最新价"].iloc[-1] if len(traded) else float("nan")
    r["成交手数"] = w["成交手数"].clip(lower=0).sum(min_count=1)
    # 缺了任何一张持仓增量时，不能把已知部分当成完整竞价持仓变化。
    r["持仓变化"] = w["持仓变化"].sum(min_count=len(w)) if "持仓变化" in w else float("nan")
    return r

def small(n: int) -> str:
    return "没有样本" if not n else "样本太少，只是线索" if n < 10 else ("样本不多，证据弱" if n < 20 else "")

def load_closes(folder: Path, fc) -> dict:
    """{合约: {收盘价, 收盘时间, 到期日}}：收盘价.csv（开盘tick.py 存的），没有就用预估.csv 里记的。"""
    out = {}
    df = read_csv(folder / "收盘价.csv")
    if df is not None:
        for _, r in df.iterrows():
            out[r["合约"]] = {"收盘价": num(r["收盘价"]), "收盘时间": r.get("收盘时间"), "到期日": r.get("到期日"),
                              "最小变动价位": num(r.get("最小变动价位"))}
    if fc is not None:
        for _, r in fc.iterrows():
            for leg in ("腿1", "腿2"):
                out.setdefault(r[leg], {"收盘价": num(r[f"{leg}昨收"]), "收盘时间": r.get("收盘时间"),
                                        "到期日": r.get(f"{leg}到期日")})
    return out


def keep_old_setattr(name: str, *sources: str) -> None:
    """11-29 结构整理的兼容层：旧研究脚本爱写 `竞价判断.SEED = …`、`成交复盘.PAIRS = …` 这种「从外面改常量」。
    这些名字现在定义在纯模块（竞价规则、成交账本……），入口脚本里只是重导出的别名，直接改别名不会影响纯模块里的函数。
    这里把入口模块换成一个会转发的子类：只对本模块 `from 来源 import` 进来的名字，改它时同时改来源模块，行为和合并前一样。
    线上代码不这样改常量，所以不影响线上。"""
    import ast
    import sys
    import types
    mod = sys.modules[name]
    srcs = tuple(sources)
    tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8-sig"))
    moved = {}
    for n in tree.body:
        if isinstance(n, ast.ImportFrom) and n.module in srcs and n.level == 0:
            for a in n.names:
                if a.name != "*":
                    moved[a.asname or a.name] = (n.module, a.name)

    class _KeepOldSetattr(types.ModuleType):
        def __setattr__(self, key, value):
            if key in moved:
                src, real = moved[key]
                setattr(sys.modules[src], real, value)
            super().__setattr__(key, value)

    mod.__class__ = _KeepOldSetattr
