"""老陆复盘：给老陆看的每日复盘网页，只放益达的两个号（11-16 他定的）。

  账号C = 超十跳版（老陆的号，11-16 交易日起开盘第一分钟超 10 跳挂价）
  账号D = 益达原版（益达新开、程序不改的对照号）

用法（原版 Python，在 开盘tick 里）：
  python 老陆复盘.py 2026-11-16
先照 order-review 把两个号的委托单、成交记录放进 成交/委托记录/超十跳版/、益达原版/，并跑完 委托复盘.py 那一天。
结果：成交/老陆复盘/2026-11-16_老陆复盘.html —— 一个文件、不连网、不引用别的文件，可以直接发给老陆双击打开。
页面里不出现账号 A、B（盛立）的任何东西，也不写本机路径。

内容（数字全是脚本算的）：
  1. 开盘挂单（委托复盘）：这天两个号每组的开仓价差比挂价差好几档、腿2 少成；
  2. 开盘成交 / 盘中开仓 / 盈亏汇总：照 成交复盘.py 同一套算法（配对、价差账本、按价差算盈亏）；
  3. 累计对比：C、D 从 11-16 起每天一行 + 合计（到达点 a、正滑 w、开盘那一秒进单、正滑档）。
超 10 跳只在 21:00、9:00 开盘第一分钟，其余时间两个号程序一样。
"""
import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import 成交复盘 as cf  # noqa: E402  配对、账本、分钟线、网页样式都用它的
import 色块对账 as sk  # noqa: E402  益达号的成交配对（sync_laolu）用它的
import pandas as pd  # noqa: E402

from 报表格式 import Raw, esc, fmt, num, page, table  # noqa: E402

ACCTS = {"超十跳版": "C", "益达原版": "D"}  # 号 → 页面上的名字
START = "2026-11-16"  # 超十跳版从这天起
OUT = cf.TRADE_ROOT / "老陆复盘"
ORDERS = cf.TRADE_ROOT / "委托记录"


def label(text: str) -> str:
    """把文字里的号名换成 C、D。"""
    for w, a in ACCTS.items():
        text = text.replace(f"账号{w}", f"账号{a}").replace(w, f"账号{a}")
    return text


def med(s: pd.Series):
    s = pd.to_numeric(s, errors="coerce").dropna()
    return (None, 0) if s.empty else (float(s.median()), len(s))


def med_cell(s: pd.Series, nd=2) -> str:
    m, n = med(s)
    return "" if m is None else f"{fmt(m, nd)}（{n} 单）"


# ---------- 委托复盘那部分 ----------

def order_sections(day: str) -> str:
    fo, fg = ORDERS / "开盘委托.csv", ORDERS / "开盘组合.csv"
    if not fo.exists() or not fg.exists():
        return "<p>还没跑委托复盘，这一节空着。</p>"
    o = pd.read_csv(fo, encoding="utf-8-sig", dtype=str)
    g = pd.read_csv(fg, encoding="utf-8-sig", dtype=str)
    o = o[o["谁"].isin(ACCTS) & (o["日期"] >= START)].copy()
    g = g[g["谁"].isin(ACCTS) & (g["日期"] >= START)].copy()
    o["号"] = o["谁"].map(ACCTS)
    g["号"] = g["谁"].map(ACCTS)
    for c in ["报单手数", "开盘秒成交手数"]:
        o[c] = pd.to_numeric(o[c], errors="coerce")

    # 这天：按组合
    gd = g[g["日期"] == day].sort_values(["开盘", "组合", "号"])
    rows = []
    for _, r in gd.iterrows():
        slip = num(r["正滑档"])
        rows.append([r["开盘"][5:], r["组合"], Raw(f"<b>{r['号']}</b>"), r["判"] if isinstance(r["判"], str) else "",
                     r["重仓标记"] if isinstance(r["重仓标记"], str) else "", r["买卖价差"], r["开盘单数"],
                     fmt(num(r["挂价差(首单)"]), 4), fmt(num(r["腿1 5秒成交手数"]), 0), fmt(num(r["腿2 5秒成交手数"]), 0),
                     fmt(num(r["开仓价差"]), 4),
                     "" if slip is None else Raw(f'<span class="{"up" if slip > 0 else "down" if slip < 0 else ""}">{slip:+.1f}</span>'),
                     fmt(num(r["腿2少成"]), 0) if num(r["腿2少成"]) else "",
                     "配不清" if r.get("腿2共用") == "配不清" else ""])
    today = (table(["开盘", "组合", "号", "判", "重仓标记", "买卖价差", "开盘单数", "挂价差(首单)", "腿1 5秒成交", "腿2 5秒成交",
                    "开仓价差", "正滑档", "腿2少成", "备注"], rows) if rows else "<p>这天两个号都没有开盘单。</p>")

    # 这天 + 累计：按号
    def stat_rows(sub_o, sub_g, name):
        out = []
        for w, a in ACCTS.items():
            so, sg = sub_o[sub_o["谁"] == w], sub_g[sub_g["谁"] == w]
            if so.empty and sg.empty:
                continue
            lots, filled = so["报单手数"].sum(), so["开盘秒成交手数"].sum()
            out.append([name, Raw(f"<b>{a}</b>"), len(so), int((so["开盘秒成交手数"] > 0).sum()),
                        f"{filled / lots:.0%}" if lots else "", med_cell(so["到达点a"]), med_cell(so["正滑w"]),
                        med_cell(sg["正滑档"], 1), fmt(pd.to_numeric(sg["正滑档"], errors="coerce").mean(), 1),
                        fmt(pd.to_numeric(sg["腿2少成"], errors="coerce").sum(), 0)])
        return out

    rows = stat_rows(o[o["日期"] == day], g[g["日期"] == day], day)
    for d in sorted(o["日期"].unique()):
        if d != day:
            rows += stat_rows(o[o["日期"] == d], g[g["日期"] == d], d)
    rows.sort(key=lambda r: (r[0], str(r[1])))
    rows += stat_rows(o, g, f"累计（{o['日期'].nunique()} 天）")
    stats = table(["日期", "号", "开盘单", "开盘那一秒有成交", "进单率（手）", "到达点 a 中位", "正滑 w 中位",
                   "正滑档 中位", "正滑档 平均", "腿2少成手数"], rows)
    return ("<h2>开盘挂单：这天每组拿到多少正滑</h2>" + today
            + "<p class='note'>正滑档 = 两腿开盘 5 秒内的开仓价差比挂的价差好几档（正的是额外赚的）；腿2少成 = 腿1 成了、腿2 5 秒内没跟上的手数。"
              "配不清 = 腿2 同时配了别的组、分不出手数，开仓价差空着。○ 没针、？ 不判断、✅ 真针、▲ 半真、❌ 假针。</p>"
            + "<h2>C、D 对比（每天一行，最后是累计）</h2>" + stats
            + "<p class='note'>开盘单 = 开盘 0–2 秒报的开仓单（只算腿1）。进单率 = 开盘那一秒成交手数 ÷ 报单手数。"
              "到达点 a =（开盘那一秒成交均价 − 腿1 竞价价）÷（开盘头半秒末盘口中间价 − 腿1 竞价价），越小说明单子到得越早，回放假设 0.55–0.85；"
              "正滑 w =（开盘那一秒成交均价 − 报单价）÷（头半秒成交均价 − 报单价），w ≥ 0.5 赚、w = 0 不赚。"
              "两个号挂的价一样，超 10 只在开盘第一分钟、改的是追腿2 的价，所以主要看正滑档和腿2少成。样本少只当线索。</p>")


# ---------- 成交那部分（照 成交复盘.py） ----------

def trade_sections(day: str) -> str:
    sk.sync_laolu()
    have = [w for w in ACCTS if (cf.PAIRS / f"{day}_账号{w}_配对.json").exists()]
    if not have:
        return "<p>这天没有两个号的成交记录。</p>"
    results = {w: json.loads((cf.PAIRS / f"{day}_账号{w}_配对.json").read_text(encoding="utf-8")) for w in have}
    all_opens = [o for w, res in results.items() for o in cf.opens(res, day, w)]
    books = {}
    for w, res in results.items():
        before, first = cf.book_before(day, w)
        after, closed = cf.roll(before, res, day)
        books[w] = dict(before=before, after=after, closed=closed, first=first or day)
    need = {c for o in all_opens if not o["开盘"] for c in o["组合"].split("-")}
    held = {c for b in books.values() for x in b["before"] + b["after"] + b["closed"] for c in x["组合"].split("-")}
    k, marks, prev, calendar = cf.fetch_market(need, held, day)
    cache = {}
    for o in all_opens:
        if not o["开盘"]:
            a1, a2 = o["组合"].split("-")
            if o["组合"] not in cache:
                cache[o["组合"]] = cf.spread_minutes(k[a1], k[a2], calendar)
            o["判断结果"] = cf.judge(o, cache[o["组合"]], day)
    for o in all_opens:
        o["号"] = ACCTS[o["号"]]
    op = [o for o in all_opens if o["开盘"]]
    intra = [o for o in all_opens if not o["开盘"]]

    accs = {w: cf.account_day(w, res, books[w], marks, day, prev) for w, res in results.items()}
    relabel = lambda rows: [[ACCTS.get(r[0], r[0])] + r[1:] for r in rows]
    combos = relabel([r for a in accs.values() for r in a["combos"]])
    hold = relabel([r for a in accs.values() for r in a["hold"]])
    days = [[Raw(f"<b>{ACCTS[w]}</b>"), Raw(f"<b>{cf.money(x['today'])}</b>"), cf.money(x["float"]), fmt(x["fee"]),
             cf.money(x["per_trade"])] for w, x in accs.items()]
    old = {"C": "超 10 开始（11-16）以前、老陆旧版时开的", "D": "11-16 以前开的（那以前的记录没有）"}
    notes = []
    for a in accs.values():
        for n in a["notes"]:
            n = label(n)
            notes.append(n.replace(f"账本开始（{START}）以前开的", old["C" if n.startswith("账号C") else "D"]))
    notes += [f"⚠ 账号{ACCTS[w]}：{len(res['异常'])} 条成交没配上，钱没算进来。" for w, res in results.items() if res["异常"]]

    opening = cf.opening_section(op).replace("没取 tick（不在合约.txt）", "没取 tick（不在看板上）")
    return (f"<h2>开盘成交（开盘后 {cf.OPEN_SECONDS} 秒内开的仓）</h2>" + opening
            + "<p class='note'>昨收价差、针、第一次真实成交、5 秒、第一分钟来自开盘 tick。"
              "「比第一次真实成交好」：空开开得比它高、多开开得比它低为正，单位是价差的点。</p>"
            + "<h2>盘中开仓：方向合不合理</h2>" + cf.intraday_section(intra)
            + f"<p class='note'>合理价差 = 最近 {cf.RECENT_DAYS} 个交易日（不含今天）两腿都有成交的分钟价差中位数；常见区间 = 中间八成。"
              "分位 = 最近 5 天里比开仓价差低的分钟占几成。空开 ≥70% 合理、50–70% 偏中间、&lt;50% 不合理；多开反过来。只是统计对照。</p>"
            + "<h2>盈亏汇总</h2><h3>今天大约赚亏</h3>"
            + table(["号", "今天大约赚亏（元）", "手上持仓的浮动盈亏（从开仓算）", "今天手续费", "参考：逐笔整列 − 手续费"], days)
            + f"<p class='note'>今天大约赚亏 = 今天平掉的和手上拿着的价差组合，从昨天（{prev or '无'}）结算价差到今天结算价差"
              "（今天开的从开仓价差算起）的变化 × 乘数，再减今天全部手续费，应该和快期盯市差不多。</p>"
            + "<h3>平掉的组合（按价差算）</h3>"
            + table(["号", "组合", "平掉的手数", "价差盈亏", "手续费", "净盈亏（元）", "参考：逐笔", "备注"], combos)
            + "<p class='note'>价差盈亏 = (平仓价差 − 开仓价差) × 手数 × 乘数，空开反过来。以前开、今天平的仓，开仓价差从价差账本里找。</p>"
            + "<h3>收盘后手上的价差组合</h3>"
            + (table(["号", "组合", "方向", "手", "开仓日", "开在", "今天结算价差", "浮动盈亏（从开仓算）"], hold) if hold else "<p>都平了。</p>")
            + "".join(f"<p class='note'>{esc(n)}</p>" for n in notes))


def main():
    if len(sys.argv) != 2:
        sys.exit("用法：python 老陆复盘.py 2026-11-16")
    day = sys.argv[1]
    body = (f"<h1>老陆复盘 {day}</h1>"
            f"<p class='meta'>交易日 {day}（{cf.night_date(day)} 晚上夜盘到 {day} 15:00）。生成于 {datetime.now():%Y-%m-%d %H:%M}。</p>"
            "<p class='note'><b>账号C = 超 10 跳</b>（开盘第一分钟追腿2 超 10 跳挂价），<b>账号D = 原版</b>（程序不改，对照）。"
            "超 10 只在 21:00、9:00 开盘第一分钟，其余时间两个号一样。价差 = 腿1 − 腿2；空开 = 卖腿1、买腿2，等价差往下；多开反过来。数字都是脚本算的。</p>"
            + order_sections(day) + trade_sections(day))
    OUT.mkdir(parents=True, exist_ok=True)
    f = OUT / f"{day}_老陆复盘.html"
    html = page(f"老陆复盘 {day}", body)
    for bad in ("账号A", "账号B", "盛立", "C:\\", "Desktop"):
        if bad in html:
            sys.exit(f"页面里出现了「{bad}」，没写出去，先查")
    f.write_text(html, encoding="utf-8")
    print(f"网页：{f}")


if __name__ == "__main__":
    main()
