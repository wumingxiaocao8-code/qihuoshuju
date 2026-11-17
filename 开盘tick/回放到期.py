"""到期规则（2026-11-15 抽出来，给 引擎.load 和各汇总脚本共用）。

11-06 他定的（见 测试/2026-11-06_同向针腿2/run.py drop_expiry、AI笔记 leg2-fast-signal）：
  - sc、fu、lu：最后交易日 = 交割月前一个月的最后一个交易日；个人户只能打到最后交易日往前数 BACK 个交易日（sc 8、fu 5、lu 8）。
  - 其余品种：交割月整月不算，只算到交割月前一个月最后一个交易日。
  - 两条腿只要有一条过了这一天，这次开盘 × 组合就不算。夜盘算下一个交易日。
交易日历用 开盘tick/主力表._days()（上期所每日行情缓存，2023-10 起），之后的日子用工作日补。
"""
import sys
from functools import lru_cache
from pathlib import Path

import 开盘基础  # 使用项目运行环境；不读取行情
import numpy as np
import pandas as pd

TICK = Path(__file__).resolve().parent
if str(TICK) not in sys.path:
    sys.path.insert(0, str(TICK))

EARLY = ("sc", "fu", "lu")
BACK = {"sc": 8, "fu": 5, "lu": 8}


@lru_cache(maxsize=1)
def calendar() -> pd.DatetimeIndex:
    import 主力表
    cal = pd.DatetimeIndex(sorted(pd.to_datetime(d) for d in 主力表._days()))
    if cal.empty:
        raise ValueError("缺少交易日日历，先准备上期所每日行情缓存")
    return cal.append(pd.bdate_range(cal[-1] + pd.Timedelta(days=1), periods=250))


def _cutoff(prod: str, code: str) -> pd.Timestamp:
    cal = calendar()
    y, m = divmod(int(str(code)[-4:]), 100)
    first = pd.Timestamp(2000 + y, m, 1)
    ltd = cal[cal.searchsorted(first, side="left") - 1]  # 交割月前一个月最后一个交易日
    if prod in EARLY:
        return cal[cal.searchsorted(ltd, side="left") - BACK[prod]]
    return ltd


def trade_day(opens) -> np.ndarray:
    """开盘时间 → 交易日（夜盘算日历里下一个交易日）。"""
    cal = calendar()
    o = pd.to_datetime(pd.Series(opens).reset_index(drop=True))
    day = o.dt.normalize()
    pos = np.where(o.dt.hour >= 20, cal.searchsorted(day.values, side="right"), cal.searchsorted(day.values, side="left"))
    return cal[np.minimum(pos, len(cal) - 1)].values


def expired(prod: str, opens, legs1, legs2) -> np.ndarray:
    """True = 这次开盘至少一条腿已过个人户最后能打的那天（要排掉）。prod 是品种代码（nr-ru 这类跨品种按各腿自己的品种）。"""
    td = trade_day(opens)
    legs1, legs2 = list(legs1), list(legs2)
    cut = {}
    for c in set(legs1) | set(legs2):
        p = "".join(ch for ch in str(c) if ch.isalpha()).lower()
        cut[c] = _cutoff(p, c)
    c1 = np.array([cut[c] for c in legs1], dtype="datetime64[ns]")
    c2 = np.array([cut[c] for c in legs2], dtype="datetime64[ns]")
    return (td > c1) | (td > c2)


def mark(df: pd.DataFrame) -> pd.Series:
    """df 要有 开盘、组合（腿1-腿2）两列，返回同索引的 bool：True = 要排掉。"""
    legs = df["组合"].str.split("-", n=1, expand=True)
    return pd.Series(expired("", df["开盘"], legs[0], legs[1]), index=df.index)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    # 自检：报道里 2608 合约自然人最后交易日 8-10，FU2609 8-24，SC2609 8-19（东方财富 2026-07-31）
    for p, c, want in (("fu", "fu2609", "2026-08-24"), ("sc", "sc2609", "2026-08-19"), ("bu", "bu2608", "2026-07-31"),
                       ("fu", "fu2608", None), ("sc", "sc2608", None)):
        print(p, c, _cutoff(p, c).date(), "报道" if want else "", want or "")
