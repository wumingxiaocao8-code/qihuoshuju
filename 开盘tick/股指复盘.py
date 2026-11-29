"""股指（中金所 IF IC IM）委托单 + 成交单复盘。

用法（原版 Python，在 开盘tick 文件夹里）：
  python 股指复盘.py 所有委托单_261116.csv [成交记录_261116.csv] [--日期 2026-11-16] [--主力 IF=IF2612,IC=IC2612]

做什么（11-17 定的口径，见 AI笔记/stock-index-orders-1116.md）：
- 腿2 一定是主力（他说的），主力 = 前一交易日成交量最大，从 数据/套利盘口/ 的股指录制、补录文件里取；取不到用 --主力 指定。
- 用委托单配对：主力每一串追单（撤了重挂算一串）配给它前面最近的、方向相反、同开平的次主力成交。
  配不上主力的次主力（如 11-16 IF2706 与 IF2703）单列「疑似单腿」：多半是单腿了、后来手动平的（11-17 他说的）。
- 平仓（拆昨天的仓）和昨收价差比：昨收 = 前一交易日 14:59:30–15:00 成交均价（补录文件有成交额算精确，
  录制文件没成交额，用成交量加权最新价近似）。比昨收多拿 = 卖价差 −昨收 / 昨收 − 买价差。
- 开仓：同组合卖价差、买价差配成一对算锁住几点，剩下的是裸的。
- 腿2 追单：第一张单的价、重挂几次、成交比第一张差几档（股指一档 0.2 点）。
- 手续费、平仓盈亏照抄成交单（平仓盈亏是按昨结算价算的，看不出价差好坏，只作对照）。
结果：成交/股指/复盘/日期.md 和 .html；原始 csv 复制一份到 成交/股指/原始记录/。只读文件，不下单。
"""
import site
site.addsitedir(r"C:/Users/Administrator/.venvs/vault/Lib/site-packages")
import argparse
import html
import re
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
TICKS = HERE / "数据" / "套利盘口"
OUT = HERE.parent / "成交" / "股指"
MULT = {"IF": 300, "IC": 200, "IM": 200}
TICK = 0.2


def read_csv(p: Path) -> pd.DataFrame:
    for enc in ("utf-8-sig", "gbk"):
        try:
            d = pd.read_csv(p, dtype=str, encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    d.columns = [c.strip() for c in d.columns]
    for c in d.columns:
        d[c] = d[c].str.replace("\u3000", "").str.strip()
    return d


def num(s):
    return pd.to_numeric(s.str.replace(",", ""), errors="coerce")


# ---------- 行情：前一交易日的主力和昨收 ----------
def load_ticks(day: date) -> pd.DataFrame:
    """前一交易日（< day 的最近一天）收盘附近的股指 tick：合约、t、最新价、成交量、成交额（可能空）。"""
    parts = []
    for f in sorted(TICKS.glob("股指tick_补录_*.csv")):
        d = pd.read_csv(f, encoding="utf-8-sig", usecols=lambda c: c in ("合约", "行情时间", "最新价", "成交量", "成交额"))
        parts.append(d)
    for f in sorted(TICKS.glob("套利盘口_*_0900_全天.csv")):
        m = re.search(r"(\d{4}-\d{2}-\d{2})", f.name)
        if not m or not (day - timedelta(days=10) <= date.fromisoformat(m.group(1)) < day):
            continue
        for ch in pd.read_csv(f, encoding="utf-8-sig", usecols=["合约", "行情时间", "最新价", "成交量"], chunksize=500_000):
            ch = ch[ch["合约"].astype(str).str.startswith("CFFEX.")]
            if len(ch):
                parts.append(ch)
    if not parts:
        return pd.DataFrame()
    t = pd.concat(parts, ignore_index=True)
    t["t"] = pd.to_datetime(t["行情时间"])
    t = t[t["t"].dt.date < day]
    if t.empty:
        return t
    prev = t["t"].dt.date.max()
    t = t[t["t"].dt.date == prev].copy()
    t["合约"] = t["合约"].str.split(".").str[1]
    if "成交额" not in t:
        t["成交额"] = float("nan")
    return t.sort_values(["合约", "t"]).drop_duplicates(["合约", "t"], keep="last")


def close_info(t: pd.DataFrame):
    """{合约: 昨收30秒均价}, {品种: 主力}, 前一交易日, 说明"""
    if t.empty:
        return {}, {}, None, "没找到前一交易日的股指行情（数据/套利盘口/），昨收价差算不了"
    prev = t["t"].dt.date.iloc[0]
    a, b = pd.Timestamp(f"{prev} 14:59:30"), pd.Timestamp(f"{prev} 15:00:30")
    close, vol, approx = {}, {}, False
    for s, g in t.groupby("合约"):
        vol[s] = g["成交量"].max()
        w = g[(g["t"] >= a) & (g["t"] <= b)]
        base = g[g["t"] < a].tail(1)
        w = pd.concat([base, w])
        dv = w["成交量"].diff().iloc[1:]
        if len(w) < 2 or dv.sum() <= 0:
            continue
        da = w["成交额"].diff().iloc[1:]
        if da.notna().all() and da.sum() > 0:
            close[s] = da.sum() / dv.sum() / MULT[s[:2]]
        else:
            close[s] = (w["最新价"].iloc[1:] * dv).sum() / dv.sum()
            approx = True
    main = {}
    for s, v in vol.items():
        p = s[:2]
        if p not in main or v > vol[main[p]]:
            main[p] = s
    note = f"昨收 = {prev} 14:59:30–15:00 成交均价" + ("（部分合约用成交量加权最新价近似）" if approx else "")
    return close, main, prev, note


# ---------- 委托单 → 成交单位 ----------
def load_orders(p: Path) -> pd.DataFrame:
    w = read_csv(p)
    w["id"] = w["报单编号"].astype("int64")
    w["品种"] = w["合约"].str[:2]
    w["手"] = num(w["成交手数"]).fillna(0).astype(int)
    w["价"] = num(w["报单价格"])
    w["均价"] = num(w["成交均价"])
    w = w[w["品种"].isin(list(MULT))].sort_values("id").reset_index(drop=True)
    return w


def chain_start(w: pd.DataFrame, i: int):
    """追单串：往前找同合约同方向同开平、没成交的单，直到遇到成交过的或隔了 10 秒以上。返回 (串首行, 重挂次数)。"""
    r = w.loc[i]
    same = w[(w["合约"] == r["合约"]) & (w["买卖"] == r["买卖"]) & (w["开平"] == r["开平"]) & (w["id"] < r["id"])]
    sec = pd.to_timedelta(r["报单时间"]).total_seconds()
    first, n, seen_cancel = r, 0, False
    for _, q in same.iloc[::-1].iterrows():
        gap = sec - pd.to_timedelta(q["报单时间"]).total_seconds()
        if q["手"] > 0:
            if not seen_cancel and gap <= 2:  # 同一批一起重挂、各自成交的兄弟单，跳过接着往前找
                continue
            break
        if gap > 10:
            break
        first, n, seen_cancel = q, n + 1, True
        sec = pd.to_timedelta(q["报单时间"]).total_seconds()
    return first, n


def pair(w: pd.DataFrame, main: dict):
    legs1, legs2 = [], []
    for i, r in w[w["手"] > 0].iterrows():
        u = dict(id=r["id"], 合约=r["合约"], 品种=r["品种"], 方向=r["买卖"], 开平=r["开平"], 价=r["均价"],
                 时间=r["最后成交时间"] if isinstance(r["最后成交时间"], str) else r["报单时间"], 报单时间=r["报单时间"])
        if r["合约"] == main.get(r["品种"]):
            first, n = chain_start(w, i)
            u.update(串首id=first["id"], 首单价=first["价"], 重挂=n, 首单时间=first["报单时间"])
            legs2 += [dict(u) for _ in range(r["手"])]
        else:
            legs1 += [dict(u) for _ in range(r["手"])]
    used = [False] * len(legs1)
    pairs = []
    for b in sorted(legs2, key=lambda x: (x["串首id"], x["id"])):
        ok = [k for k, a in enumerate(legs1) if not used[k] and a["品种"] == b["品种"] and a["方向"] != b["方向"] and a["开平"] == b["开平"]]
        before = [k for k in ok if legs1[k]["id"] < b["串首id"]]
        k = max(before, key=lambda k: legs1[k]["id"]) if before else (min(ok, key=lambda k: legs1[k]["id"]) if ok else None)
        if k is None:
            pairs.append((None, b))
            continue
        used[k] = True
        pairs.append((legs1[k], b))
    rest = [a for k, a in enumerate(legs1) if not used[k]]
    # 剩下的次主力：同品种、方向相反、同开平的两两配（主力腿互相抵消）
    cross, left = [], []
    for a in rest:
        m = next((c for c in left if c["品种"] == a["品种"] and c["方向"] != a["方向"] and c["开平"] == a["开平"] and c["合约"] != a["合约"]), None)
        if m:
            left.remove(m)
            cross.append((m, a))
        else:
            left.append(a)
    return pairs, cross, left


def third_friday(yymm: str) -> date:
    y, m = 2000 + int(yymm[:2]), int(yymm[2:])
    d = date(y, m, 15)
    return d + timedelta(days=(4 - d.weekday()) % 7)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("委托")
    ap.add_argument("成交", nargs="?")
    ap.add_argument("--日期")
    ap.add_argument("--主力", default="")
    a = ap.parse_args()
    fw = Path(a.委托)
    if a.日期:
        day = date.fromisoformat(a.日期)
    else:
        m = re.search(r"_(\d{6})", fw.name)
        if not m:
            sys.exit("文件名里找不到日期（如 261116），请加 --日期 2026-11-16")
        day = date(2000 + int(m.group(1)[:2]), int(m.group(1)[2:4]), int(m.group(1)[4:]))
    w = load_orders(fw)
    close, main_, prev, cnote = close_info(load_ticks(day))
    for kv in filter(None, a.主力.split(",")):
        k, v = kv.split("=")
        main_[k.strip().upper()] = v.strip().upper()
    for p in sorted(w["品种"].unique()):
        if p not in main_:
            sys.exit(f"{p} 的主力不知道（没找到前一交易日行情），请加 --主力 {p}=合约")

    pairs, cross, left = pair(w, main_)
    rows = []
    for x, b in pairs:
        if x is None:
            rows.append(dict(类型="只有主力", 开平=b["开平"], 组合=b["合约"], 方向=b["方向"], 价差=None, 腿1时间="", 腿2时间=b["时间"],
                             腿2首单价=b["首单价"], 腿2成交=b["价"], 重挂=b["重挂"], 腿2滑档=None))
            continue
        k = f"{x['合约']}-{b['合约']}"
        sp = round(x["价"] - b["价"], 2)
        sg = 1 if b["方向"] == "买" else -1
        rows.append(dict(类型="腿2主力", 开平=x["开平"], 组合=k, 方向="卖价差" if x["方向"] == "卖" else "买价差", 价差=sp,
                         腿1时间=x["时间"], 腿2时间=b["时间"], 腿1价=x["价"], 腿2首单价=b["首单价"], 腿2成交=b["价"], 重挂=b["重挂"],
                         腿2滑档=round((b["价"] - b["首单价"]) * sg / TICK, 1),
                         腿2晚秒=pd.to_timedelta(b["时间"]).total_seconds() - pd.to_timedelta(x["时间"]).total_seconds()))
    for x, y in cross:
        # x 先成交；x 方向当价差方向
        rows.append(dict(类型="疑似单腿", 开平=x["开平"], 组合=f"{x['合约']}-{y['合约']}", 方向="卖价差" if x["方向"] == "卖" else "买价差",
                         价差=round(x["价"] - y["价"], 2), 腿1时间=x["时间"], 腿2时间=y["时间"], 腿1价=x["价"], 腿2成交=y["价"]))
    df = pd.DataFrame(rows)
    df["乘数"] = df["组合"].str[:2].map(MULT)

    def yc(k):
        s = k.split("-")
        return round(close[s[0]] - close[s[1]], 2) if len(s) == 2 and s[0] in close and s[1] in close else None

    df["昨收价差"] = df["组合"].map(yc)
    sg = df["方向"].map({"卖价差": 1, "买价差": -1})
    df["比昨收多拿"] = ((df["价差"] - df["昨收价差"]) * sg).round(2)
    df["比昨收元"] = (df["比昨收多拿"] * df["乘数"]).round(0)

    L = [f"# 股指复盘 {day}", "", f"- 委托单：{fw.name}（{len(w)} 张，成交 {int((w['手'] > 0).sum())} 张）",
         f"- 主力（前一交易日 {prev} 成交量最大）：" + "、".join(f"{p} {main_[p]}" for p in sorted(main_)), f"- {cnote}"]
    exp = sorted({c[2:] for c in w["合约"].unique()})
    near = [f"{c} 交割 {third_friday(c):%m-%d}" for c in exp if 0 <= (third_friday(c) - day).days <= 10]
    if near:
        L.append("- 临近交割：" + "、".join(near) + "（他们一般最后两天不做）")
    if len(left):
        L.append(f"- ⚠ 有 {len(left)} 手次主力没配上：" + "、".join(f"{u['时间']} {u['合约']} {u['方向']}{u['开平']} {u['价']}" for u in left))
    if a.成交:
        fc = Path(a.成交)
        c = read_csv(fc)
        for col in ("手续费", "平仓盈亏", "成交手数"):
            c[col] = num(c[col])
        L.append(f"- 成交单：{fc.name}，开仓 {int(c.loc[c['开平'] == '开仓', '成交手数'].sum())} 手、平仓 {int(c.loc[c['开平'] != '开仓', '成交手数'].sum())} 手；"
                 f"手续费 {c['手续费'].sum():.2f} 元；平仓盈亏（按昨结算价，只作对照）{c['平仓盈亏'].sum():,.0f} 元")

    def table(d: pd.DataFrame) -> list:
        d = d.astype(object).where(d.notna(), "")
        out = ["| " + " | ".join(d.columns) + " |", "|" + "---|" * len(d.columns)]
        out += ["| " + " | ".join(str(v) for v in r) + " |" for r in d.itertuples(index=False)]
        return out

    if len(cross):
        L.append("- **「疑似单腿」**：" + "、".join(sorted({f"{x['合约']}-{y['合约']}" for x, y in cross})) + " 配不上主力，多半是单腿后手动平的，要跟他说一声；比昨收按这两腿粗算，只作参考")
    cl = df[df["开平"] != "开仓"]
    if len(cl):
        L += ["", "## 平仓（拆昨天的仓）", f"合计比昨收价差：**{cl['比昨收元'].sum():,.0f} 元**（{len(cl)} 组）", ""]
        g = cl.groupby(["组合", "方向"]).agg(组=("价差", "size"), 均价差=("价差", "mean"), 昨收价差=("昨收价差", "first"),
                                          比昨收多拿=("比昨收多拿", "mean"), 元=("比昨收元", "sum")).round(2).reset_index()
        L += table(g)
        L += ["", "锁仓拆完（同组合卖价差均价 − 买价差均价，正 = 拆出了钱）："]
        for k, gg in cl.groupby("组合"):
            s, b = gg[gg["方向"] == "卖价差"], gg[gg["方向"] == "买价差"]
            if len(s) and len(b):
                L.append(f"- {k}：卖 {len(s)} 组均 {s['价差'].mean():.2f}，买 {len(b)} 组均 {b['价差'].mean():.2f}，差 {s['价差'].mean() - b['价差'].mean():+.2f} 点")
        bad = cl[cl["比昨收多拿"] <= -5]
        if len(bad):
            L += ["", "比昨收少 5 点以上的："]
            L += table(bad[["腿1时间", "腿2时间", "组合", "方向", "价差", "昨收价差", "比昨收多拿", "腿2首单价", "腿2成交", "重挂"]])
    op = df[df["开平"] == "开仓"]
    if len(op):
        L += ["", "## 开仓"]
        for k, gg in op.groupby("组合"):
            s, b = gg[gg["方向"] == "卖价差"], gg[gg["方向"] == "买价差"]
            n = min(len(s), len(b))
            line = f"- {k}：卖 {len(s)} 组（{', '.join(f'{v:g}' for v in s['价差'])}，{', '.join(s['腿1时间'])}）；买 {len(b)} 组（{', '.join(f'{v:g}' for v in b['价差'])}，{', '.join(b['腿1时间'])}）"
            if n:
                lock = s["价差"].iloc[:n].mean() - b["价差"].iloc[:n].mean()
                line += f"；锁住 {n} 对，每对 {lock:+.2f} 点 ≈ {lock * n * MULT[k[:2]]:+,.0f} 元"
            if len(s) != len(b):
                line += f"；裸 {abs(len(s) - len(b))} 组{'卖' if len(s) > len(b) else '买'}价差"
            L.append(line)
    z = df[df["类型"] == "腿2主力"].copy()
    if len(z):
        z["段"] = z["腿1时间"].map(lambda t: "开盘头 5 秒" if "09:30:00" <= t <= "09:30:05" or "13:00:00" <= t <= "13:00:05" else "其余")
        g = z.groupby("段").agg(组=("重挂", "size"), 首单直接成=("重挂", lambda x: f"{(x == 0).mean():.0%}"),
                               滑档中位=("腿2滑档", "median"), 滑档平均=("腿2滑档", "mean"), 最多=("腿2滑档", "max")).round(1).reset_index()
        L += ["", "## 腿2（主力）追单", "滑档 = 成交价比第一张单差几档（一档 0.2 点，正 = 更差）", ""] + table(g)
        late = z[z["腿2晚秒"] > 5]
        if len(late):
            L += ["", "腿2 比腿1 晚 5 秒以上成交的："] + table(late[["腿1时间", "腿2时间", "组合", "方向", "价差", "腿2首单价", "腿2成交"]])
    cc = w[w["挂单状态"].str.contains("撤")].groupby("合约").size().sort_values(ascending=False)
    L += ["", "## 撤单次数", "、".join(f"{k} {v}" for k, v in cc.items())]
    L += ["", "## 全部配对", ""] + table(df.drop(columns=["乘数"]))

    rep = OUT / "复盘"
    raw = OUT / "原始记录"
    rep.mkdir(parents=True, exist_ok=True)
    raw.mkdir(parents=True, exist_ok=True)
    for f in filter(None, [fw, Path(a.成交) if a.成交 else None]):
        dst = raw / f"{day}_{f.name}"
        if not dst.exists():
            shutil.copy2(f, dst)
    md = rep / f"{day}.md"
    md.write_text("\n".join(L) + "\n", encoding="utf-8")
    body = []
    for line in L:
        if line.startswith("# "):
            body.append(f"<h1>{html.escape(line[2:])}</h1>")
        elif line.startswith("## "):
            body.append(f"<h2>{html.escape(line[3:])}</h2>")
        elif line.startswith("|---") or line.startswith("|---|"):
            continue
        elif line.startswith("| "):
            cells = [html.escape(c.strip()) for c in line.strip("|").split("|")]
            body.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
        elif line:
            body.append(f"<p>{html.escape(line).replace('**', '')}</p>")
    out, intab = [], False
    for b in body:
        if b.startswith("<tr>") and not intab:
            out.append("<table>")
            intab = True
        if not b.startswith("<tr>") and intab:
            out.append("</table>")
            intab = False
        out.append(b)
    if intab:
        out.append("</table>")
    css = ("body{font-family:system-ui,'Microsoft YaHei';margin:16px;max-width:1200px}table{border-collapse:collapse;font-size:13px;margin:6px 0}"
           "td{border:1px solid #ccc;padding:2px 6px;text-align:right}tr:first-child td{background:#f0f0f0;font-weight:600}")
    (rep / f"{day}.html").write_text(f"<!doctype html><meta charset='utf-8'><title>股指复盘 {day}</title><style>{css}</style>" + "\n".join(out), encoding="utf-8")
    print(md)
    print(rep / f"{day}.html")


if __name__ == "__main__":
    main()
