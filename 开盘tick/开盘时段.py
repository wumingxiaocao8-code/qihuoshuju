"""开盘时间计算；不启动任务、不连接行情。"""
from datetime import datetime, timedelta

def next_opening(now: datetime) -> datetime:
    """now 之后最近的一次开盘：21:00 或 9:00。"""
    day = now.replace(second=0, microsecond=0)
    cands = [day.replace(hour=h, minute=0) + timedelta(days=d) for d in (0, 1) for h in (9, 21)]
    return min(c for c in cands if c > now)

def has_opening(o: datetime, days: set) -> bool:
    """这次开盘有没有：日盘看今天是不是交易日；夜盘还要明天是下一个交易日（周五晚上对周一），节假日前一晚没有夜盘。"""
    d = o.date()
    if d not in days:
        return False
    if o.hour < 12:
        return True
    nxt = min((x for x in days if x > d), default=None)
    return nxt is not None and ((nxt - d).days == 1 or (d.weekday() == 4 and (nxt - d).days == 3))
