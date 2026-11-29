"""竞价判断：20:59 / 8:59 集合竞价一出结果，判断每组价差的针会怎么开，标签贴在博易云的每个格子上，再写一份网页。

平时不用手动跑：Windows 任务计划「竞价判断」每天 20:57、8:57 自动运行（电脑那时没开就不补跑，过了开盘没意义）。
全是脚本算的，不调用 AI。规则是 2026-10-23 从 4 次开盘、15 根偏出门槛的针里看出来的（v1，试运行），常量都在下面，攒多了再调。

符号（针真假是小草定的，门槛见 开盘复盘.py 的 NEEDLE_GATE）：
  ✅ 大概率整根开到针附近（真：首笔离针 1 档以内，或比针走得还远）
  ▲ 大概率开不到整根、但离昨收有段距离（半真：首笔偏出门槛、比针小，照样能开到）
  ❌ 大概率假（首笔在门槛以内，几乎没动）
  ○ 没针（针本身没偏出门槛）  ？ 不判断（有一腿竞价没成交、没收到快照，或还没定门槛的跨品种组合；11-10 起有腿进了交割月的也是，见 DELIVERY_SKIP）
两步：
  1. 先挑 ❌：竞价量分 + 盘口分，合计 ≤ −1 就是 ❌（盘口缺一边时不判 ❌：多半是涨跌停锁住，sc 两年里两腿都锁住的 3 根针都整根开到；
     立刻能成交那边偏出门槛 2 倍以上时也不判 ❌：sc、nr、lu 两年里这样被判 ❌ 的 5 根全开到了门槛外，见 HEAVY）。
     竞价量分：冷门腿（开盘前持仓少的那条腿）竞价手数 ÷ 开盘前持仓，≥ 1.5‰ 得 +1，< 0.7‰ 得 −1；
               竞价后持仓减少超过竞价手数一半（竞价里平仓为主），竞价量再大也算 −1。
     盘口分：竞价后的挂单还托不托得住针。针往上看「立刻能卖」的价差（腿1买一 − 腿2卖一），针往下看「立刻能买」（腿1卖一 − 腿2买一），
             它离昨收价差的距离是针的几成：≥ 75% 得 +1，40%–75% 得 0，< 40% 得 −1；盘口缺一边得 0。
  2. 剩下的：针不到门槛的 1.5 倍 → ✅，否则 ▲。
     混合版（2026-10-24 用 sc 两年 L2 回放定的，同一晚推到所有定了门槛的品种，见 MIX）：第 1 步照旧；剩下的猜首笔 = 昨收价差 + 0.9 ×（立刻能成交那边 − 昨收价差），
     按针真假的定义分成 ✅ ▲ ❌（猜的首笔往反方向偏出门槛也算 ❌）。两年 153 根针：三档说对 59% → 71%，开不开得到 66% → 76%。
     10-24 晚放宽（SLACK）：猜的首笔差门槛 5 档以内（sc；别的品种按门槛的三分之一）也算 ▲、不判 ❌（他定的：真针判成 ❌ 最怕，假针判成 ▲ 无所谓）。
     nr、lu 两年回放（放宽 2 档）：三档说对 57% → 64%、51% → 70%，能不能开到 62% → 71%、59% → 78%，真针判成 ❌ 14 → 15、2 → 2。
     fu、bu（10-27）、有色七个和 ao br sp rb hc ru ss（10-31）后来用上期所两年 L2 原样重判过：「开不开得到」说对 61–77%，都比瞎猜好；
     但骨架（打分线、k 0.9、放宽三分之一、2 倍不判 ❌）是照 sc 定的搬过去，只按品种调了门槛、RELAX、首笔半，没有按品种重新设计。
     两年 153 根：真针判成 ❌ 7 → 3 根，判 ❌ 的里面真开不到的 74% → 83%；代价是假针少认出 16 根，三档说对 72%（修好压线那根后）→ 66%。
     v1 会判成什么另记一列（v1档），开盘复盘的规则五两个对照着看。
首笔区间（第一次真实成交大概在哪），按一档取整（下沿往下、上沿往上）：
  sc、nr 和攒够 60 次开盘的品种（FIT）：最近 150 次开盘（两年回放 + 实盘）的八成范围。顺着针的方向数，离昨收价差几档：下沿 = a + b × 立刻能成交那边偏几档 + c × 针偏几档，
             上沿同样一条，用分位回归（P10、P90）每次开盘前重算。两年回放的考试段：包住约八成（原来九成），针偏出门槛的宽度中位 29 → 23 档。
  fu、bu（10-27 晚他定的）：同一个办法，但用九成范围（P5、P95），两年回放种子已放好。fu、bu 两年回放：针出门槛的包住 83–89%、
             宽度中位 22–26 档（老办法 83–93%、23–31 档），首笔没走到区间的 7–14% → 5–9%（分析/2026-10-27/fu和bu回测/小结.md 第六节）。
  还没攒够的品种：「竞价后盘口立刻能成交的价差，两头各放 1 档」和「昨收价差 + 针变化 × 保留比例的八成范围」合在一起。
  保留比例 = 首笔偏几档 ÷ 针偏几档，用开盘复盘.csv 里这次以前、同品种组合、针偏 3 档以上的；
  判成同一种符号的攒够 8 根就只用这种的，否则用全部（够 10 根），再不够用 17%–131%（2026-10-23 从 4 次开盘 30 根针算的）。
重仓标记（2026-10-24 晚，sc、nr、lu 两年 L2 回放：分析/2026-10-24/大波动指标/小结.md 第 7 节），csv 的「重仓标记」：
  立刻能成交那边偏出门槛 2 倍以上 = 大机会，记「重3.6」（几倍门槛）；再看两件事：
  主力（腿2）竞价跳空比腿1 小 → 加「腿2秒进」（腿2 晚两秒才进多半亏，10.8 那种）；
  冷门腿竞价不到持仓 0.7‰ → 加「量少」（开盘第一个半秒能成交的手数只有其他大机会的一半到三分之二）。
  「腿2秒进」11-06 起不跟着重仓标记走：有针、主力动得少就在浮层上贴（LEG2_ALWAYS），csv 的「重仓标记」照旧只在大机会时写。
  浮层上只在 HEAVY_SHOW 的品种（sc、nr，10-27 晚起加 fu、bu，10-31 起加有色 ag cu al zn pb sn ni 和 ao br sp rb hc ru ss，11-05 晚加跨品种 nr-ru）的格子上贴，别的品种只记进 csv 和网页。
跨品种 nr-ru（11-05 晚）：门槛 8 档，混合版、差门槛 1/3（3 档）不判 ❌、≥ 2 倍不判 ❌ 照同品种那套，不放宽；首笔区间用两年 L2 种子、八成范围（后一年包住 84%）。
  见 测试/2026-11-05_nr-ru门槛/小结.md。别的跨品种组合没定门槛，照旧「？」。
  有色（10-31，上期所两年回放：分析/2026-10-31/有色开盘/小结.md 第 5、9 节）：七个品种都是「重 ≥ 3 倍」最赚，不重扣完费只剩 1–2.5 档。
  cu 手续费一组约 3.3 档（开 27、平今 54 元/手），不重的每手扣费后约 1 档、腿2 晚半秒就亏 → FEE_SKIP：cu 判 ✅▲ 但不重时浮层贴灰框「不重」。
第 1 步放宽（10-31，RELAX：ag、al、zn、pb）：只有「竞价量分 −1、盘口分 0」的不判 ❌，交给第 2 步猜首笔。有色冷门腿竞价量本来就少
  （针出门槛时冷门腿竞价占持仓中位 0.36–0.84‰，54–72% 的针都扣这 1 分），盘口分 0 时量分 −1 / 0 / +1 开得到的比例差不多（cu 52 / 51 / 59%），
  这时量分分不出真假，却把一半能开到的针判成 ❌。两年回放：真针判 ❌ 少一半左右，改判的那些扣费后还略赚。cu 不放：救回来的针每手 3.1 档，被 3.3 档手续费吃掉。
  10-31 加 br、rb、hc、ao（上期所两年回放：分析/2026-10-31/其余品种回放/小结.md 第 4 节）：真针判 ❌ 少三到四成，「说对」不降，改判的扣费后还赚；
  同时 ao 门槛 5 → 8（开盘复盘.NEEDLE_GATE）。sp、ss、ru 不放：放宽后改判回来的大多是假针，「说对」反而降。
  这七个品种也都是「重 ≥ 3 倍」最赚（每手扣费后 12–19 档，不重 1–4.5 档），首笔区间用两年种子、九成范围（FIT_Q_BY）。
薄大（2026-10-30，sc 两年 L2 回放：分析/2026-10-26/腿2控价/小结.md 第 12、14 节），csv 的「薄大」：
  腿2（主力）要吃那边（针往上 = 价差空单 = 买腿2 → 卖盘；针往下 → 买盘）第二档离第一档 ≥ 5 档（他定的「控价大」），
  而且那边五档量不到平时（同场次前 40 次开盘、两边五档量平均的中位数；sc 两年回放种子 + 实盘）→ 判 ✅▲ 时记「薄大」。
  sc 两年 17 次，腿2 同时打 4 手约打平、腿2 晚半秒 −8 万，跟「重」一起出现时也是亏的，所以浮层上「薄大」顶替「重」那一串。
  只在 BOOK_SHOW 的品种（sc）判：nr、fu、bu、lu 回放里薄大不亏（bu 反而最赚），不加。所有格子的台阶、五档量、平时都记进 csv 攒着。

结果：数据/开盘日期_时间/竞价判断.csv（开盘复盘对答案用）、竞价判断/开盘日期_时间.html（网页），
      数据/开盘日期_时间/竞价判断.json（给浮层读）。开盘后 1 分钟（21:01、9:01）标签自动消失。

手动跑（在本文件夹里）：
  python 竞价判断.py                          判断下一次开盘（只在开盘前 1.5–10 分钟里跑，加 --force 不管时间）
  python 竞价判断.py --replay 2026-10-21_2100   回放：用存好的 tick 算那次开盘，结果放「复盘数据/回放/」，不碰正式的；
                                              标签照样贴在博易云上 60 秒（--hold 改秒数）
  --no-overlay  不贴标签，只写文件
"""
import argparse
import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOG_FILE = HERE / "运行日志.txt"
if sys.stdout is None:  # 任务计划用 pythonw 运行，没有控制台，输出写进运行日志
    sys.stdout = sys.stderr = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
else:  # 手动跑、输出接到管道里时按 GBK 编码，✅ ▲ 这类印不出来就换成 ?，不报错
    for _f in (sys.stdout, sys.stderr):
        try:
            _f.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

import 天勤行情 as tick  # noqa: E402  天勤账号（不读出来）、分钟线与 30 秒均价昨收（保留别名 tick 兼容旧测试）
import 开盘基础 as rv  # noqa: E402  门槛、最小变动价位、读 tick、网页样式
import 开盘时段 as pre  # noqa: E402  下一次开盘、这次有没有开盘
from 看板配置 import board_and_list
import 看板配置 as fl  # noqa: E402  看板.txt
import 出界 as ob  # noqa: E402  出界（11-15）：竞价价差有没有冲出近 40 节昨收价差范围

import pandas as pd  # noqa: E402

from 竞价规则 import (  # noqa: E402,F401  判断规则、首笔区间、换月/薄大/腿2标记权威实现（重导出兼容旧脚本）
    BIG, BOOK_SEED, BOOK_SHOW, CLOSE_OUT, CSV_COLS, CSV_NAME, DELIVERY_SKIP, FAR, FEE_SKIP,
    FIT, FIT_MIN, FIT_N, FIT_Q, FIT_Q_BY, HALF, HALF_BY, HEAVY, HEAVY_SHOW, HOLD_HI, HOLD_LO,
    JSON_NAME, KINDS, LEG2_ALWAYS, LEG2_STRONG, LEVELS, MIX, MIX_RATIO, NEAR, RATIO_HI, RATIO_LO,
    RELAX, RET_DEFAULT, RET_KIND_N, RET_MIN, RET_N, ROLL_ALL, ROLL_DAYS, ROLL_OFF, ROLL_SHRINK,
    ROLL_VOL, SAY, SEED, SLACK, SMALL, SYMBOL, TAG_STYLE, THIN_MIN, THIN_N, THIN_STEP,
    axes, book_norm, book_of, decimals, delivery_legs, evaluate, fit_note, fit_range, five_avg,
    first_range, grouped, half_of, half_up, judge, leg2_book, leg2_slow, leg2_strong, leg2_times,
    oi_ratio, price, qreg, range_fit, read_live, replay_pair, retention, review_cols, roll_conds,
    roll_label, sizing_facts, snap_from_ticks, snap_out, tags_of, trade_day,
)

PAGE_DIR = HERE / "竞价判断"  # 每次开盘的网页：竞价判断/2026-10-23_2100.html
REPLAY_DIR = rv.REVIEW / "回放"
# ---- 实盘的时间 ----
SHOW = 60  # 标签开盘后再留 60 秒
EARLIEST, LATEST = timedelta(minutes=10), timedelta(seconds=90)  # 开盘前 10 分钟以内、HH:58:30 以前才跑
AUCTION = tick.AUCTION  # 竞价那张快照在开盘前一分钟里（20:59:00.5）
SUBSCRIBE_STOP = timedelta(seconds=100)  # 离开盘 100 秒（HH:58:20）还没订阅上的合约不再逐个试，留时间重连、按时写结果（11-09）
GIVE_UP = timedelta(seconds=20)  # HH:59:40 还没收到竞价快照，就当这次没开盘
SETTLE = 3  # 第一张竞价快照到了以后，最多再等 3 秒等其余的
CLOSE_BY = timedelta(seconds=20)  # 取 30 秒均价要的 tick 最晚等到竞价前 20 秒（HH:58:40），没到的合约昨收退回收盘快照（11-08 审查）
CLOSE_AVG = tick.CLOSE_AVG  # 昨收 = 上一节收盘前 30 秒成交均价；0 = 回到最后一笔
NTP = ("ntp.aliyun.com", "ntp.tencent.com", "cn.pool.ntp.org")  # 问标准时间（10-23 晚发现这台电脑的时钟慢了 14.7 秒）
CLOCK_WARN = 3  # 电脑时钟差 3 秒以上，提示里说一声


# ---------- 快照 ----------

num = rv.num
when = tick.when
before_of = tick.before_of
prefetch_ticks = tick.prefetch_ticks


def before_from_ticks(api, s: str, o: datetime) -> dict | None:
    return tick.before_from_ticks(api, s, o, auction=AUCTION)


def snap_from_quote(q, before: dict, o: datetime, carry: bool = False) -> dict:
    """实盘：竞价那张快照。夜盘开盘是新的交易日，成交量从 0 算起，成交量就是竞价手数；
    日盘开盘、前面有夜盘的（carry），成交量接着夜盘累计，要减掉竞价前的。竞价前那张可能是夜盘收盘那张，
    也可能是开盘前几分钟交易所又推的一张（8:5x，10-23 晚夜盘就有合约是这样），两种都要减。"""
    vol = num(q.volume) or 0
    bt = before.get("时间")
    if (carry and bt is not None and (bt.hour >= 20 or bt.hour < 3 or bt.date() == o.date())
            and before.get("成交量") is not None and vol >= before["成交量"]):
        vol -= before["成交量"]
    oi = num(q.open_interest)
    chg = oi - before["持仓"] if oi is not None and before.get("持仓") is not None else None
    return {"时间": when(q.datetime), "竞价价": num(q.last_price) if vol > 0 else None, "竞价手数": vol, "持仓": oi,
            "持仓变化": chg, "买一": num(q.bid_price1), "卖一": num(q.ask_price1),
            "买一量": num(q.bid_volume1), "卖一量": num(q.ask_volume1),
            **{f"{w}{k}{x}": num(getattr(q, f"{a}_{y}{k}", None)) for k, _ in LEVELS
               for w, a in (("买", "bid"), ("卖", "ask")) for x, y in (("价", "price"), ("量", "volume"))}}


def close_avg(api, s: str, o: datetime, n: int = None, df: pd.DataFrame = None):
    return tick.close_avg(api, s, o, n=CLOSE_AVG if n is None else n, df=df, auction=AUCTION)


def close_of(api, s: str, before: dict, o: datetime, df: pd.DataFrame = None, late: bool = False):
    return tick.close_of(api, s, before, o, df=df, late=late, close_avg_sec=CLOSE_AVG)


# ---------- 输出 ----------

def put(f: Path, data: dict) -> None:
    """写给浮层的 json：先写临时文件再换过去，浮层不会读到写了一半的。"""
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for _ in range(50):
        try:
            os.replace(tmp, f)
            return
        except PermissionError:  # 浮层正好在读
            time.sleep(0.02)
    print(f"{f.name} 一直写不进去（被占用）")


def result_json(rows: list, state: dict, note: str, page: Path) -> dict:
    from 色块规则 import RULE_VERSION
    from 运行配置 import PROFILE
    return state | {"状态": "结果", "红": False, "提示": note, "网页": str(page), "规则版本": RULE_VERSION, "运行版本": PROFILE,
                    "组合": {r["组合"]: {"档": r["档"], "符号": r["符号"], "文字": r["文字"], "盘口": book_of(r), "标记": tags_of(r), "腿2倍": leg2_times(r), "色块输入": sizing_facts(r).to_dict()}
                           for r in rows}}


def counts(rows: list) -> str:
    return "、".join(f"{SYMBOL[k]} {n}" for k in KINDS if (n := sum(r["档"] == k for r in rows)))


def overseas(folder: Path) -> dict:
    """开盘预估 20:53 记下的外盘涨跌（预估.csv），网页上对照看；{组合: 文字}。"""
    df = rv.read_csv(folder / "预估.csv")
    if df is None:
        return {}
    return {r["组合"]: f"{rv.fmt(r['外盘涨跌%'], 2, plus=True)}% {r['外盘方向']}·{r['分档']}"
            for _, r in df.iterrows() if num(r.get("外盘涨跌%")) is not None}


def history_table() -> str:
    """过去判断过的（开盘复盘.csv 的 59分判断 对 针真假）：判成什么、实际开成什么。"""
    rec = rv.read_csv(rv.REC_FILE)
    if rec is None or "59分判断" not in rec:
        return "<p class='note'>还没有对过答案的开盘（开盘复盘.py 下次跑完就有）。</p>"
    s = rec[rec["59分判断"].isin(["真", "半真", "假"]) & rec["针真假"].isin(["真", "半真", "假", "反向"])]
    if not len(s):
        return "<p class='note'>还没有对过答案的开盘。</p>"
    rows = []
    for src in ("实盘", "回放"):
        for k in ("真", "半真", "假"):
            g = s[(s["判断来源"] == src) & (s["59分判断"] == k)]
            if len(g):
                c = {x: int((g["针真假"] == x).sum()) for x in ("真", "半真", "假", "反向")}
                inside = g["首笔在区间里"].isin(["是", "否"])
                rows.append([src, f"{SYMBOL[k]} {k}", len(g), c["真"], c["半真"], c["假"], c["反向"],
                             f"{(g['首笔在区间里'] == '是').sum()} / {inside.sum()}", rv.small(g["开盘"].nunique())])
    return rv.table(["来源", "判成", "根数", "实际真", "半真", "假", "反向", "首笔在区间里", "样本"], rows)


def build_page(rows: list, o: datetime, info: dict) -> str:
    ov = info.get("外盘", {})
    css = (".k{font-weight:700;font-size:16px}.k真{color:#2eaa50}.k半真{color:#f5a623}.k假{color:#eb4646}"
           ".k没针,.k不判断{color:var(--muted)}.why{display:block;white-space:normal;text-align:left;min-width:300px;max-width:560px}")
    body = [f"<style>{css}</style><h1>竞价判断 {o:%Y-%m-%d %H:%M}（{rv.session_of(o)}{'，回放' if info['回放'] else ''}）</h1>",
            f"<p class='meta'>{rv.esc(info['说明'])}。{counts(rows)}</p>",
            "<p class='note'>✅ 大概率整根开到针附近（真）；▲ 大概率开不到整根、但离昨收有段距离（半真）；❌ 大概率假；○ 没针；？ 不判断。"
            + ("有一条腿已进交割月（按这次开盘所属交易日的月份，夜盘算下一个交易日）的格子一律 ？ 不判断、浮层贴灰框「交割月」（11-10 起：规则没在交割月腿上验过）。"
               if DELIVERY_SKIP else "") +
            "定了门槛的品种都用混合版（2026-10-24 从 sc 两年回放定的，同一晚推到所有品种；只有 sc、nr、lu 用两年回放验过）；"
            "都只是线索，每次开盘后在开盘复盘的规则五里对答案。</p>"]
    order = {k: i for i, k in enumerate(("真", "半真", "假", "不判断", "没针"))}
    tab = []
    for r in sorted(rows, key=lambda r: order[r["档"]]):
        t = r["一档"]
        v1 = r.get("v1档")
        sym = r["符号"] + (f"<br><span class='note'>v1 {SYMBOL[v1]}</span>" if v1 and v1 != r["档"] else "")
        tab.append([rv.Raw(f"<span class='k k{r['档']}'>{sym}</span>"), r["组合"],
                    f"{price(r.get('首笔下沿'), t)} ~ {price(r.get('首笔上沿'), t)}" if r.get("首笔下沿") is not None else "",
                    price(r.get("猜首笔"), t / 10), price(r.get("近"), t / 10), price(r.get("首笔半"), t / 10), price(r.get("远档"), t / 10), r.get("两层手数") or "",
                    price(r.get("昨收价差"), t), price(r.get("针"), t),
                    f"{rv.fmt(r.get('针偏几档'), 1, plus=True)}（门槛 {r['门槛']}）" if r.get("门槛") else rv.fmt(r.get("针偏几档"), 1, plus=True),
                    rv.fmt(r.get("冷门腿竞价占持仓‰"), 2), rv.fmt(r.get("冷门腿竞价持仓变化"), 0, plus=True),
                    price(r.get("立刻能卖"), t), price(r.get("立刻能买"), t),
                    f"{r['托住几成'] * 100:.0f}%" if r.get("托住几成") is not None else "",
                    rv.fmt(r.get("立刻能成交几倍门槛"), 1), rv.fmt(r.get("合计"), 0, plus=True),
                    f"{rv.fmt(r['腿1跳空档'], 1, plus=True)} / {rv.fmt(r['腿2跳空档'], 1, plus=True)}" if r.get("腿1跳空档") is not None else "",
                    f"交割月（{r['交割月']}，不判断，浮层贴灰框）" if tags_of(r) == [["交割月", TAG_STYLE["交割月"]]] else
                    ("薄大" + (f"（顶替 {r['重仓标记']}）" if r.get("重仓标记") else "")) if r.get("薄大") == "薄大" else
                    (r["重仓标记"] + ("" if r.get("品种") in HEAVY_SHOW else "（浮层不贴，只记录）")) if r.get("重仓标记") else
                    "不重（手续费贵，浮层贴灰框）" + ("、腿2秒进" if LEG2_ALWAYS and leg2_slow(r) else "") if r.get("不重") == "不重" else
                    "小针（针没出门槛、盘口托得远，浮层贴青框、色块小）" + ("、腿2秒进" if LEG2_ALWAYS and leg2_slow(r) else "") if r.get("小针") == "小针" else
                    ("腿2秒进！（主力动得少、腿2 自己跳 ≥ 2 倍门槛）" if leg2_strong(r) else "腿2秒进（主力动得少）") if LEG2_ALWAYS and leg2_slow(r) else "",
                    ov.get(r["组合"], ""), rv.Raw(f"<span class='why'>{rv.esc(r.get('理由', ''))}</span>")])
    body.append(rv.table(["", "组合", "首笔区间", "猜首笔", "近（历史对照）", "首笔估（原首笔半）", "远档（历史对照）", "两层手数", "昨收价差", "针", "针偏几档", "冷门腿竞价占持仓‰", "竞价后持仓变化",
                          "立刻能卖", "立刻能买", "托住针", "立刻能成交几倍门槛", "合计", "跳空档 腿1 / 主力", "重仓标记", "外盘", "理由"], tab))
    mixed = "，".join(f"{'、'.join(ps)} 系数 {k}" for k, ps in grouped(MIX).items())
    fits = list(dict.fromkeys(f"{r['品种']}：{r['区间依据']}" for r in rows if r.get("区间依据") and r.get("保留比例依据") is None))
    olds = list(dict.fromkeys(r["保留比例依据"] for r in rows if r.get("保留比例依据")))
    body.append("<h2>怎么判断的</h2><p class='note'>先挑 ❌：竞价量分 + 盘口分，合计 ≤ −1 就是 ❌。"
                f"竞价量分：冷门腿（开盘前持仓少的那条腿）竞价手数 ÷ 开盘前持仓，≥ {RATIO_HI}‰ 得 +1，< {RATIO_LO}‰ 得 −1；"
                "竞价后持仓减少超过竞价手数一半（竞价里平仓为主），竞价量再大也算 −1。"
                "盘口分：针往上看「立刻能卖」的价差（腿1买一 − 腿2卖一），针往下看「立刻能买」（腿1卖一 − 腿2买一），"
                f"它离昨收价差的距离是针的几成：≥ {HOLD_HI * 100:.0f}% 得 +1，{HOLD_LO * 100:.0f}%–{HOLD_HI * 100:.0f}% 得 0，"
                f"< {HOLD_LO * 100:.0f}% 得 −1。盘口缺一边（多半是涨跌停锁住）时，光凭竞价量分不判 ❌；"
                f"立刻能成交那边偏出门槛 {HEAVY:g} 倍以上也不判 ❌（sc、nr、lu 两年回放里这样被判 ❌ 的 5 根全开到了门槛外）；"
                f"{'、'.join(RELAX)} 只是竞价量分 −1、盘口分 0 时也不直接判 ❌，交给下面猜首笔（10-31 有色和 br rb hc ao 两年回放：冷门腿竞价量本来就少，这时量分分不出真假）。</p>"
                f"<p class='note'>剩下的：混合版（{mixed}）猜首笔 = 昨收价差 + 系数 ×（立刻能成交那边 − 昨收价差），"
                "按针真假的定义分：离针 1 档以内或更远 → ✅，偏出门槛 → ▲，在门槛以内或往反方向偏 → ❌；"
                f"差门槛（{'，'.join(f'{chr(12289).join(ps)} {k} 档' for k, ps in grouped(SLACK).items())}）以内的也算 ▲，不判 ❌（真针判成 ❌ 最怕）。"
                "盘口缺一边时按 v1：针不到门槛的 "
                f"{BIG} 倍 → ✅，否则 ▲。混合版的格子上，v1 判得不一样时符号下面小字写着 v1 的。"
                f"浮层只写「首笔估」（11-09 起）= 首笔半；表里的「近」= 昨收价差 + {NEAR:g} ×（猜首笔 − 昨收价差），只作对照。"
                f"首笔半 = 昨收价差 + {HALF:g} ×（猜首笔 − 昨收价差），{'、'.join(HALF_BY)} 是 1/3（10-31 有色两年回放：挂近一点成交多、更赚）。"
                "远档 = 昨收价差 + 远档系数 ×（猜首笔 − 昨收价差），每组挂两张单（首笔半 + 远档，手数见「两层手数」）："
                + "，".join(f"{p} {k:g}（{a}+{b}）" for p, (k, a, b) in FAR.items())
                + "（11-02 夜定，两年回放：进单率不少、比只挂首笔半多赚，见 分析/2026-11-02/挂单远近与波动/各品种挂法_新止盈.md）。</p>"
                "<p class='note'>首笔区间："
                + (f"有两年回放或攒够 60 次开盘的品种用分位回归——{rv.esc('；'.join(fits))}。" if fits else "")
                + ("还没攒够的品种：竞价后盘口立刻能成交的价差（两头各放 1 档），和「昨收价差 + 针变化 × 过去首笔保留针几成的八成范围」"
                   f"合在一起，这次的保留比例：{rv.esc('；'.join(olds))}（每组用的见 csv）。" if olds else "")
                + "</p>"
                f"<p class='note'>重仓标记（2026-10-24 晚，sc、nr、lu 两年回放）：立刻能成交那边偏出门槛 {HEAVY:g} 倍以上记「重X.X」（几倍门槛，"
                "3 倍以上更强）；主力（腿2）竞价跳空比腿1 小，加「腿2秒进」（腿2 晚两秒才进多半亏，10.8 那种）；"
                f"冷门腿竞价不到持仓 {RATIO_LO}‰，加「量少」（开盘第一个半秒能成交的手数只有其他大机会的一半到三分之二）。"
                f"浮层上只在 {'、'.join(HEAVY_SHOW)} 的跨月格子贴，别的品种只记在这里和 csv。"
                f"{'、'.join(FEE_SKIP)} 手续费贵（一组开平约 3.3 档），判 ✅▲ 但不重时贴灰框「不重」（两年回放不重的扣费后每手约 1 档、腿2 晚半秒就亏）。"
                "都只是线索，不是买卖建议。</p>"
                f"<p class='note'>薄大（2026-10-30，sc 两年回放）：腿2 要吃那边（针往上看卖盘、往下看买盘）第二档离第一档 ≥ {THIN_STEP} 档，"
                f"而且那边五档量不到平时（同场次前 {THIN_N} 次开盘两边五档量平均的中位数），判 ✅▲ 时记「薄大」，浮层上顶替「重」。"
                "sc 两年 17 次：腿2 同时约打平、腿2 晚半秒多半亏。只判 " + "、".join(BOOK_SHOW) + "；只是线索，不是买卖建议。</p>")
    body.append("<h2>过去判得准不准</h2>" + history_table())
    return rv.page(f"竞价判断 {o:%m-%d %H:%M}", "".join(body))


def write_outputs(rows: list, o: datetime, folder: Path, page: Path, info: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).reindex(columns=CSV_COLS).to_csv(folder / CSV_NAME, index=False, encoding="utf-8-sig")
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(build_page(rows, o, info), encoding="utf-8")


def start_overlay(jf: Path):
    """浮层单独一个进程（pythonw，不弹黑窗口）；它看 json 的「显示到」自己关。"""
    exe = Path(sys.executable).with_name("pythonw.exe")
    exe = exe if exe.exists() else Path(sys.executable)
    return subprocess.Popen([str(exe), str(HERE / "竞价浮层.py"), "--json", str(jf)], cwd=HERE,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def wait_overlay(proc) -> None:
    if proc is None:
        return
    try:
        proc.wait(timeout=fl.LIFE + 30)
    except subprocess.TimeoutExpired:
        print("浮层到时间还没关（它自己最多开 10 分钟）")




# ---------- 回放 ----------

def replay(name: str, overlay: bool, hold: float) -> None:
    folder = rv.DATA / name
    o = datetime.strptime(name, "%Y-%m-%d_%H%M")
    files = sorted(folder.glob("价差_*.csv"))
    if not files:
        print(f"{folder} 里没有 tick（价差_*.csv），回放不了")
        return
    have = [tuple(f.stem[len("价差_"):].split("-")) for f in files]
    board = [p for p in board_and_list() if p in have]
    pairs = board + [p for p in have if p not in board]
    closes = rv.load_closes(folder, rv.read_csv(folder / "预估.csv"))
    symbols = list(dict.fromkeys(s for pr in pairs for s in pr))
    snaps = {s: snap_from_ticks(rv.read_ticks(folder / f"{s}.csv"), o) for s in symbols}
    cl = {s: closes.get(s, {}).get("收盘价") for s in symbols}
    tk = {s: closes.get(s, {}).get("最小变动价位") for s in symbols}
    rows = evaluate(o, pairs, snaps, cl, tk, rv.read_csv(rv.REC_FILE), "回放")
    out = REPLAY_DIR / name
    page = out / "竞价判断.html"
    write_outputs(rows, o, out, page, {"回放": True, "外盘": overseas(folder),
                                       "说明": f"回放：用 数据/{name}/ 里存的 tick 算的，{datetime.now():%Y-%m-%d %H:%M} 算"})
    for r in rows:
        print(f"{r['符号']} {r['文字']}　｜ {r.get('理由', '')}")
    print(f"{counts(rows)}；写好 {page}")
    jf = out / JSON_NAME  # 不贴标签也写（竞价浮层.py --mock 用它画示意图）
    until = datetime.now() + timedelta(seconds=hold)
    state = {"开盘": f"{o:%Y-%m-%d %H:%M}", "显示到": f"{until:%Y-%m-%d %H:%M:%S}"}
    put(jf, result_json(rows, state, f"竞价判断 回放 {o:%m-%d %H:%M}（{hold:.0f} 秒后消失）", page))
    if overlay:
        print(f"标签贴在博易云上，{hold:.0f} 秒后消失")
        wait_overlay(start_overlay(jf))


# ---------- 实盘 ----------

def clock_offset() -> tuple[float | None, str]:
    """这台电脑的时钟比标准时间慢几秒（正数 = 慢；交易所时间 ≈ 电脑时间 + 它）。问网上的时间服务器（NTP），
    一个问不到换下一个，都问不到返回 (None, "")。只是问一下，不改电脑的时钟。"""
    import socket
    import struct
    for host in NTP:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(1.5)
                t0 = time.time()
                s.sendto(b"\x1b" + bytes(47), (host, 123))
                data = s.recv(48)
                t1 = time.time()
            sec, frac = struct.unpack("!II", data[40:48])
            off = sec - 2208988800 + frac / 2 ** 32 - (t0 + t1) / 2
            # 服务器自己没对准（第 0 层、第 16 层以上、「没同步」标记）或差出一小时以上：不信，换下一个
            if 1 <= data[1] <= 15 and data[0] >> 6 != 3 and sec and abs(off) < 3600:
                return off, host
        except (OSError, struct.error, IndexError):
            continue
    return None, ""


def clock_note(skew: float) -> str:
    return f"电脑时钟{'慢' if skew > 0 else '快'} {abs(skew):.0f} 秒，记得同步" if abs(skew) >= CLOCK_WARN else ""


def connect_until(o: datetime, jf: Path, state: dict, clock):
    """连天勤：连不上每 5 秒重试一次，到 HH:59:30 为止（开盘tick.connect 每分钟才重试一次，这里等不起）。clock() = 标准时间的现在。"""
    stop, n = o - timedelta(seconds=30), 0
    while True:
        n += 1
        try:
            return tick.TqApi(auth=tick.load_auth(), disable_print=False)  # 11-09：天勤自己的通知（连接建立 / 断开等）写进运行日志，出事有线索
        except Exception as e:
            print(f"第 {n} 次连天勤失败：{type(e).__name__} {e}")
            put(jf, state | {"状态": "等待", "红": True, "提示": f"竞价判断：连不上天勤，重试中（{clock():%H:%M:%S}）"})
            if clock() + timedelta(seconds=5) >= stop:
                raise
            time.sleep(5)


class NoQuotes(RuntimeError):
    """连上了天勤，但重连一次后还是一个合约的行情都没来。"""


def subscribe(api, symbols: list, stop: datetime, clock) -> tuple[dict, dict]:
    """订阅行情，返回 (quotes, missing)：先一次全订；不行再逐个试（一个合约有毛病不拖累别的）。
    11-09：逐个试原来没有总时限，天勤不回话时每个合约等 30 秒，几十个合约能卡过开盘、把任务计划占住，下一场被跳过。
    现在过了 stop 就不试了；第一个就超时、一个都没成，说明是天勤没回话，再试别的也一样，直接回去让上面重连。"""
    try:
        return dict(zip(symbols, api.get_quote_list(symbols))), {}
    except Exception as e:
        print(f"一次订阅 {len(symbols)} 个合约没成：{type(e).__name__} {e}")
    quotes, missing = {}, {}
    for s in symbols:
        if clock() >= stop:
            missing[s] = "来不及订阅"
            continue
        try:
            quotes[s] = api.get_quote(s)
        except Exception as e:
            missing[s] = "订阅不了"
            print(f"{s} 订阅不了：{type(e).__name__} {e}")
            if type(e).__name__ == "TqTimeoutError" and not quotes:
                return quotes, missing | {x: "天勤没回话，没试" for x in symbols if x not in missing}
    return quotes, missing


def live(o: datetime, pairs: list, jf: Path, state: dict, page: Path, skew: float = 0.0) -> tuple[list, dict] | None:
    """连天勤、记下竞价前的状态和昨收、等竞价快照、算，算好马上交给浮层（断开天勤之前）。
    skew = 电脑时钟慢几秒：时间都按标准时间（≈ 交易所时间）算、记。返回 (每组一行, 时间记录)；这次没开盘返回 None。"""
    def clock():
        return datetime.now() + timedelta(seconds=skew)

    note = clock_note(skew)
    api = connect_until(o, jf, state, clock)
    log = {"连上": clock()}
    try:
        cal = api.get_trading_calendar(start_dt=(o - timedelta(days=20)).date(), end_dt=(o + timedelta(days=20)).date())
        days = {d.date() for d in cal[cal["trading"]]["date"]}
        if not pre.has_opening(o, days):
            print("交易日历显示这次没有开盘（周末、节假日或节前一晚）")
            return None
        # 日盘开盘：上一个交易日晚上有没有夜盘（有的话成交量接着夜盘累计；节后第一天没有夜盘，从 0 算起）
        prev = max((d for d in days if d < o.date()), default=None)
        carry = o.hour < 12 and prev is not None and pre.has_opening(datetime.combine(prev, datetime.min.time()).replace(hour=21), days)
        symbols = list(dict.fromkeys(s for pr in pairs for s in pr))
        stop = o - SUBSCRIBE_STOP
        quotes, missing = subscribe(api, symbols, stop, clock)
        if not quotes:  # 连上了但行情不来（有同事的电脑 11-03、11-09 各出过一次）：断开重连一次，多半能救回来
            print(f"{clock():%H:%M:%S} 一个合约都没订阅上，断开重连一次")
            put(jf, state | {"状态": "等待", "红": True, "提示": f"竞价判断：天勤没行情，重连一次（{clock():%H:%M:%S}）"})
            try:
                api.close()
            except Exception as e:
                print(f"断开出错（接着重连）：{type(e).__name__} {e}")
            api = connect_until(o, jf, state, clock)
            quotes, missing = subscribe(api, symbols, stop, clock)
        for s, q in list(quotes.items()):
            if q.expired:
                missing[s] = "已到期"
                del quotes[s]
        if not quotes:
            raise NoQuotes("天勤没行情（重连后还是一个合约都没订阅上）：" + "、".join(f"{s} {w}" for s, w in missing.items()))
        before, late = {}, []
        for s, q in quotes.items():
            t = when(q.datetime)
            if t is not None and t >= o - AUCTION:
                late.append(s)  # 连上时竞价快照已经到了
                try:
                    b = before_from_ticks(api, s, o)
                except Exception as e:
                    b = None
                    print(f"{s} 没取到竞价前的 tick：{type(e).__name__} {e}")
                if b:
                    before[s] = b
            else:
                before[s] = before_of(q)
        log["记下竞价前"] = clock()
        # 昨收、过去的开盘复盘在竞价前就准备好：有的合约昨收要联网取 1 分钟线（10-23 晚放在竞价后取，出结果晚了约 0.9 秒）
        closes, src = {}, {}
        until = max(o - AUCTION - CLOSE_BY, clock() + timedelta(seconds=3))
        dfs = prefetch_ticks(api, list(before), until, clock) if CLOSE_AVG else {}
        for s in before:
            closes[s], src[s] = close_of(api, s, before[s], o, dfs.get(s), clock() >= until)
        past = rv.read_csv(rv.REC_FILE)
        keys = {rv.product_of(a) if rv.product_of(a) == rv.product_of(b) else f"{rv.product_of(a)}-{rv.product_of(b)}" for a, b in pairs}
        for p in sorted(keys & set(FIT)):  # sc 首笔区间的系数也先算好（要 import scipy，约 1 秒；跨品种按 nr-ru 这样的名字）
            range_fit(past, o, p)
        for p in sorted({rv.product_of(s) for s in symbols} & set(BOOK_SHOW)):  # 薄大要的腿2「平时」盘口量也先算好
            book_norm(o, p)
        log["取好昨收"] = clock()
        print(f"连上天勤 {log['连上']:%H:%M:%S}，订阅 {len(quotes)} 个合约" + (f"（{len(late)} 个连上时竞价已经出来了）" if late else "")
              + f"，{log['取好昨收']:%H:%M:%S} 取好昨收"
              + (f"；{'、'.join(f'{s} {w}' for s, w in missing.items())}" if missing else ""))
        put(jf, state | {"状态": "等待", "红": False, "提示": f"竞价判断：等 {o - AUCTION:%H:%M}" + (f"（{note}）" if note else "")})
        got, first, end = {}, None, o - GIVE_UP
        while True:
            api.wait_update(deadline=time.time() + 0.5)
            now = clock()
            for s, q in quotes.items():
                if s not in got:
                    t = when(q.datetime)
                    if t is not None and o - AUCTION <= t < o:
                        got[s] = now
            if got and first is None:
                first = time.time()
            if len(got) == len(quotes) or (first and time.time() - first >= SETTLE) or now >= end:
                break
        if not got:
            print(f"到 {end:%H:%M:%S} 还没收到竞价快照，当这次没开盘")
            return None
        log["快照到"] = (min(got.values()), max(got.values()))
        lag = sorted((got[s] - when(quotes[s].datetime)).total_seconds() for s in got if when(quotes[s].datetime))
        if lag:
            log["晚到"] = lag[len(lag) // 2]  # 按标准时间，快照比它自己标的时间晚到几秒（中位数；时间戳以半秒为单位，可能是负的）
        for s in quotes:
            if s not in got:
                missing[s] = "没收到竞价快照"
            elif s not in before:
                missing[s] = "没取到竞价前的状态"
        snaps = {s: snap_from_quote(quotes[s], before[s], o, carry) for s in got if s in before}
        ticks = {s: num(q.price_tick) for s, q in quotes.items()}
        rows = evaluate(o, pairs, snaps, closes, ticks, past, "实盘", missing, ob.read_cache(o))
        short = {s.split(".")[-1]: v for s, v in src.items()}  # 结果行里的腿是 ag2612，src 的键是 SHFE.ag2612（11-08 审查：原来永远对不上）
        for r in rows:
            r["昨收来源"] = "/".join(short.get(r.get(n), "") for n in ("腿1", "腿2"))
        log["算好"] = clock()
        for r in rows:
            r["算好时间"] = f"{log['算好']:%H:%M:%S.%f}"[:-3]
        put(jf, result_json(rows, state, f"竞价判断 {log['算好']:%H:%M:%S}（{o + timedelta(seconds=SHOW):%H:%M} 消失）"
                            + (f"；{note}" if note else ""), page))
        log["交给浮层"] = clock()
        other = sorted({v for v in src.values()} - {f"{CLOSE_AVG}秒均价" if CLOSE_AVG else "收盘快照"})
        if other:
            log["昨收"] = f"有的合约昨收用的{'、'.join(other)}"
        return rows, log
    finally:
        t = time.time()
        try:
            api.close()
        except Exception as e:  # 判断已经算好、浮层已经贴上：断开出错只记一笔，不能把结果冲掉（11-05 审查）
            log["断开出错"] = f"{type(e).__name__}: {e}"
        log["断开"] = clock()
        log["断开用时"] = time.time() - t


def run_live(force: bool, overlay: bool) -> None:
    off, host = clock_offset()
    skew = off or 0.0
    now = datetime.now() + timedelta(seconds=skew)  # 按标准时间（电脑时钟不准也不影响）
    o = pre.next_opening(now)
    print(f"\n===== {now:%Y-%m-%d %H:%M:%S} 竞价判断：{o:%m-%d %H:%M} 开盘 =====")
    print(f"电脑时钟比标准时间{'慢' if skew > 0 else '快'} {abs(skew):.1f} 秒（问的 {host}），下面的时间都是标准时间"
          if off is not None else "没问到标准时间（NTP），按电脑时钟算")
    if not force and not (LATEST <= o - now <= EARLIEST):
        print("不在开盘前 1.5–10 分钟里，不跑（要跑加 --force）")
        return
    if o.weekday() >= 5:  # 周六、周日没有开盘（周五晚上的夜盘算下周一的，那天是星期五）
        print("周末，没有开盘")
        return
    name = f"{o:%Y-%m-%d_%H%M}"
    folder, page = rv.DATA / name, PAGE_DIR / f"{name}.html"
    folder.mkdir(parents=True, exist_ok=True)
    jf = folder / JSON_NAME
    # 浮层按电脑时钟看「显示到」，所以减掉时钟差；「时差」给浮层算开盘那几秒（那几秒不截屏）
    state = {"开盘": f"{o:%Y-%m-%d %H:%M}", "时差": round(skew, 2),
             "显示到": f"{o + timedelta(seconds=SHOW - skew):%Y-%m-%d %H:%M:%S}"}
    note = clock_note(skew)
    put(jf, state | {"状态": "等待", "红": False, "提示": f"竞价判断：等 {o - AUCTION:%H:%M}（正在连天勤{'；' + note if note else ''}）"})
    proc = start_overlay(jf) if overlay else None
    if ob.ON:  # 出界区间：连天勤之前另开进程取 5 分钟线（平时 7 秒，最多等 30 秒），没算成就用 数据/ 里记下的昨收价差
        ob.run_prep(name)
    if ROLL_ALL:  # 换月要上一交易日的成交量：后台补下上期所每日行情（同事版没有 17:30 仓储取数），不耽误连天勤；59 分时没下完就用已有的
        import threading
        import 主力表 as zl

        def _fetch():
            try:
                res = zl.ensure(o)
                ds, why = zl.ref_day(o)
                tried = "；".join(f"{d} {st}" for d, st in res.items())
                print(f"换月用的每日行情：用 {ds}" if ds else f"换月用的每日行情缺：{why}（换月 B、C 会记成未知）",
                      (f"（这次试了：{tried}）" if tried else "（本来就齐）"), flush=True)
            except Exception as e:
                print(f"换月用的每日行情没下成（不影响判断，只是换月少看成交量那两条）：{type(e).__name__} {e}", flush=True)
        threading.Thread(target=_fetch, daemon=True).start()
    try:
        res = live(o, board_and_list(), jf, state, page, skew)
        if res is None:
            put(jf, state | {"状态": "没开盘"})
        else:
            rows, log = res
            a, b = log["快照到"]
            shown = log["交给浮层"]
            write_outputs(rows, o, folder, page, {"回放": False, "外盘": overseas(folder),
                                                  "说明": f"实盘：竞价快照 {a:%H:%M:%S.%f}"[:-3] + f" 到，{log['算好']:%H:%M:%S} 算好"
                                                          + (f"；{log['昨收']}" if "昨收" in log else "")})
            print(f"{counts(rows)}；快照 {a:%H:%M:%S.%f}"[:-3] + f"–{b:%H:%M:%S.%f}"[:-3]
                  + f" 到，{log['算好']:%H:%M:%S.%f}"[:-3] + f" 算好，{shown:%H:%M:%S.%f}"[:-3] + " 交给浮层，"
                  + f"{log['断开']:%H:%M:%S} 断开天勤（用了 {log['断开用时']:.1f} 秒）；网页 {page}"
                  + (f"；断开时出错（不影响结果）：{log['断开出错']}" if "断开出错" in log else "")
                  + (f"；快照到达 − 快照上的时间 = {log['晚到']:+.2f} 秒" if "晚到" in log else "")
                  + (f"；{log['昨收']}" if "昨收" in log else ""))
            for r in rows:
                print(f"  {r['符号']} {r['文字']}")
    except Exception as e:
        import traceback
        print(f"竞价判断出错：{type(e).__name__} {e}\n{traceback.format_exc()}")
        why = "天勤没行情（重连也没用）" if isinstance(e, NoQuotes) else f"竞价判断出错（{type(e).__name__}）"
        put(jf, state | {"状态": "出错", "红": True, "提示": f"{why}，这次没有判断，看运行日志"})
    wait_overlay(proc)
    print(f"===== {datetime.now() + timedelta(seconds=skew):%H:%M:%S} 竞价判断结束 =====")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--replay", help="回放：数据/ 里的开盘文件夹名，如 2026-10-21_2100")
    p.add_argument("--force", action="store_true", help="不管离开盘多久都跑")
    p.add_argument("--no-overlay", action="store_true", help="不贴标签，只写文件")
    p.add_argument("--hold", type=float, default=60, help="回放时标签留几秒")
    a = p.parse_args()
    if a.replay:
        replay(a.replay, not a.no_overlay, a.hold)
    else:
        run_live(a.force, not a.no_overlay)


if __name__ == "__main__":
    main()
