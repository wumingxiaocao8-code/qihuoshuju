"""天勤 TqSdk 连接、1 分钟线与昨收标准实现（含上一节收盘前 30 秒成交均价）。

独立为纯行情基础模块，供开盘tick、竞价判断、开盘预估、出界、日内区间、套利盘口录制、成交复盘等共用，
避免各脚本互相把入口文件当工具库 import。不读取或输出账号明文。
"""
import json
import site
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

VENV_SITE = Path.home() / ".venvs" / "vault" / "Lib" / "site-packages"
if VENV_SITE.exists():
    site.addsitedir(str(VENV_SITE))

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import pandas as pd  # noqa: E402
from tqsdk import TqApi, TqAuth  # noqa: E402
from 报表格式 import num  # noqa: E402

AUTH_FILE = Path.home() / ".tqsdk_auth.json"
EXCHANGES = ("SHFE", "INE")
SESSION_ENDS = {"15:00", "23:00", "01:00", "02:30"}  # 收盘之后才到的那根 1 分钟线，时间就是收盘时刻
AUCTION = timedelta(seconds=60)  # 竞价那张快照在开盘前一分钟里（20:59:00.5）
CLOSE_AVG = 30  # 昨收 = 上一节收盘前 30 秒成交均价；0 = 回到最后一笔


def load_auth(auth_file: Path = AUTH_FILE) -> TqAuth:
    if not auth_file.exists():
        sys.exit(f"找不到账号文件 {auth_file}")
    a = json.loads(auth_file.read_text(encoding="utf-8"))
    if a.get("user", "").startswith("在这里"):
        sys.exit(f"先用记事本打开 {auth_file}，把快期账户和密码填进去")
    return TqAuth(a["user"], a["password"])


def connect(tries: int = 5, wait_sec: float = 60, auth_file: Path = AUTH_FILE) -> TqApi:
    """刚开机时网络可能还没好，连不上就每分钟重试一次。"""
    for i in range(1, tries + 1):
        try:
            return TqApi(auth=load_auth(auth_file), disable_print=True)  # 不打印天勤自带的模拟账户信息
        except Exception as e:
            print(f"第 {i} 次连接天勤失败：{e}")
            if i == tries:
                raise
            time.sleep(wait_sec)


def list_combos(api, exchanges=EXCHANGES) -> list:
    out = []
    for ex in exchanges:
        out += api.query_quotes(ins_class="COMBINE", exchange_id=ex, expired=False)
    return sorted(out)


def minute_klines(api: TqApi, symbol: str, length: int = 10000) -> pd.DataFrame:
    """1 分钟线（时间是这一分钟开始的时刻，北京时间）。免费版最多 10000 根，活跃合约约两三周。"""
    k = api.get_kline_serial(symbol, 60, data_length=length)
    k = k[k["datetime"] > 0].dropna(subset=["close"]).copy()
    k.index = pd.DatetimeIndex(pd.to_datetime(k["datetime"].astype("int64"), utc=True)).tz_convert("Asia/Shanghai").tz_localize(None)
    return k[["close", "volume"]]


def close_before(k: pd.DataFrame, open_ts, now=None):
    """open_ts 这次开盘之前国内最后一次收盘：(收盘价, 收盘时刻)。
    = 开盘前 60 秒以前的最后一根 1 分钟线（竞价那根不算）；now 是回放用的「现在」，还没走完的分钟线不算。"""
    w = k[k.index < pd.Timestamp(open_ts) - pd.Timedelta(60, unit="s")]
    if now is not None:
        w = w[w.index + pd.Timedelta(60, unit="s") <= pd.Timestamp(now)]
    if not len(w):
        return None
    t = w.index[-1]
    end = t if t.strftime("%H:%M") in SESSION_ENDS else t + pd.Timedelta(60, unit="s")
    return float(w["close"].iloc[-1]), end.to_pydatetime()


def contract_info(api: TqApi, symbol: str) -> dict:
    q = api.get_quote(symbol)
    ex = datetime.fromtimestamp(q.expire_datetime) if q.expire_datetime == q.expire_datetime and q.expire_datetime else None
    return {"到期日": f"{ex:%Y-%m-%d}" if ex else "", "最小变动价位": q.price_tick, "合约乘数": q.volume_multiple}


def when(x):
    """天勤的 datetime 字符串（2026-10-23 20:59:00.500000）→ datetime；空的返回 None。"""
    try:
        return pd.Timestamp(x).to_pydatetime() if x else None
    except (ValueError, TypeError):
        return None


def before_of(q) -> dict:
    """竞价前那一刻（上一节收盘）的状态：时间、最新价、成交量、持仓。"""
    return {"时间": when(q.datetime), "最新价": num(q.last_price), "成交量": num(q.volume), "持仓": num(q.open_interest)}


def before_from_ticks(api, s: str, o: datetime, auction: timedelta = AUCTION) -> dict | None:
    """连上天勤时竞价快照已经到了：从最近的 tick 里找竞价前最后一张。"""
    df = api.get_tick_serial(s, data_length=30)
    df = df.dropna(subset=["datetime"])
    t = pd.to_datetime(df["datetime"].astype("int64"), utc=True).dt.tz_convert("Asia/Shanghai").dt.tz_localize(None)
    df = df[(t < pd.Timestamp(o - auction)).to_numpy()]
    if not len(df):
        return None
    r = df.iloc[-1]
    return {"时间": pd.Timestamp(int(r["datetime"]), tz="UTC").tz_convert("Asia/Shanghai").tz_localize(None).to_pydatetime(),
            "最新价": num(r["last_price"]), "成交量": num(r["volume"]), "持仓": num(r["open_interest"])}


def prefetch_ticks(api, symbols, until: datetime, clock) -> dict:
    """一次订阅所有合约的 tick 序列（算 30 秒均价用），最多等到 until（按 clock 的标准时间）。"""
    dfs = {}

    async def sub():
        for s in symbols:
            try:
                dfs[s] = api.get_tick_serial(s, data_length=400)
            except Exception as e:
                print(f"{s} 订阅 tick 序列失败：{type(e).__name__} {e}")

    task = api.create_task(sub())
    while True:
        left = (until - clock()).total_seconds()
        if left <= 0 or (task.done() and all(api.is_serial_ready(d) for d in dfs.values())):
            break
        api.wait_update(deadline=time.time() + min(0.5, left))
    ready = {s: d for s, d in dfs.items() if api.is_serial_ready(d)}
    late = [s for s in symbols if s not in ready]
    if late:
        print(f"到 {until:%H:%M:%S} 还没收全 tick 序列：{'、'.join(late)}，这些合约昨收退回收盘快照")
    return ready


def close_avg(api, s: str, o: datetime, n: int = None, df: pd.DataFrame = None, auction: timedelta = AUCTION):
    """昨收（11-08 起）：上一节收盘前最后 n 秒（CLOSE_AVG）的成交量加权均价 = 成交额增量 ÷ (成交手数 × 合约乘数)。
    这段没成交、取不到 tick、找不到收盘那节，返回 None，交给 close_of 用最后一笔。"""
    n = CLOSE_AVG if n is None else n
    if not n or df is None:
        return None
    df = df[df["datetime"] > 0].dropna(subset=["datetime", "volume", "amount"])
    if not len(df):
        return None
    t = pd.to_datetime(df["datetime"].astype("int64"), utc=True).dt.tz_convert("Asia/Shanghai").dt.tz_localize(None).to_numpy()
    df = df.assign(t=t)
    df = df[df["t"] < pd.Timestamp(o - auction)]
    ends = df["t"].dt.ceil("min")
    hit = ends.dt.strftime("%H:%M").isin(SESSION_ENDS) & (df["t"] > ends - pd.Timedelta(minutes=2))
    if not hit.any():
        return None
    e = ends[hit].max()
    dv, da, gap = df["volume"].diff(), df["amount"].diff(), df["t"].diff()
    if ((df["t"] > e) & (df["volume"] > 0) & ((dv != 0) | (da != 0))).any():
        return None
    seg = df[(df["t"] > e - pd.Timedelta(seconds=n) - pd.Timedelta(minutes=10)) & (df["t"] <= e) & (df["volume"] > 0)]
    seg = seg[seg["volume"] >= seg["volume"].cummax()]
    dv, da, gap = seg["volume"].diff(), seg["amount"].diff(), seg["t"].diff()
    w = (seg["t"] > e - pd.Timedelta(seconds=n)) & (dv > 0) & (da > 0) & (gap <= pd.Timedelta(minutes=10))
    v = dv[w].sum()
    q = api.get_quote(s)
    mult = num(q.volume_multiple)
    if not v or not mult:
        return None
    avg = float(da[w].sum() / (v * mult))
    pos = [seg.index.get_loc(i) for i in seg.index[w]]
    px = seg["last_price"].iloc[sorted(set(pos) | {max(p - 1, 0) for p in pos})]
    t1 = num(q.price_tick) or 0
    if px.notna().any() and not (px.min() - t1 - 1e-9 <= avg <= px.max() + t1 + 1e-9):
        print(f"{s} 收盘前 {n} 秒均价 {avg:.4f} 不在这段成交价 {px.min():g} ~ {px.max():g} 里，昨收改用最后一笔")
        return None
    return round(avg, 6)


def close_of(api, s: str, before: dict, o: datetime, df: pd.DataFrame = None, late: bool = False, close_avg_sec: int = None):
    """昨收：先用收盘前 30 秒成交均价（close_avg）；没成交/取不到退回竞价前最后一张快照最新价；必要时退回 1 分钟线。"""
    n = CLOSE_AVG if close_avg_sec is None else close_avg_sec
    if n:
        try:
            c = close_avg(api, s, o, n=n, df=df)
            if c is not None:
                return c, f"{n}秒均价"
        except Exception as e:
            print(f"{s} 收盘均价没算出来：{type(e).__name__} {e}")
    bt = before.get("时间")
    if before.get("最新价") is not None and bt is not None and bt < o - timedelta(minutes=6):
        return before["最新价"], "收盘快照"
    if late:
        return before.get("最新价"), "快照"
    try:
        c = close_before(minute_klines(api, s, 30), o)
        if c:
            return c[0], "1 分钟线"
    except Exception as e:
        print(f"{s} 1 分钟线没取到：{type(e).__name__} {e}")
    return before.get("最新价"), "快照"
