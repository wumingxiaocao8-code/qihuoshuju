"""外盘行情（东财 / 雅虎 / 新浪）、休市涨跌计算与东方财富资讯搜索。

纯标准库模块（仅依赖 报表格式），供 外盘涨跌、开盘预估、开盘复盘、布伦特分月 共用，
避免各任务入口互相把 外盘涨跌.py 或 futures_brief.py 当工具库 import。
"""
import html
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from 报表格式 import read_rows, write_rows  # noqa: E402

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

# 代码: (品种, 夜盘几点收, 外盘, 东方财富代码)
VARIETIES = {
    "au": ("黄金", "02:30", "COMEX黄金", "101.GC*"),
    "ag": ("白银", "02:30", "COMEX白银", "101.SI*"),
    "sc": ("原油", "02:30", "布伦特原油", "112.B*"),
    "fu": ("燃料油", "23:00", "布伦特原油", "112.B*"),
    "cu": ("铜", "01:00", "伦敦铜", "109.LCPT"),
    "al": ("铝", "01:00", "伦敦铝", "109.LALT"),
    "zn": ("锌", "01:00", "伦敦锌", "109.LZNT"),
    "pb": ("铅", "01:00", "伦敦铅", "109.LLDT"),
    "sn": ("锡", "01:00", "伦敦锡", "109.LTNT"),
    "ni": ("镍", "01:00", "伦敦镍", "109.LNKT"),
    "nr": ("20号胶", "23:00", "新加坡20号胶", "104.TF*"),
    "ru": ("橡胶", "23:00", "日胶", "111.JRU*"),
}
SESSION_REF = "113.agm"  # 沪银主连：夜盘收得最晚（02:30），用它找每次开盘和开盘前国内几点收的盘
BACKUP = {
    "101.GC*": ("雅虎", "GC.CMX"),
    "101.SI*": ("雅虎", "SI.CMX"),
    "112.B*": ("雅虎", "BZ.NYM"),
    "109.LCPT": ("新浪", "CAD"),
    "109.LALT": ("新浪", "AHD"),
    "109.LZNT": ("新浪", "ZSD"),
    "109.LLDT": ("新浪", "PBD"),
    "109.LTNT": ("新浪", "SND"),
    "109.LNKT": ("新浪", "NID"),
    "111.JRU*": ("新浪", "RSS3"),
}
BACKUP_NOTE = {
    "雅虎": "东方财富没连上，用的雅虎（成交量最大的月份）",
    "新浪": "东方财富没连上，用的新浪（只有最近一两天的分钟线）",
}
SESSION_REF_BACKUP = "AG0"
HEAD = ["品种", "外盘", "从（国内收盘）", "到（开盘前半小时）", "起点价", "起点价时间", "终点价", "终点价时间",
        "涨跌幅%", "有成交的分钟数", "备注", "数据源"]
RAW_HEAD = ["外盘", "数据源", "时间", "收", "高", "低", "成交量"]
WAYS = ["https", "http", "curl"]
SINA_REFERER = "https://finance.sina.com.cn"
MONTH_CODES = "FGHJKMNQUVXZ"
TF_MARKET = "104.TF"
TF_CACHE = HERE / "复盘数据" / "新加坡胶分钟线.csv"
TF_CACHE_HEAD = ["合约", "时间", "开", "收", "高", "低", "成交量"]
TF_CACHE_DAYS = 15
YAHOO_FIRST_MONTH = {"BZ": 3}
TF_MISSING_NOTE = "当天收盘前的分钟线缺（东方财富 16:45 后暂时隐掉），起点价取不到，不算涨跌"
EM_SEARCH = "https://search-api-web.eastmoney.com/search/jsonp"


class NetError(RuntimeError):
    """几种方式都连不上（不是对方说没有数据）。"""


def fetch(way: str, url: str, referer: str = "") -> str:
    if way == "curl":
        cmd = ["curl", "-sS", "-m", "20", "-A", UA] + (["-e", referer] if referer else []) + [url]
        r = subprocess.run(cmd, capture_output=True, timeout=40,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode:
            raise RuntimeError(f"curl 返回 {r.returncode}")
        return r.stdout.decode("utf-8", errors="replace")
    u = url if way == "https" else url.replace("https://", "http://", 1)
    headers = {"User-Agent": UA, "Accept": "*/*"} | ({"Referer": referer} if referer else {})
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=headers), timeout=20) as r:
            return r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return e.read().decode("utf-8", errors="replace")
        raise


def get_text(url: str, referer: str = "", tries: int = 2) -> str:
    errs = []
    for attempt in range(tries):
        for way in list(WAYS):
            try:
                d = fetch(way, url, referer)
                WAYS.remove(way)
                WAYS.insert(0, way)
                return d
            except Exception as e:
                errs.append(f"{way} {type(e).__name__}")
        if attempt + 1 < tries:
            time.sleep(3)
    raise NetError("、".join(errs))


def get_json(url: str, tries: int = 2) -> dict:
    return json.loads(get_text(url, tries=tries))


def search_eastmoney(keyword: str, page_size: int, page: int = 1, sort: str = "time") -> list[dict]:
    """东方财富资讯搜索（与 futures_brief.search_eastmoney 同口径，供开盘预估用，无需跨目录 import 速览入口）。"""
    param = {
        "uid": "", "keyword": keyword, "type": ["cmsArticleWebOld"],
        "client": "web", "clientType": "web", "clientVersion": "curr",
        "param": {"cmsArticleWebOld": {"searchScope": "default", "sort": sort,
                                       "pageIndex": page, "pageSize": page_size, "preTag": "", "postTag": ""}},
    }
    url = EM_SEARCH + "?cb=cb&param=" + urllib.parse.quote(json.dumps(param, ensure_ascii=False))
    text = get_text(url, referer="https://so.eastmoney.com/")
    if "(" not in text:
        raise RuntimeError("东方财富搜索返回格式异常")
    data = json.loads(text[text.index("(") + 1:text.rindex(")")])
    items = (data.get("result") or {}).get("cmsArticleWebOld") or []
    out = []
    for a in items:
        out.append({
            "time": a.get("date", ""),
            "source": a.get("mediaName", ""),
            "title": html.unescape(re.sub("<[^>]+>", "", a.get("title", ""))).strip(),
            "snippet": html.unescape(re.sub("<[^>]+>", "", a.get("content", ""))).strip(),
            "url": (a.get("url") or "").replace("http://", "https://"),
            "keyword": keyword,
        })
    return out


def main_contract(spec: str) -> str:
    """「101.GC*」→ 持仓最大的月份，如 101.GC26Z；写死代码的原样返回。"""
    if not spec.endswith("*"):
        return spec
    market, prefix = spec[:-1].split(".")
    d = get_json("https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=100&po=1&np=1&fltt=2&invt=2"
                 f"&fid=f108&fs=m:{market}&fields=f12,f14,f108")
    for x in (d.get("data") or {}).get("diff") or []:
        code = x["f12"]
        if code.startswith(prefix) and code[len(prefix):len(prefix) + 2].isdigit():
            return f"{market}.{code}"
    raise RuntimeError(f"{spec} 找不到持仓最大的月份")


def minute_bars(secid: str) -> tuple[str, list[tuple]]:
    """最近 5 个交易日的分钟线：(名称, [(时间, 开, 收, 高, 低, 成交量)])。"""
    d = get_json("https://push2his.eastmoney.com/api/qt/stock/trends2/get?secid=" + secid +
                 "&fields1=f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13"
                 "&fields2=f51,f52,f53,f54,f55,f56,f57,f58&iscr=0&ndays=5")
    data = d.get("data") or {}
    bars = []
    for t in data.get("trends") or []:
        f = t.split(",")
        bars.append((datetime.strptime(f[0], "%Y-%m-%d %H:%M"), *(float(x) for x in f[1:6])))
    if not bars:
        raise RuntimeError(f"{secid} 没有分钟线")
    if secid.startswith(TF_MARKET):
        bars = merge_tf_cache(secid, bars)
    return data.get("name") or secid, bars


def merge_tf_cache(secid: str, bars: list[tuple]) -> list[tuple]:
    """把这次取到的新加坡胶分钟线和本地攒的合起来（同一分钟以这次取到的为准）。"""
    try:
        keep_from, others, merged = datetime.now() - timedelta(days=TF_CACHE_DAYS), [], {}
        if TF_CACHE.exists():
            for r in read_rows(TF_CACHE):
                t = datetime.strptime(r["时间"], "%Y-%m-%d %H:%M")
                if t < keep_from:
                    continue
                if r["合约"] == secid:
                    merged[t] = (t, *(float(r[k]) for k in TF_CACHE_HEAD[2:]))
                else:
                    others.append(r)
        merged |= {b[0]: b for b in bars}
        out = sorted(merged.values())
        rows = others + [[secid, f"{b[0]:%Y-%m-%d %H:%M}", *b[1:]] for b in out if b[0] >= keep_from]
        tmp = TF_CACHE.with_suffix(".tmp")
        write_rows(tmp, TF_CACHE_HEAD, rows)
        tmp.replace(TF_CACHE)
        return out
    except Exception as e:
        print(f"新加坡胶本地分钟线读写出错：{type(e).__name__} {e}")
        return bars


def sina_bars(symbol: str, domestic: bool = False) -> list[tuple]:
    url = ("https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/InnerFuturesNewService.getFewMinLine"
           if domestic else "https://gu.sina.cn/ft/api/jsonp.php/var%20t=/GlobalService.getMink")
    t = get_text(f"{url}?symbol={symbol}&type=1", SINA_REFERER)
    m = re.search(r"\((\[.*\])\)", t, re.S)
    if not m:
        raise RuntimeError(f"新浪 {symbol} 没有分钟线")
    bars = [(datetime.strptime(x["d"], "%Y-%m-%d %H:%M:%S"), *(float(x[k]) for k in "ochlv"))
            for x in json.loads(m.group(1))]
    return [b for b in bars if b[5] > 0] if domestic else bars


def yahoo_chart(symbol: str, interval: str) -> dict | None:
    t = get_text(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval={interval}&range=5d", tries=1)
    return ((json.loads(t).get("chart") or {}).get("result") or [None])[0]


def yahoo_contract(code: str) -> tuple[str, str]:
    root, exchange = code.split(".")
    now, best = datetime.now(), (0, "", "")
    first = YAHOO_FIRST_MONTH.get(root, 0)
    for i in range(first, first + 7):
        y, m = now.year + (now.month - 1 + i) // 12, (now.month - 1 + i) % 12 + 1
        symbol = f"{root}{MONTH_CODES[m - 1]}{y % 100:02d}.{exchange}"
        try:
            d = yahoo_chart(symbol, "1d")
        except Exception:
            continue
        vol = sum(v or 0 for v in (d or {}).get("indicators", {}).get("quote", [{}])[0].get("volume") or [])
        if vol > best[0]:
            best = (vol, symbol, f"{y % 100:02d}{m:02d}")
        time.sleep(0.3)
    if not best[1]:
        raise RuntimeError(f"雅虎 {code} 找不到有成交的月份")
    return best[1], best[2]


def yahoo_bars(symbol: str) -> list[tuple]:
    d = yahoo_chart(symbol, "1m")
    if not d:
        raise RuntimeError(f"雅虎 {symbol} 没有分钟线")
    q, bj = d["indicators"]["quote"][0], timezone(timedelta(hours=8))
    r = lambda x: round(x, 3) if x is not None else 0.0
    bars = [(datetime.fromtimestamp(t, bj).replace(tzinfo=None) + timedelta(minutes=1), r(o), r(c), r(h), r(lo), v or 0)
            for t, o, c, h, lo, v in zip(d["timestamp"], q["open"], q["close"], q["high"], q["low"], q["volume"])
            if c is not None]
    if not bars:
        raise RuntimeError(f"雅虎 {symbol} 没有分钟线")
    return bars


def backup_market(spec: str, label: str) -> tuple:
    if spec not in BACKUP:
        raise RuntimeError("没有备用源")
    source, code = BACKUP[spec]
    if source == "雅虎":
        symbol, month = yahoo_contract(code)
        bars, name = yahoo_bars(symbol), label + month
    else:
        symbol, bars = code, sina_bars(code)
        name = label + ("（连续）" if spec.endswith("*") else "")
    return f"{source} {symbol}", name, bars, [x[0] for x in bars], BACKUP_NOTE[source]


def openings(bars: list[tuple]) -> list[tuple[datetime, datetime]]:
    out = []
    for prev, cur in zip(bars, bars[1:]):
        p, c = prev[0], cur[0]
        if c - p < timedelta(hours=1):
            continue
        for hour in (21, 9):
            o = c.replace(hour=hour, minute=0)
            if o - timedelta(minutes=5) <= c <= o + timedelta(minutes=1):
                out.append((o, p))
    return out


def close_time(night_close: str, last: datetime) -> datetime:
    if 3 < last.hour < 21:
        return last
    night = last.date() if last.hour >= 21 else last.date() - timedelta(days=1)
    h, m = map(int, night_close.split(":"))
    t = datetime(night.year, night.month, night.day, h, m) + timedelta(days=1 if h < 12 else 0)
    return min(t, last)


def price_at(bars: list[tuple], times: list[datetime], t: datetime):
    i = bisect_right(times, t)
    return bars[i - 1] if i else None


def start_missing(source: str, bars: list[tuple], times: list[datetime], start: datetime) -> bool:
    if TF_MARKET not in source:
        return False
    i = bisect_right(times, start)
    return (bool(i) and i < len(times) and times[i].date() == start.date()
            and start - times[i - 1] > timedelta(minutes=30))


def compute(o: datetime, last: datetime, markets: dict) -> tuple[list[dict], list[list]]:
    """一次开盘：每个品种一行涨跌，加上用到的外盘分钟线。"""
    end = o - timedelta(minutes=30)
    rows, used = [], {}
    for code, (name, night_close, ext, spec) in VARIETIES.items():
        start = close_time(night_close, last)
        row = {"品种": f"{name} {code}", "外盘": ext, "从（国内收盘）": f"{start:%m-%d %H:%M}",
               "到（开盘前半小时）": f"{end:%m-%d %H:%M}"}
        m = markets.get(spec)
        if isinstance(m, str):
            row["备注"] = f"外盘没取到：{m}"
        else:
            src, label, bars, times, note = m
            row["外盘"], row["数据源"] = label, src
            notes = [note] if note else []
            a, b = price_at(bars, times, start), price_at(bars, times, end)
            if a is None:
                notes.append("外盘数据不够早" + ("" if note else "（只能往回取 5 个交易日）"))
            elif start_missing(src, bars, times, start):
                notes.append(TF_MISSING_NOTE)
            elif not (a[2] and b[2]):
                notes.append("外盘价格是 0，数据有问题")
            else:
                row |= {"起点价": a[2], "起点价时间": f"{a[0]:%m-%d %H:%M}", "终点价": b[2],
                        "终点价时间": f"{b[0]:%m-%d %H:%M}", "涨跌幅%": round((b[2] / a[2] - 1) * 100, 2),
                        "有成交的分钟数": sum(1 for x in bars if start < x[0] <= end and x[5] > 0)}
                if a[0] == b[0]:
                    notes.append("这段时间外盘没交易")
                used[src] = min(used.get(src, a[0]), a[0])
            row["备注"] = "；".join(notes)
        rows.append(row)
    raw = []
    for spec, m in markets.items():
        if isinstance(m, str) or m[0] not in used:
            continue
        src, label, bars, _, _ = m
        raw += [[label, src, f"{x[0]:%Y-%m-%d %H:%M}", *x[2:]] for x in bars if used[src] <= x[0] <= o]
    return rows, raw
