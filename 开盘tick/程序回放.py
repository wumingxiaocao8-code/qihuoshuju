"""程序规则 + 到达点成交 + 手数和盘口深度（2026-11-08，从 测试/2026-11-05_逐单复现/arrive.py 的 run_arrive 改）。

和 run_arrive 一样的部分（程序规则表.md，11-05 他确认）：
  开仓腿1 价 = 挂价差 + 腿2 对手价，没成交撤单、下一笔行情重挂；腿1 成交后腿2 按对手价 ± 1 跳追，追不到下一笔再追；
  平仓同一套：腿1 价 = (挂价差 ∓ 止盈) + 腿2 对手价（止盈从挂价差算）；T 秒还没止盈 = 手动止损：不再开、持仓按对手价平；
  开盘后 open_secs 秒内平完可再开；成交价按「到达点」a：X = 起点 + a ×（这半秒末中间价 − 起点），一到就够得着按 X 成交，
  够不着就挂着、这半秒末盘口或均价穿过挂价才按挂价成交。
多出来的（cap="flow" 时）：
  一到就成交的最多成「到达后这半秒剩下的成交量」(1 − a) × 这半秒腿1 成交量，加上这半秒末对面还挂着、价格够得着的量；
  挂着等成交的最多成「这半秒腿1 成交量」和「对面够得着的挂单量」里大的那个；没成的下一笔按剩下的手数重挂。
  腿2 按到达价 + 吃五档多出来的那段（这半秒末盘口，手数超过一档就逐档往下吃，五档不够按第五档再差一档）；
  手动止损那一下两条腿都逐档吃。
  cap="none"：不限量、腿2 不吃深度（= run_arrive 原样，用来核对）。
S = [(秒, 腿1 行, 腿2 行, 腿1 这半秒有没有新行情, 腿2 有没有)]，行是 dict：买一价…卖五量、最新价、成交手数、均价；第 0 张 = 竞价后。
"""
EPS = 1e-9
CN = "一二三四五"


def rnd(x, tick):
    return round(round(x / tick) * tick, 6)


def _f(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if v != v else v


def lvl(row, side, n):
    name = "买" if side == "bid" else "卖"
    p, v = _f(row.get(f"{name}{CN[n]}价")), _f(row.get(f"{name}{CN[n]}量"))
    return (None, 0.0) if p is None else (p, v or 0.0)


def avg_of(row, fresh):
    if not fresh or not _f(row.get("成交手数")) or _f(row.get("均价")) is None:
        return None
    return _f(row["均价"])


def vol_of(row, fresh):
    return (_f(row.get("成交手数")) or 0.0) if fresh else 0.0


def _mid(row):
    b, a = lvl(row, "bid", 0)[0], lvl(row, "ask", 0)[0]
    if b is not None and a is not None:
        return (b + a) / 2
    return _f(row.get("最新价"))


def _start(row):
    v = _f(row.get("成交手数"))
    if v and v > 0 and _f(row.get("最新价")) is not None:
        return _f(row["最新价"])
    return _mid(row)


def reach_qty(row, sell, P):
    """这一行对面挂着、价格够得着 P 的量（卖 P：买盘 ≥ P 的量）。"""
    tot = 0.0
    for n in range(5):
        p, v = lvl(row, "bid" if sell else "ask", n)
        if p is not None and ((p >= P - EPS) if sell else (p <= P + EPS)):
            tot += v
    return tot


def walk_extra(row, buy, q, tick):
    """在这一行吃 q 手比只吃一档多付多少（买 = 吃卖盘，越吃越贵，返回正数 = 吃亏）。"""
    side = "ask" if buy else "bid"
    p0 = lvl(row, side, 0)[0]
    if p0 is None or q <= 0:
        return 0.0
    left, cost, last = q, 0.0, p0
    for n in range(5):
        p, v = lvl(row, side, n)
        if p is None or left <= 0:
            continue
        last = p
        take = min(left, v)
        cost += take * p
        left -= take
    if left > 0:
        cost += left * (last + (tick if buy else -tick))
    avg = cost / q
    return (avg - p0) if buy else (p0 - avg)


def run2(S, s, L, tp, each, cap, tick, a=0.7, T=30.0, open_secs=2.0, mode="flow"):
    """s = +1 卖价差（空开），-1 买价差（多开）。返回 (成交组 [{手数, 开仓价差, 平仓价差, 平仓秒, 点数}], 开仓手数合计)。"""
    C = L - s * tp * tick
    st1, st2 = _start(S[0][1]), _start(S[0][2])
    pos, naked, rounds = [], [], []
    opened = 0
    wait_open = wait_close = 0
    stopped = False

    def through(sell, P, end_bid, end_ask, avg):
        if sell:
            return (end_bid is not None and end_bid >= P - EPS) or (avg is not None and avg > P + EPS)
        return (end_ask is not None and end_ask <= P + EPS) or (avg is not None and avg < P - EPS)

    for k in range(len(S) - 1):
        t, r1, r2, _, _ = S[k]
        t2, n1, n2, f1, f2 = S[k + 1]
        b1, a1 = lvl(r1, "bid", 0)[0], lvl(r1, "ask", 0)[0]
        b2, a2 = lvl(r2, "bid", 0)[0], lvl(r2, "ask", 0)[0]
        nb1, na1 = lvl(n1, "bid", 0)[0], lvl(n1, "ask", 0)[0]
        nb2, na2 = lvl(n2, "bid", 0)[0], lvl(n2, "ask", 0)[0]
        av1, av2 = avg_of(n1, f1), avg_of(n2, f2)
        v1 = vol_of(n1, f1)
        m1, m2 = _mid(n1), _mid(n2)
        if t >= T - EPS and not stopped:
            stopped = True
        orders = []
        held = sum(p[0] for p in pos) + sum(x["q"] for x in naked if x["kind"] == "开")
        if not stopped and t <= open_secs + EPS and k >= wait_open and not any(x["kind"] == "开" for x in naked):
            q = min(each, cap - held)
            ref = a2 if s > 0 else b2
            if q > 0 and ref is not None:
                orders.append(("开", rnd(L + ref, tick), q))
        hedged = sum(p[0] for p in pos)
        if hedged > 0 and k >= wait_close and not any(x["kind"] == "平" for x in naked):
            if stopped:
                px = a1 if s > 0 else b1
                if px is not None and mode == "flow":  # 手动止损：腿1 按对手价逐档吃掉
                    px = px + (1 if s > 0 else -1) * walk_extra(r1, s > 0, hedged, tick)
            else:
                ref = b2 if s > 0 else a2
                px = None if ref is None else rnd(C + ref, tick)
            if px is not None:
                orders.append(("平", px, hedged, stopped))
        for o in orders:
            kind, P, q = o[0], o[1], o[2]
            force = len(o) > 3 and o[3] and mode == "flow"
            sell = (s > 0) if kind == "开" else (s < 0)
            start = st1 if k == 0 else (b1 if sell else a1)
            got, px = 0, None
            if force:  # 手动止损，按对手价（含吃深度）全平
                got, px = q, P
            else:
                if start is not None and m1 is not None:
                    X = start + a * (m1 - start)
                    if (X >= P - EPS) if sell else (X <= P + EPS):
                        px = rnd(X, tick)
                        px = max(px, P) if sell else min(px, P)
                        got = q if mode == "none" else int(min(q, (1 - a) * v1 + reach_qty(n1, sell, P)))
                if not got and through(sell, P, nb1, na1, av1):
                    px = P
                    got = q if mode == "none" else int(min(q, max(v1 if av1 is not None and ((av1 > P + EPS) if sell else (av1 < P - EPS)) else 0.0,
                                                                   reach_qty(n1, sell, P))))
            if got:
                from2 = st2 if k == 0 else (a2 if sell else b2)
                lim2 = None if (a2 if sell else b2) is None else rnd((a2 + tick) if sell else (b2 - tick), tick)
                if kind == "开":
                    naked.append(dict(q=got, px1=px, kind="开", lim2=lim2, from2=from2, osp=None))
                    opened += got
                else:
                    left = got
                    while left > 0 and pos:
                        p0 = pos[0]
                        take = min(left, p0[0])
                        naked.append(dict(q=take, px1=px, kind="平", lim2=lim2, from2=from2, osp=p0[1]))
                        p0[0] -= take
                        left -= take
                        if p0[0] == 0:
                            pos.pop(0)
            if got < q:
                if kind == "开":
                    wait_open = k + 2 if not got else k + 1
                else:
                    wait_close = k + 2 if not got else k + 1
        still = []
        for x in naked:
            buy2 = (x["kind"] == "开") == (s > 0)
            lim2, px2 = x["lim2"], None
            if lim2 is not None and x["from2"] is not None and m2 is not None:
                X2 = x["from2"] + a * (m2 - x["from2"])
                if (X2 <= lim2 + EPS) if buy2 else (X2 >= lim2 - EPS):
                    px2 = rnd(X2, tick)
                    px2 = min(px2, lim2) if buy2 else max(px2, lim2)
            if px2 is None and lim2 is not None and (through(not buy2, lim2, nb2, na2, av2) or (av2 is not None and abs(av2 - lim2) < EPS)):
                px2 = lim2
            if px2 is not None:
                if mode == "flow" and x["q"] > 1:
                    px2 = px2 + (1 if buy2 else -1) * walk_extra(n2, buy2, x["q"], tick)
                sp = x["px1"] - px2
                if x["kind"] == "开":
                    pos.append([x["q"], sp])
                else:
                    rounds.append({"手数": x["q"], "开仓价差": x["osp"], "平仓价差": sp, "平仓秒": t2, "点数": s * (x["osp"] - sp)})
            else:
                ref = na2 if buy2 else nb2
                if ref is not None:
                    x["lim2"] = rnd(ref + tick if buy2 else ref - tick, tick)
                    x["from2"] = ref
                still.append(x)
        naked = still
    t, r1, r2, _, _ = S[-1]
    b1, a1 = lvl(r1, "bid", 0)[0], lvl(r1, "ask", 0)[0]
    b2, a2 = lvl(r2, "bid", 0)[0], lvl(r2, "ask", 0)[0]
    for q, sp in pos:
        if None in (a1, b1, a2, b2):
            continue
        csp = (a1 - b2) if s > 0 else (b1 - a2)
        if mode == "flow":
            csp += s * (walk_extra(r1, s > 0, q, tick) + walk_extra(r2, s < 0, q, tick))
        rounds.append({"手数": q, "开仓价差": sp, "平仓价差": csp, "平仓秒": t, "点数": s * (sp - csp), "备注": "末尾按对手价"})
    for x in (naked if mode == "flow" else []):  # 腿2 到末尾都没追到：按末尾对手价补（直接认亏）
        buy2 = (x["kind"] == "开") == (s > 0)
        p2 = a2 if buy2 else b2
        if p2 is None:
            continue
        sp = x["px1"] - p2
        if x["kind"] == "开":
            csp = (a1 - b2) if s > 0 else (b1 - a2)
            rounds.append({"手数": x["q"], "开仓价差": sp, "平仓价差": csp, "平仓秒": t, "点数": s * (sp - csp), "备注": "腿2 末尾补"})
        else:
            rounds.append({"手数": x["q"], "开仓价差": x["osp"], "平仓价差": sp, "平仓秒": t, "点数": s * (x["osp"] - sp), "备注": "腿2 末尾补"})
    return rounds, opened


MODEL_VERSION = "arrival-depth-2026-11-08-v1"
