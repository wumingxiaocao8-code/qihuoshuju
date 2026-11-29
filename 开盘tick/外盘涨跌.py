"""外盘涨跌：国内休市这段时间，对应的外盘涨跌了多少（%）。

单独运行（在本文件夹里）：python 外盘涨跌.py      把最近 5 个交易日里还没存的开盘都补上
                          python 外盘涨跌.py --存胶    只把新加坡 20 号胶的分钟线攒进本地（任务计划 16:30）
公共数据源与计算函数已归口到 外盘数据.py，本文件保留重导出兼容旧脚本。
"""
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from 报表格式 import read_rows, write_rows  # noqa: E402
from 外盘数据 import (  # noqa: E402,F401
    BACKUP, BACKUP_NOTE, HEAD, MONTH_CODES, RAW_HEAD, SESSION_REF, SESSION_REF_BACKUP,
    SINA_REFERER, TF_CACHE, TF_CACHE_DAYS, TF_CACHE_HEAD, TF_MARKET, TF_MISSING_NOTE,
    UA, VARIETIES, WAYS, YAHOO_FIRST_MONTH, NetError,
    backup_market, close_time, compute, fetch, get_json, get_text, main_contract,
    merge_tf_cache, minute_bars, openings, price_at, search_eastmoney, sina_bars,
    start_missing, yahoo_bars, yahoo_chart, yahoo_contract,
)
__import__("开盘基础").keep_old_setattr(__name__, '外盘数据')  # 旧脚本 `外盘涨跌.常量 = …` 照旧生效（11-29 兼容层，见 开盘基础.keep_old_setattr）


def run(out: Path = HERE / "数据") -> None:
    """把最近 5 个交易日里还没存（或存得不全）的开盘都算一遍。出错只打印，不抛出，免得影响开盘 tick。"""
    try:
        em_ok = True  # 东方财富一次连不上，这一轮剩下的就直接用备用源，不再一个个等它断开
        try:
            _, ref = minute_bars(SESSION_REF)
        except Exception as e:
            print(f"东方财富没连上（{e}），改用备用源")
            em_ok, ref = False, sina_bars(SESSION_REF_BACKUP, domestic=True)
        markets = {}
        for spec in dict.fromkeys(v[3] for v in VARIETIES.values()):
            label = VARIETIES[next(k for k, v in VARIETIES.items() if v[3] == spec)][2]
            err = "东方财富没连上"
            if em_ok:
                try:
                    secid = main_contract(spec)
                    name, bars = minute_bars(secid)
                    month = re.search(r"\d{4}$", name)
                    markets[spec] = (f"东方财富 {secid}", label + (month.group() if month else ""), bars,
                                     [x[0] for x in bars], "")
                    continue
                except Exception as e:
                    err = f"东方财富 {type(e).__name__} {e}"
                    em_ok = not isinstance(e, NetError)
                finally:
                    time.sleep(0.5)
            try:
                markets[spec] = backup_market(spec, label)
                print(f"外盘 {spec}：{err}，用了 {markets[spec][0]}")
            except Exception as e:
                markets[spec] = f"{err}；备用源 {type(e).__name__} {e}"
                print(f"外盘 {spec} 没取到：{markets[spec]}")
        saved = 0
        for o, last in openings(ref):
            rows, raw = compute(o, last, markets)
            n = sum("涨跌幅%" in r for r in rows)
            n_backup = sum(not r.get("数据源", "东方财富").startswith("东方财富") for r in rows)
            folder = out / f"{o:%Y-%m-%d_%H%M}"
            f = folder / "外盘涨跌.csv"
            if f.exists():
                old = read_rows(f)
                old_n = sum(bool(r.get("涨跌幅%")) for r in old)
                old_backup = sum(not (r.get("数据源") or "东方财富").startswith("东方财富") for r in old)
                if old_n > n or (old_n == n and old_backup <= n_backup):
                    continue
            write_rows(f, HEAD, rows)
            g = folder / "外盘分钟线.csv"
            old_raw = read_rows(g) if g.exists() else []
            if len(old_raw) < len(raw) or {r.get("数据源") for r in old_raw} != {x[1] for x in raw}:
                write_rows(g, RAW_HEAD, raw)
            saved += 1
            print(f"外盘 {o:%m-%d %H:%M} 开盘：已存（{len(rows)} 个品种，{n} 个有涨跌幅）")
        if not saved:
            print("外盘：最近 5 个交易日的开盘都已存过")
    except Exception as e:
        print(f"外盘涨跌出错：{type(e).__name__} {e}")


def save_tf() -> None:
    """只把新加坡胶的分钟线攒进本地（任务计划「新加坡胶快照」16:30，赶在东方财富隐掉当天数据之前）。"""
    try:
        secid = main_contract("104.TF*")
        _, bars = minute_bars(secid)
        print(f"新加坡胶 {secid}：本地现在到 {bars[-1][0]:%m-%d %H:%M}，共 {len(bars)} 根")
    except Exception as e:
        print(f"新加坡胶快照出错：{type(e).__name__} {e}")


if __name__ == "__main__":
    save_tf() if "--存胶" in sys.argv else run()
