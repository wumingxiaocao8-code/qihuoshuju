"""布伦特分月：每天把洲际布伦特最近几个月份的 1 分钟线攒进本地（11-15 建）。

为什么要攒：东方财富免费 1 分钟线只留最近 5 个交易日，合约一到期就整个下架，不存就永远攒不起来。
攒来干什么：以后重跑 11-10 那份「布伦特月差对 sc、fu 首笔有没有用」（测试/2026-11-10_布伦特月差对首笔/小结.md），
           那次只有 27 次开盘，要攒到约 120 次开盘（约 2027 年 2 月中）再看。现在没有任何线上脚本读这里的数据。

取什么：东方财富市场 112（洲际交易所）里挂着的布伦特分月合约（B + 年份两位 + 月份字母，如 B27F = 2701），
       按到期先后取最近 MONTHS 个（不要 B00Y 当月连续）。合约到期下架后自动往后换，不用改代码。
       东方财富列表取不到时，按日期自己算代码（布伦特 X 月合约在 X−2 月最后一个工作日到期）。
存在哪：数据/布伦特分月/B27F.csv 等，一个合约一个文件，列：时间, 开, 收, 高, 低, 成交量。
       时间是北京时间、这一分钟结束的时刻（和 外盘涨跌.py 的分钟线一样）；往日的「开」东方财富给 0，照存；
       没成交的分钟也有一行（成交量 0），以后算的时候只用有成交的。同一分钟只留一条，以这次取到的为准。
       取数日志.txt 每次一行。数据/ 已在 .gitignore 里，不上传。
什么时候跑：任务计划「仓储取数」17:30 跑 开盘预估.py --prep 时顺带跑（日内区间之后、futures_brief stock 之前，约 10 秒）。
           取不到只写日志，不影响仓储和开盘；电脑几天没开也没事，5 个交易日内补跑都还取得到。

单独运行（在本文件夹里，用原版 Python）：python 布伦特分月.py
                                        python 布伦特分月.py --导入 某文件夹   把旧的「东方财富_1分_B27F.csv」这类文件并进来
"""
import argparse
import csv
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import 外盘数据 as wp  # noqa: E402  只用 get_json、minute_bars（东方财富连不上会轮着试 https / http / curl）
OUT = HERE / "数据" / "布伦特分月"
LOG = OUT / "取数日志.txt"
HEAD = ["时间", "开", "收", "高", "低", "成交量"]
MONTHS = 6  # 存最近几个月份（研究要近 4 个，多存两个备用）
MARKET = "112"
CLIST = ("https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=200&po=1&np=1&fltt=2&invt=2"
         f"&fid=f108&fs=m:{MARKET}&fields=f12,f14")


def month_key(code: str) -> tuple[int, int]:
    """B27F → (27, 1)，用来按到期先后排。"""
    return int(code[1:3]), wp.MONTH_CODES.index(code[3]) + 1


def is_month(code: str) -> bool:
    return len(code) == 4 and code[0] == "B" and code[1:3].isdigit() and code[3] in wp.MONTH_CODES and code[1:3] != "00"


def contracts(now: datetime) -> tuple[list[str], str]:
    """最近 MONTHS 个还挂着的月份，和代码是从哪来的。"""
    try:
        d = wp.get_json(CLIST)
        codes = sorted({x["f12"] for x in (d.get("data") or {}).get("diff") or [] if is_month(str(x["f12"]))}, key=month_key)
        if codes:
            return codes[:MONTHS], "东方财富列表"
    except Exception as e:
        print(f"东方财富合约列表取不到（{type(e).__name__}），按日期算代码")
    # 这个月 m 里，m+2 月合约要到本月最后一个工作日才到期，所以最近的是 m+2（到期那天之后列表里自然就没了）
    out = []
    for i in range(2, 2 + MONTHS):
        y, m = now.year + (now.month - 1 + i) // 12, (now.month - 1 + i) % 12 + 1
        out.append(f"B{y % 100:02d}{wp.MONTH_CODES[m - 1]}")
    return out, "按日期算"


def fmt(x: float) -> str:
    return f"{x:g}"


def merge(code: str, rows: list[list[str]]) -> tuple[int, int, str, str]:
    """把 rows（[时间, 开, 收, 高, 低, 成交量] 字符串）并进本地文件。返回 (新增行数, 文件总行数, 最早, 最晚)。"""
    f = OUT / f"{code}.csv"
    old: dict[str, list[str]] = {}
    if f.exists():
        with open(f, encoding="utf-8-sig", newline="") as fp:
            for r in csv.DictReader(fp):
                old[r["时间"]] = [r[k] for k in HEAD]
    before = len(old)
    for r in rows:
        old[r[0]] = r
    keys = sorted(old)
    tmp = f.with_suffix(".tmp")  # 先写临时文件再换，写到一半断电也不会把攒了几个月的文件弄坏
    with open(tmp, "w", encoding="utf-8-sig", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(HEAD)
        w.writerows(old[k] for k in keys)
    tmp.replace(f)
    return len(keys) - before, len(keys), keys[0] if keys else "", keys[-1] if keys else ""


def write_log(line: str) -> None:
    with open(LOG, "a", encoding="utf-8") as fp:
        fp.write(line + "\n")


def run() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    codes, source = contracts(now)
    parts, bad = [], 0
    for code in codes:
        try:
            _, bars = wp.minute_bars(f"{MARKET}.{code}")
            rows = [[f"{b[0]:%Y-%m-%d %H:%M}", *(fmt(x) for x in b[1:6])] for b in bars]
            new, total, first, last = merge(code, rows)
            parts.append(f"{code} +{new}（共 {total}，{first[:10]}~{last[:10]}）")
        except Exception as e:
            bad += 1
            parts.append(f"{code} 出错 {type(e).__name__} {str(e)[:80]}")
        time.sleep(0.5)
    line = f"[{now:%Y-%m-%d %H:%M}] 布伦特分月（{source}）：" + "；".join(parts)
    write_log(line)
    print(line)
    return 1 if bad == len(codes) else 0


def import_old(folder: Path) -> None:
    """把 东方财富_1分_B27F.csv 这类旧文件并进来（本地已有的同一分钟不覆盖，只补缺的）。"""
    OUT.mkdir(parents=True, exist_ok=True)
    for f in sorted(folder.glob("东方财富_1分_B*.csv")):
        code = f.stem.split("_")[-1]
        if not is_month(code):
            continue
        with open(f, encoding="utf-8-sig", newline="") as fp:
            rows = [[r[k] for k in HEAD] for r in csv.DictReader(fp)]
        have = OUT / f"{code}.csv"
        if have.exists():
            with open(have, encoding="utf-8-sig", newline="") as fp:
                seen = {r["时间"] for r in csv.DictReader(fp)}
            rows = [r for r in rows if r[0] not in seen]
        new, total, first, last = merge(code, rows)
        line = f"[{datetime.now():%Y-%m-%d %H:%M}] 导入 {f}：{code} +{new}（共 {total}，{first}~{last}）"
        write_log(line)
        print(line)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    p.add_argument("--导入", dest="imp", help="把这个文件夹里旧的 东方财富_1分_B*.csv 并进来")
    a = p.parse_args()
    if a.imp:
        import_old(Path(a.imp))
    else:
        sys.exit(run())
