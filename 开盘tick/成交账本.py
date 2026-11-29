"""实盘成交清洗、FIFO 配对封装、益达号同步、价差账本滚动与日内分钟价差对比公共模块。

供 成交复盘.py、色块对账.py、老陆复盘.py、看板近5天统计.py 共同调用，
使各复盘入口脚本平级独立，不再互相把入口脚本作为库 import。
"""
import json
import re
import shutil
import site
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRADE_ROOT = HERE.parent / "成交"
TRADES = TRADE_ROOT / "原始记录"
PAGES = TRADE_ROOT / "复盘网页"
PAIRS = TRADE_ROOT / "配对明细"
ORDERS = TRADE_ROOT / "委托记录"
LIST_FILE = HERE / "合约.txt"
REC_FILE = HERE / "复盘数据" / "开盘复盘.csv"
SKILL = HERE / "成交配对.py"
YIDA = ("老陆旧版", "超十跳版", "益达原版")

VENV_SITE = Path.home() / ".venvs" / "vault" / "Lib" / "site-packages"
if VENV_SITE.exists():
    site.addsitedir(str(VENV_SITE))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import pandas as pd  # noqa: E402
from 报表格式 import Raw, esc, fmt, num, page, table  # noqa: E402
from 开盘基础 import EXCHANGE, MULT, full_symbol as symbol, product_of as prod  # noqa: E402
from 看板配置 import read_list as _read_list  # noqa: E402

OPEN_SECONDS = 10
RECENT_DAYS, EARLIER_DAYS = 5, 15
AFTER_MIN = 30
MIN_MINUTES = 100
EPS = 1e-9
CROSS = {"nr": "ru", "hc": "rb", "bc": "cu", "lu": "fu"}


def day_from_name(name: str) -> str | None:
    m = re.search(r"(\d{2})(\d{2})(\d{2})", name)
    return f"20{m[1]}-{m[2]}-{m[3]}" if m else None


def import_files(paths: list[str]) -> str:
    days = {day_from_name(Path(p).name) for p in paths}
    if len(days) != 1 or None in days:
        sys.exit(f"从文件名看不出是同一个交易日：{[Path(p).name for p in paths]}")
    day = days.pop()
    TRADES.mkdir(parents=True, exist_ok=True)
    for i, p in enumerate(paths):
        dst = TRADES / f"{day}_账号{chr(65 + i)}.csv"
        if dst.exists():
            print(f"{dst.name} 已有，不覆盖")
        else:
            shutil.copy2(p, dst)
            print(f"{Path(p).name} → 成交/原始记录/{dst.name}")
    return day


def night_date(day: str) -> date:
    d = date.fromisoformat(day) - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def full_time(t: str, day: str) -> pd.Timestamp:
    t = t.strip()
    if re.match(r"\d{4}-\d{2}-\d{2}[ T]", t):
        return pd.Timestamp(t)
    h = int(t[:2])
    n = night_date(day)
    d = n if h >= 18 else n + timedelta(days=1) if h < 3 else date.fromisoformat(day)
    return pd.Timestamp(f"{d} {t}")


def normalize(src: Path, day: str, dst: Path) -> None:
    df = pd.read_csv(src, encoding="gb18030", dtype=str)
    df.columns = [c.strip() for c in df.columns]
    df = df.iloc[::-1]
    df["成交时间"] = [f"{full_time(t, day):%Y-%m-%d %H:%M:%S}" for t in df["成交时间"]]
    df["买卖"] = df["买卖"].str.replace("　", "").str.strip()
    for c in df.columns:
        df[c] = df[c].str.strip()
    if "成交编号" not in df.columns and "报单编号" in df.columns:
        order = pd.to_numeric(df["报单编号"], errors="coerce")
        df = df.assign(_报单=order).sort_values(["成交时间", "_报单"], kind="stable", na_position="last").drop(columns="_报单")
    dst.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(dst, index=False, encoding="utf-8-sig")


def list_pairs() -> list[tuple[str, str]]:
    out = []
    for item in _read_list(LIST_FILE):
        legs = [x.split(".")[-1] for x in item.split(",")]
        if len(legs) == 2:
            out.append((legs[0], legs[1]))
    return out


def leg2_map() -> dict:
    out = {}
    for l1, l2 in list_pairs():
        if prod(l1) == prod(l2):
            out.setdefault(prod(l2), l2)
    return out


def _order(df: pd.DataFrame) -> list:
    if "成交编号" in df.columns:
        n = pd.to_numeric(df["成交编号"], errors="coerce")
        if n.notna().all():
            return list(n.sort_values(kind="stable").index)
    return list(df["成交时间"].sort_values(kind="stable").index)


def assign_legs(df: pd.DataFrame, leg2: dict) -> dict:
    order = _order(df)
    qcol = next(c for c in ("成交手数", "成交数量", "手数", "数量") if c in df.columns)
    C, P = df["合约"].to_dict(), df["合约"].map(prod).to_dict()
    qty = pd.to_numeric(df[qcol].str.replace(",", ""), errors="coerce").fillna(0).to_dict()
    side = {i: "B" if "买" in str(df.at[i, "买卖"]) else "S" for i in order}
    off = {i: "open" if "开" in str(df.at[i, "开平"]) else "close" for i in order}
    hour = pd.to_datetime(df["成交时间"], errors="coerce").dt.hour
    sess = {i: "日盘" if 8 <= (hour[i] if pd.notna(hour[i]) else 12) < 18 else "夜盘" for i in order}

    L = {p: v for p, v in leg2.items() if p in set(P.values())}
    for p in set(P.values()) - set(L):
        members = [C[i] for i in order if P[i] == p]
        if len(set(members)) == 2:
            L[p] = next(c for c in members if c != members[0])
    own = lambda p: L[p] if p in L and prod(L[p]) == p else None

    def run(rev: set):
        pend, typ, lost = [], {}, 0.0
        for i in order:
            c, p, rem = C[i], P[i], qty[i]
            cand = []
            for e in pend:
                j = e[0]
                if e[1] <= EPS or off[j] != off[i] or side[j] == side[i] or C[j] == c:
                    continue
                d, q = C[j], P[j]
                if (q, sess[j]) in rev:
                    b = ("r", d, c) if q == p and d == L[q] else None
                elif L.get(q) == c:
                    b = ("n", c, c)
                elif CROSS.get(q) == p and (q not in L or prod(L[q]) == q) and own(p) in (None, c):
                    b = ("x", d, c)
                else:
                    b = None
                if b and e[2] in (None, b):
                    cand.append((e, b))
            if cand:
                b = cand[-1][1]
                typ[i] = (b, 2)
                for e, eb in cand:
                    if eb != b or rem <= EPS:
                        continue
                    take = min(rem, e[1])
                    e[1] -= take
                    rem -= take
                    e[2] = b
                    typ[e[0]] = (b, 1)
                lost += rem
            else:
                pend.append([i, rem, None])
        return typ, lost + sum(e[1] for e in pend)

    rev = set()
    typ, lost = run(rev)
    first = {}
    for i in order:
        first.setdefault((P[i], sess[i]), C[i])
    for (p, s), c in sorted(first.items()):
        if own(p) == c and any(P[i] == p and sess[i] == s and C[i] != c for i in order):
            t2, l2 = run(rev | {(p, s)})
            if l2 < lost - EPS:
                rev.add((p, s))
                typ, lost = t2, l2

    buckets, rename = {}, {}
    for i in order:
        b, role = typ.get(i, (None, 0))
        if b and b[0] in "xr":
            k = buckets.setdefault(b, len(buckets))
            tag = chr(97 + k // 26) + chr(97 + k % 26) if k >= 26 else chr(97 + k)
            rename[i] = P[i] + ("zz" if role == 1 else "zy") + tag + re.search(r"\d+", C[i])[0]
    left = {C[i] for i in order if i not in rename}
    use = {p: v for p, v in L.items() if any(prod(c) == p for c in left)}
    for b, k in buckets.items():
        l1 = next(rename[i] for i in order if typ.get(i) == (b, 1))
        l2 = next(rename[i] for i in order if typ.get(i) == (b, 2))
        use[prod(l1)] = l2
    notes = [f"{b[1]}-{b[2]}：" + ("跨品种，自动认的" if b[0] == "x" else f"倒着挂的（{b[1]} 先成交），记成合约.txt 的写法 {b[2]}-{b[1]}")
             for b in buckets]
    return dict(use=use, rename=rename, flips={f"{b[1]}-{b[2]}" for b in buckets if b[0] == "r"}, notes=notes, leg2=L)


def unalias(x):
    if isinstance(x, str):
        return re.sub(r"\b([a-z]+?)z[zy][a-z]{1,2}(\d+)\b", r"\1\2", x)
    if isinstance(x, list):
        return [unalias(v) for v in x]
    if isinstance(x, dict):
        return {k: unalias(v) for k, v in x.items()}
    return x


def flip_reversed(res: dict, flips: set) -> None:
    """旧版配完再翻方向函数（当前未调用，留待用户确认回收站清理）。"""
    turn = {"多开": "空开", "空开": "多开", "多平": "空平", "空平": "多平"}
    neg = lambda v: None if v is None else (0.0 if v == 0 else -v)

    def name(x):
        a, b = x["组合"].split("-", 1)
        x["组合"] = f"{b}-{a}"

    for key, dcol, pcols in (("交易明细", "开仓方向", ("开仓点位", "平仓点位")), ("未平仓组合", "方向", ("开仓点位",)),
                             ("期初仓位平仓", "平仓方向", ("平仓点位",)), ("异常", "方向", ()), ("组合汇总", None, ())):
        for x in res.get(key, []):
            if x.get("组合") not in flips:
                continue
            name(x)
            if dcol and x.get(dcol) in turn:
                x[dcol] = turn[x[dcol]]
            for c in pcols:
                x[c] = neg(x.get(c))
            for a, b in (("腿1开仓均价", "腿2开仓均价"), ("腿1平仓均价", "腿2平仓均价")):
                if a in x and b in x:
                    x[a], x[b] = x[b], x[a]


def load_skill():
    import 成交配对
    return 成交配对


def pair_norm(norm: Path, skill, leg2: dict) -> dict:
    df = pd.read_csv(norm, encoding="utf-8-sig", dtype=str)
    a = assign_legs(df, leg2)
    src = norm
    if a["rename"]:
        src = norm.with_name(norm.stem + "_改名.csv")
        df.assign(合约=[a["rename"].get(i, c) for i, c in df["合约"].items()]).to_csv(src, index=False, encoding="utf-8-sig")
    allow_cross = bool(a["rename"]) or any(prod(v) != p for p, v in a["use"].items())
    names = {alias: str(df.at[i, "合约"]) for i, alias in a["rename"].items()}
    res = unalias(skill.analyze(str(src), "utf-8-sig", {}, 0, allow_cross, a["use"], False,
                                contract_names=names, reversed_pairs=[tuple(x.split("-")) for x in a["flips"]]))
    res["数据概况"]["固定腿2"] = a["leg2"]
    res["数据概况"]["自动认的组合"] = a["notes"]
    for n in a["notes"]:
        print(f"  {n}")
    return res


def pair(day: str, acct: str, skill, leg2: dict) -> dict:
    src = TRADES / f"{day}_账号{acct}.csv"
    norm = PAIRS / f"{day}_账号{acct}_整理.csv"
    normalize(src, day, norm)
    res = pair_norm(norm, skill, leg2)
    (PAIRS / f"{day}_账号{acct}_配对.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (PAIRS / f"{day}_账号{acct}_配对.md").write_text(skill.render_markdown(res), encoding="utf-8")
    return res


def sync_laolu(again: tuple = ()) -> list[str]:
    """委托记录/号/日期_号_成交记录.csv（号 = YIDA 里的三个）→ 配对明细/日期_账号号_*，只配新的或改过的。"""
    done = []
    skill, leg2 = None, None
    for src in sorted(f for w in YIDA for f in (ORDERS / w).glob(f"????-??-??_{w}_成交记录.csv")):
        day, w = src.name[:10], src.parent.name
        js = PAIRS / f"{day}_账号{w}_配对.json"
        if day not in again and js.exists() and js.stat().st_mtime >= src.stat().st_mtime:
            continue
        if skill is None:
            skill, leg2 = load_skill(), leg2_map()
            leg2.setdefault("au", "au2612")
        norm = PAIRS / f"{day}_账号{w}_整理.csv"
        normalize(src, day, norm)
        res = pair_norm(norm, skill, leg2)
        js.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        (PAIRS / f"{day}_账号{w}_配对.md").write_text(skill.render_markdown(res), encoding="utf-8")
        done.append(f"{w} {day}")
    return done


def mult(combo: str):
    m = {MULT.get(prod(c)) for c in combo.split("-")}
    return m.pop() if len(m) == 1 else None


def sign(direction: str) -> int:
    return 1 if direction.startswith("多") else -1


def roll(book: list[dict], res: dict, day: str) -> tuple[list[dict], list[dict]]:
    book = [dict(b) for b in book]
    closed = []
    for x in res["期初仓位平仓"]:
        want = "空开" if x["平仓方向"] == "空平" else "多开"
        total = left = float(x["手数"])
        base = dict(组合=x["组合"], 方向=want, 平仓时间=x["平仓时间"], 平仓价差=x["平仓点位"])
        share = lambda q: dict(手续费=(num(x["平仓手续费"]) or 0) * q / total,
                               逐笔=None if num(x.get("成交回报盈亏")) is None else num(x["成交回报盈亏"]) * q / total)
        for b in book:
            if left <= EPS:
                break
            if b["组合"] == x["组合"] and b["方向"] == want and b["手数"] > EPS:
                q = min(left, b["手数"])
                b["手数"] -= q
                left -= q
                closed.append(base | share(q) | dict(手数=q, 开仓日=b["开仓日"], 开仓时间=b["开仓时间"], 开仓价差=b["开仓价差"]))
        if left > EPS:
            closed.append(base | share(left) | dict(手数=left, 开仓日=None, 开仓时间="", 开仓价差=None))
    book = [b for b in book if b["手数"] > EPS]
    book += [dict(组合=x["组合"], 方向=x["方向"], 手数=float(x["未平手数"]), 开仓日=day, 开仓时间=x["开仓时间"],
                  开仓价差=x["开仓点位"]) for x in res["未平仓组合"]]
    return book, closed


def book_before(day: str, acct: str) -> tuple[list[dict], str | None]:
    book, first, done = [], None, set()
    adj = PAIRS / "账本调整.json"
    adj = json.loads(adj.read_text(encoding="utf-8")) if adj.exists() else []

    def apply(book, upto):
        for i, a in enumerate(adj):
            if i in done or a["账号"] != acct or a["生效日"] > upto:
                continue
            left = float(a["手数"])
            for b in book:
                if left > EPS and b["组合"] == a["组合"] and b["方向"] == a["方向"] and b["开仓日"] == a["开仓日"]:
                    q = min(left, b["手数"])
                    b["手数"] -= q
                    left -= q
            done.add(i)
        return [b for b in book if b["手数"] > EPS]

    for f in sorted(PAIRS.glob(f"*_账号{acct}_配对.json")):
        d = f.name[:10]
        if d >= day:
            break
        first = first or d
        book = apply(book, d)
        book, _ = roll(book, json.loads(f.read_text(encoding="utf-8")), d)
    return apply(book, day), first


def minute_calendar(api, frames: dict) -> pd.DatetimeIndex:
    nonempty = [k for k in frames.values() if not k.empty]
    if not nonempty:
        return pd.DatetimeIndex([])
    start = min(k.index.min() for k in nonempty).date()
    end = max(k.index.max() for k in nonempty).date() + timedelta(days=20)
    cal = api.get_trading_calendar(start_dt=start, end_dt=end)
    return pd.DatetimeIndex(cal.loc[cal["trading"], "date"]).normalize().unique().sort_values()


def fetch_market(minute: set, daily: set, day: str) -> tuple[dict, dict, str | None, pd.DatetimeIndex]:
    import 天勤行情 as tk
    api = tk.connect()
    try:
        k = {c: tk.minute_klines(api, symbol(c)) for c in sorted(minute)}
        calendar = minute_calendar(api, k)
        marks, prev = {}, None
        for c in sorted(daily):
            d = api.get_kline_serial(symbol(c), 86400, data_length=60)
            d = d[d["datetime"] > 0].dropna(subset=["close"])
            days = [f"{t:%Y-%m-%d}" for t in pd.to_datetime(d["datetime"].astype("int64"), utc=True).dt.tz_convert("Asia/Shanghai")]
            m = dict(zip(days, d["close"].astype(float)))
            q = api.get_quote(symbol(c))
            if days:
                if num(q.settlement) is not None and days[-1] == day:
                    m[day] = float(q.settlement)
                if num(q.pre_settlement) is not None and len(days) >= 2:
                    m[days[-2]] = float(q.pre_settlement)
            before = [x for x in days if x < day]
            prev = max(prev or "", before[-1]) if before else prev
            marks[c] = m
        return k, marks, prev, calendar
    finally:
        api.close()


def spread_at(combo: str, marks: dict, d: str | None):
    if d is None:
        return None
    p = [marks.get(c, {}).get(d) for c in combo.split("-")]
    return None if None in p else round(p[0] - p[1], 6)


def spread_minutes(k1: pd.DataFrame, k2: pd.DataFrame, trading_days) -> pd.DataFrame:
    j = k1.add_suffix("1").join(k2.add_suffix("2"), how="inner")
    j = j[(j["volume1"] > 0) & (j["volume2"] > 0)]
    s = pd.DataFrame({"价差": (j["close1"] - j["close2"]).round(4)})
    day_session = (s.index.hour >= 9) & (s.index.hour < 16)
    days = pd.DatetimeIndex(trading_days).normalize().unique().sort_values()
    base = s.index.normalize() - pd.to_timedelta((s.index.hour < 9).astype(int), unit="D")
    td = []
    for t, b, ds in zip(s.index, base, day_session):
        if ds:
            td.append(t.normalize() if t.normalize() in days else pd.NaT)
        else:
            i = days.searchsorted(b, side="right")
            td.append(days[i] if i < len(days) else pd.NaT)
    s["交易日"] = pd.DatetimeIndex(td)
    return s


def pct_rank(x: pd.Series, v: float) -> float:
    return float((x < v).mean() * 100 + (x == v).mean() * 50)


def spread_pnl(combo: str, points):
    m, p = mult(combo), num(points)
    return None if m is None or p is None else round(p * m, 2)


def net(pnl, fee):
    p, f = num(pnl), num(fee)
    return None if p is None or f is None else round(p - f, 2)


def opens(res: dict, day: str, acct: str) -> list[dict]:
    out = []
    for x in res["交易明细"]:
        out.append(dict(号=acct, 组合=x["组合"], 方向=x["开仓方向"], 手数=x["手数"], 开仓时间=x["开仓时间"],
                        开仓价差=x["开仓点位"], 平仓时间=x["平仓时间"], 平仓价差=x["平仓点位"], 净盈亏=net(spread_pnl(x["组合"], x.get("今日开平点数")), x["手续费"]),
                        状态="已平"))
    for x in res["未平仓组合"]:
        out.append(dict(号=acct, 组合=x["组合"], 方向=x["方向"], 手数=x["未平手数"], 开仓时间=x["开仓时间"],
                        开仓价差=x["开仓点位"], 平仓时间="", 平仓价差=None, 净盈亏=None, 状态="没平"))
    for o in out:
        o["开始"] = full_time(o["开仓时间"].split("–")[0], day)
        sec = (o["开始"] - o["开始"].normalize()).total_seconds()
        o["开盘"] = next((f"{o['开始']:%Y-%m-%d} {h:02d}:00" for h in (21, 9) if 0 <= sec - h * 3600 < OPEN_SECONDS + 1), None)
    return out


def judge(o: dict, s: pd.DataFrame, day: str) -> dict:
    hist = s[s["交易日"] < pd.Timestamp(day)]
    tdays = sorted(hist["交易日"].dropna().unique())
    recent = hist[hist["交易日"].isin(tdays[-RECENT_DAYS:])]["价差"]
    earlier = hist[hist["交易日"].isin(tdays[-RECENT_DAYS - EARLIER_DAYS:-RECENT_DAYS])]["价差"]
    p, short = o["开仓价差"], o["方向"] == "空开"
    r = dict(天数=len(tdays[-RECENT_DAYS:]), 分钟数=len(recent))
    if recent.empty:
        return r | dict(判断="没有分钟数据")
    lo, mid, hi = recent.quantile(0.1), recent.median(), recent.quantile(0.9)
    rank = pct_rank(recent, p)
    good = rank if short else 100 - rank
    verdict = "合理" if good >= 70 else "偏中间" if good >= 50 else "不合理"
    trend = ""
    if len(earlier) >= MIN_MINUTES:
        shift = mid - earlier.median()
        if abs(shift) > (hi - lo) / 2:
            trend = f"往{'上' if shift > 0 else '下'}走（前 {len(tdays[-RECENT_DAYS - EARLIER_DAYS:-RECENT_DAYS])} 天中位 {fmt(earlier.median())}）"
            if (shift > 0) == short:
                verdict += "，逆着走"
            else:
                verdict += f"，顺着往{'上' if shift > 0 else '下'}走"
    start = o["开始"].floor("min")
    today = s[s["交易日"] == pd.Timestamp(day)]
    before = today[today.index < start]["价差"]
    after = s[(s.index >= start) & (s.index < start + pd.Timedelta(AFTER_MIN, unit="min"))]["价差"]
    note = "最近 5 天两腿都有成交的分钟少，只当参考" if len(recent) < MIN_MINUTES else ""
    return r | dict(合理价差=mid, 常见区间=f"{fmt(lo)} ~ {fmt(hi)}", 分位=rank, 判断=verdict, 趋势=trend,
                    开仓前=f"{fmt(before.quantile(0.1))} ~ {fmt(before.quantile(0.9))}" if len(before) >= 5 else "",
                    开仓后=f"{fmt(after.quantile(0.1))} ~ {fmt(after.quantile(0.9))}" if len(after) >= 5 else "",
                    备注=note)


def money(x) -> Raw:
    v = num(x)
    if v is None:
        return Raw("")
    return Raw(f'<span class="{"up" if v > 0 else "down" if v < 0 else ""}">{v:+,.2f}</span>')


def verdict_cell(v: str) -> Raw:
    cls = "up" if v.startswith("合理") else "down" if v.startswith("不合理") else ""
    return Raw(f'<b class="{cls}">{esc(v)}</b>')


def opening_section(rows: list[dict]) -> str:
    if not rows:
        return f"<p>今天没有开盘 {OPEN_SECONDS} 秒内开的仓。</p>"
    rec = pd.read_csv(REC_FILE, encoding="utf-8-sig") if REC_FILE.exists() else pd.DataFrame(columns=["开盘", "组合"])
    out = []
    for o in rows:
        t = rec[(rec["开盘"] == o["开盘"]) & (rec["组合"] == o["组合"])]
        t = t.iloc[0] if len(t) else None
        first = None if t is None else num(t["首笔价差"])
        better = None if first is None else (o["开仓价差"] - first) * (1 if o["方向"] == "空开" else -1)
        out.append([o["号"], o["组合"], o["方向"], o["手数"], o["开仓时间"], Raw(f"<b>{fmt(o['开仓价差'], 4)}</b>"),
                    o["平仓时间"] or "没平", fmt(o["平仓价差"], 4), money(o["净盈亏"]),
                    "" if t is None else fmt(t["昨收价差"]), "" if t is None else fmt(t["针"]),
                    "" if t is None else fmt(first), money(better) if better is not None else "",
                    "" if t is None else fmt(t["价差5秒"]),
                    "" if t is None else f"{fmt(t['首分钟买价差最低'])} / {fmt(t['首分钟卖价差最高'])}",
                    "没取 tick（不在合约.txt）" if t is None else ""])
    return table(["号", "组合", "方向", "手", "开仓", "开在", "平仓", "平在", "净盈亏（元）",
                  "昨收价差", "针", "第一次真实成交", "比第一次真实成交好", "5 秒", "第一分钟买价差最低 / 卖价差最高", "备注"], out)


def intraday_section(rows: list[dict]) -> str:
    if not rows:
        return "<p>今天没有盘中开仓。</p>"
    out = []
    for o in rows:
        j = o["判断结果"]
        out.append([o["号"], o["组合"], o["方向"], o["手数"], o["开仓时间"], Raw(f"<b>{fmt(o['开仓价差'], 4)}</b>"),
                    fmt(j.get("合理价差")), j.get("常见区间", ""), f"{j['分位']:.0f}%" if "分位" in j else "",
                    verdict_cell(j["判断"]), j.get("趋势", ""), j.get("开仓前", ""), j.get("开仓后", ""),
                    "没平" if o["状态"] == "没平" else f"{o['平仓时间']} 平在 {fmt(o['平仓价差'], 4)}", money(o["净盈亏"]),
                    j.get("备注", "")])
    return table(["号", "组合", "方向", "手", "开仓", "开在", "合理价差（5 天中位）", "常见区间", "分位", "判断", "趋势",
                  "当天开仓前", f"开仓后 {AFTER_MIN} 分钟", "平仓", "净盈亏（元）", "备注"], out)


def add(a, b):
    return None if a is None or b is None else a + b


def account_day(acct: str, res: dict, bk: dict, marks: dict, day: str, prev: str | None) -> dict:
    g, today, notes = {}, 0.0, []
    for x in res["交易明细"]:
        s = g.setdefault(x["组合"], dict(手数=0.0, 价差=0.0, 费=0.0, 逐笔=0.0))
        p = spread_pnl(x["组合"], x.get("今日开平点数"))
        s["手数"] += x["手数"]; s["价差"] = add(s["价差"], p); s["费"] += num(x["手续费"]) or 0
        s["逐笔"] = add(s["逐笔"], num(x.get("成交回报盈亏")))
        today = add(today, p)
    for x in bk["closed"]:
        s = g.setdefault(x["组合"], dict(手数=0.0, 价差=0.0, 费=0.0, 逐笔=0.0))
        sg, q = sign(x["方向"]), x["手数"]
        o = num(x["开仓价差"])
        p = None if o is None else spread_pnl(x["组合"], (x["平仓价差"] - o) * sg * q)
        y = spread_at(x["组合"], marks, prev)
        s["手数"] += q; s["价差"] = add(s["价差"], p); s["费"] += x["手续费"]; s["逐笔"] = add(s["逐笔"], x["逐笔"])
        today = add(today, None if y is None else spread_pnl(x["组合"], (x["平仓价差"] - y) * sg * q))
        if o is None:
            notes.append(f"账号{acct}：{x['组合']} {x['方向']} {fmt(q, 0)} 手是账本开始（{bk['first'] or day}）以前开的，不知道开在多少，价差盈亏空着。")
    combos = [[acct, k, fmt(s["手数"], 0), money(s["价差"]), fmt(s["费"]), money(add(s["价差"], -s["费"])),
               money(s["逐笔"]),
               "差得多：有腿平到了别的组合的仓（多半是先平昨仓），以价差为准"
               if s["价差"] is not None and s["逐笔"] is not None and abs(s["价差"] - s["逐笔"]) > 100 else ""]
              for k, s in sorted(g.items())]
    hold, float_sum = [], 0.0
    for b in bk["after"]:
        sg, q, o = sign(b["方向"]), b["手数"], num(b["开仓价差"])
        t = spread_at(b["组合"], marks, day)
        ref = o if b["开仓日"] == day else spread_at(b["组合"], marks, prev)
        fl = None if t is None or o is None else spread_pnl(b["组合"], (t - o) * sg * q)
        float_sum = add(float_sum, fl)
        today = add(today, None if t is None or ref is None else spread_pnl(b["组合"], (t - ref) * sg * q))
        hold.append([acct, b["组合"], b["方向"], fmt(q, 0), b["开仓日"] or "", Raw(f"<b>{fmt(o, 4)}</b>"), fmt(t, 4), money(fl)])
    raw = pd.read_csv(PAIRS / f"{day}_账号{acct}_整理.csv", encoding="utf-8-sig", dtype=str)
    tot = lambda c: pd.to_numeric(raw[c].str.replace(",", ""), errors="coerce").sum()
    fee = float(tot("手续费"))
    return dict(combos=combos, hold=hold, float=float_sum, today=add(today, -fee), fee=fee,
                per_trade=float(tot("平仓盈亏(逐笔)")) - fee, notes=notes)


def summary_section(results: dict, books: dict, marks: dict, day: str, prev: str | None) -> str:
    accs = {a: account_day(a, res, books[a], marks, day, prev) for a, res in results.items()}
    combos = [r for a in accs.values() for r in a["combos"]]
    hold = [r for a in accs.values() for r in a["hold"]]
    days = [[Raw(f"<b>{a}</b>"), Raw(f"<b>{money(x['today'])}</b>"), money(x["float"]), fmt(x["fee"]), money(x["per_trade"])]
            for a, x in accs.items()]
    notes = [n for a in accs.values() for n in a["notes"]]
    notes += [f"⚠ 账号{a}：{len(res['异常'])} 条没配上，见 成交/配对明细/ 里的配对.md。" for a, res in results.items() if res["异常"]]
    return ("<h3>今天大约赚亏</h3>"
            + table(["号", "今天大约赚亏（元）", "手上持仓的浮动盈亏（从开仓算）", "今天手续费", "参考：逐笔整列 − 手续费"], days)
            + f"<p class='note'>今天大约赚亏 = 今天平掉的和手上拿着的价差组合，从昨天（{prev or '无'}）结算价差到今天结算价差（今天开的从开仓价差算起）的变化 × 乘数，"
            "再减今天全部手续费。应该和快期「平仓盈亏 + 持仓盈亏 − 手续费」（盯市）差不多；天勤没拿到结算价的那天用收盘价，会差一点。"
            "逐笔整列只当参考：先平昨仓时，一条腿会平到别的组合的老仓，逐笔会把老仓以前攒的盈亏一次算进今天。</p>"
            + "<h3>平掉的组合（按价差算）</h3>"
            + table(["号", "组合", "平掉的手数", "价差盈亏", "手续费", "净盈亏（元）", "参考：逐笔", "备注"], combos)
            + "<p class='note'>价差盈亏 = (平仓价差 − 开仓价差) × 手数 × 乘数，空开反过来。以前开、今天平的仓，开仓价差从价差账本里找；"
            "手续费是今天交的（以前开的仓，开仓那一半手续费已经算在开仓那天）。</p>"
            + "<h3>收盘后手上的价差组合</h3>"
            + (table(["号", "组合", "方向", "手", "开仓日", "开在", "今天结算价差", "浮动盈亏（从开仓算）"], hold) if hold else "<p>都平了。</p>")
            + "".join(f"<p class='note'>{esc(n)}</p>" for n in notes))
