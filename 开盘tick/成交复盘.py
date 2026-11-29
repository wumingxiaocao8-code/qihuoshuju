"""实盘成交每日复盘命令行入口（调用 成交账本.py 并在末尾顺带触发 色块对账.py）。"""
import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from 报表格式 import Raw, esc, fmt, num, page, table  # noqa: E402,F401
from 成交账本 import (  # noqa: E402,F401  公共配对、账本、分钟价差实现（重导出兼容旧脚本与单测）
    AFTER_MIN, CROSS, EARLIER_DAYS, EPS, EXCHANGE, LIST_FILE, MIN_MINUTES, MULT,
    OPEN_SECONDS, ORDERS, PAGES, PAIRS, RECENT_DAYS, REC_FILE, SKILL, TRADES, TRADE_ROOT, YIDA,
    _order, account_day, add, assign_legs, book_before, day_from_name, fetch_market,
    full_time, import_files, intraday_section, judge, leg2_map, list_pairs,
    load_skill, minute_calendar, money, mult, net, night_date, normalize, opens,
    opening_section, pair, pair_norm, pct_rank, prod, roll, sign, spread_at, spread_minutes,
    spread_pnl, summary_section, symbol, sync_laolu, unalias, verdict_cell,
)
__import__("开盘基础").keep_old_setattr(__name__, '成交账本')  # 旧脚本 `成交复盘.常量 = …` 照旧生效（11-29 兼容层，见 开盘基础.keep_old_setattr）


def write_page(day: str, results: dict, all_opens: list[dict], books: dict, marks: dict, prev: str | None) -> Path:
    op = [o for o in all_opens if o["开盘"]]
    intra = [o for o in all_opens if not o["开盘"]]
    body = [f"<h1>成交复盘 {day}</h1>",
            f"<p class='meta'>交易日 {day}（{night_date(day)} 晚上夜盘到 {day} 15:00），"
            f"账号 {'、'.join(results)}。生成于 {datetime.now():%Y-%m-%d %H:%M}。配对明细在 成交/配对明细/。</p>",
            "<p class='note'>价差 = 腿1 − 腿2。空开 = 卖腿1、买腿2，等价差往下；多开 = 买腿1、卖腿2，等价差往上。</p>",
            f"<h2>开盘（开盘后 {OPEN_SECONDS} 秒内开的仓）</h2>", opening_section(op),
            "<p class='note'>昨收价差、针、第一次真实成交、5 秒、第一分钟来自 tick 复盘（复盘数据/开盘复盘.csv）。"
            "「比第一次真实成交好」：空开开得比它高、多开开得比它低为正，单位是价差的点。</p>",
            "<h2>盘中开仓：方向合不合理</h2>", intraday_section(intra),
            f"<p class='note'>合理价差 = 最近 {RECENT_DAYS} 个交易日（不含今天）两腿都有成交的分钟价差的中位数；常见区间 = 中间八成。"
            "分位 = 最近 5 天里比开仓价差低的分钟占几成。空开 ≥70% 合理、50–70% 偏中间、&lt;50% 不合理；多开反过来。"
            "趋势：最近 5 天中位比之前挪动超过常见区间宽度的一半；逆着走时「偏高 / 偏低」可能只是新的正常。"
            "顺着走：价差在往下走时空开（往上走时多开），赌它接着走，这时看的是趋势，位置偏中间也说得通。"
            "当天开仓前、开仓后也是中间八成。只是统计对照，不是买卖建议。</p>",
            "<h2>盈亏汇总</h2>", summary_section(results, books, marks, day, prev),
            "<p class='note'>盈亏按价差算（上面「净盈亏」也是）：交易所按单个合约记账，不知道哪两条腿是一组，逐笔、盯市单看都可能把别的组合的盈亏算进来。"
            "乘数：" + "、".join(f"{k} {v}" for k, v in MULT.items()) + "。按先开先平配对（trade-data-analysis 的配对脚本）。手续费用文件里记的；"
            + ("先后按成交编号（编号小的先成交）。</p>"
               if all("成交编号" in r["数据概况"]["成交顺序"] for r in results.values())
               else "有的导出没有成交编号，同一秒的先后按文件顺序。</p>")]
    PAGES.mkdir(parents=True, exist_ok=True)
    f = PAGES / f"{day}_复盘.html"
    f.write_text(page(f"成交复盘 {day}", "".join(body)), encoding="utf-8")
    return f


def main():
    ap = argparse.ArgumentParser(description="成交复盘")
    ap.add_argument("args", nargs="+", help="交易日（2026-10-22），或导出的成交文件")
    ap.add_argument("--leg2", default="", help="临时指定腿2，覆盖合约.txt：au=au2612,br=br2612")
    a = ap.parse_args()
    if len(a.args) == 1 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", a.args[0]):
        day = a.args[0]
    else:
        day = import_files(a.args)
    accts = sorted(p.stem.split("_账号")[1] for p in TRADES.glob(f"{day}_账号*.csv"))
    if not accts:
        sys.exit(f"成交/原始记录/ 里没有 {day} 的文件")
    skill, leg2 = load_skill(), leg2_map()
    leg2.update(dict(x.split("=", 1) for x in a.leg2.replace("，", ",").split(",") if "=" in x))
    results = {acct: pair(day, acct, skill, leg2) for acct in accts}
    all_opens = [o for acct, res in results.items() for o in opens(res, day, acct)]
    books = {}
    for acct, res in results.items():
        before, first = book_before(day, acct)
        after, closed = roll(before, res, day)
        books[acct] = dict(before=before, after=after, closed=closed, first=first or day)
        (PAIRS / f"{day}_账号{acct}_账本.json").write_text(json.dumps(after, ensure_ascii=False, indent=1), encoding="utf-8")
    need = {c for o in all_opens if not o["开盘"] for c in o["组合"].split("-")}
    held = {c for b in books.values() for x in b["before"] + b["after"] + b["closed"] for c in x["组合"].split("-")}
    k, marks, prev, calendar = fetch_market(need, held, day)
    if need:
        cache = {}
        for o in all_opens:
            if not o["开盘"]:
                a1, a2 = o["组合"].split("-")
                if o["组合"] not in cache:
                    cache[o["组合"]] = spread_minutes(k[a1], k[a2], calendar)
                o["判断结果"] = judge(o, cache[o["组合"]], day)
    f = write_page(day, results, all_opens, books, marks, prev)
    for acct, res in results.items():
        print(f"账号{acct}：配对 {len(res['交易明细'])} 笔、没平 {len(res['未平仓组合'])} 笔、没配上 {len(res['异常'])} 条")
    print(f"网页：{f}")
    try:
        subprocess.run([sys.executable, str(HERE / "色块对账.py")], check=True, timeout=300,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:  # noqa: BLE001
        print(f"色块对账没更新（不影响成交复盘）：{e!r}")


if __name__ == "__main__":
    main()
