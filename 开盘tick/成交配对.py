#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""商品期货套利成交数据分析 —— 确定性 FIFO 队列配对脚本。

用法:
    python analyze_trades.py <成交文件.csv|xlsx> [--multiplier ag=15,au=1000]
                             [--split-seconds 0] [--encoding gb18030]

stdout 输出一个 JSON，包含：组合汇总 / 交易明细 / 未平仓组合 / 异常 / 跳过平昨 / 提示。
大模型只需读取该 JSON 生成中文表格并解释，不要再逐行推理配对。

内置固定规则（与 SKILL.md 一致，不要更改）:
- 腿1 = 先成交的次主力/低成交量合约；腿2 = 腿1成交后追进去的主力合约，永远后成交。
- 价差 = 腿1成交价 - 腿2成交价，永不调换（组合名永远是 腿1-腿2）。
- 两腿 1:1。空开=卖腿1+买腿2；多开=买腿1+卖腿2；空平=买腿1+卖腿2；多平=卖腿1+买腿2。
- 配对依据：成交编号数值升序 + 买卖方向 + 开平 + 成交数量 + 逐笔待配队列（FIFO），
  不使用报单编号。
- 绝不去重：完全相同的行是真实的多笔成交（8 行相同 = 真实成交 8 手）。
- 平今平昨统一配腿；今日开仓FIFO优先，无先前开仓则期初未知，不反推历史开仓。
- 毛盈亏优先使用 CSV 的"平仓盈亏(逐笔)"；不联网、不查交易所合约乘数。
- 手续费使用 CSV 实际值，逐笔按配对手数比例归集；净盈亏 = 毛盈亏 - 手续费。
"""
import argparse
from bisect import bisect_right
from collections import deque
import math
import time
from datetime import date as calendar_date
from pathlib import Path
import csv
import json
import os
import re
import sys


# ---------------------------------------------------------------- 基础工具

def _emit(obj):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def die(msg, extra=None):
    obj = {"错误": msg}
    if extra:
        obj.update(extra)
    _emit(obj)
    sys.exit(1)


def norm_header(h):
    s = str(h).strip().replace('（', '(').replace('）', ')')
    return re.sub(r'\s+', '', s).lower()


def to_num(v):
    """把价格/手数/手续费等字段安全转成 float；空值返回 None。"""
    if v is None:
        return None
    s = str(v).strip().replace(',', '').replace('，', '')
    if s in ('', '-', '—', 'nan', 'None', 'null'):
        return None
    try:
        value = float(s)
        return value if math.isfinite(value) else None
    except ValueError:
        return None


def norm_side(v):
    s = str(v).strip().upper()
    if '买' in s or s in ('B', 'BUY', 'LONG'):
        return 'B'
    if '卖' in s or s in ('S', 'SELL', 'SHORT'):
        return 'S'
    return None


def norm_offset(v):
    """开平归类: open=开仓, close=平仓(含平今), yd=平昨。"""
    s = str(v).strip()
    if '昨' in s or 'YD' in s.upper():
        return 'yd'
    if '平' in s or 'CLOSE' in s.upper() or s.upper() == 'C':
        return 'close'
    if '开' in s or 'OPEN' in s.upper() or s.upper() == 'O':
        return 'open'
    # 纯数字时按 CTP 开平标志: 0=开仓 1=平仓 2=强平 3=平今 4=平昨
    if s in ('0',):
        return 'open'
    if s in ('1', '2', '3'):
        return 'close'
    if s in ('4',):
        return 'yd'
    return None


DATE_RE = re.compile(r'(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})')
D14_RE = re.compile(r'(?<!\d)(20\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(?!\d)')
D8_RE = re.compile(r'(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)')
TIME_RE = re.compile(r'(?<!\d)(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.(\d{1,6}))?(?!\d)')
T6_RE = re.compile(r'(?<!\d)(\d{2})(\d{2})(\d{2})(?!\d)')


def parse_time(dv, tv):
    """从 交易日+成交时间 提取排序键。返回 (tkey, tsec, has_date) 或 (None, None, False)。

    tkey: 'YYYYMMDDHHMMSSffffff' 定宽字符串，可直接字典序排序。
    tsec: 数值秒，用于 --split-seconds 间隔判断。
    """
    dv = '' if dv is None else str(dv).strip()
    tv = '' if tv is None else str(tv).strip()
    whole = (dv + ' ' + tv).strip() if dv and tv else (dv or tv)
    if not whole:
        return None, None, False

    # 紧凑格式 20260910210038（YYYYMMDDHHMMSS）
    m = D14_RE.search(whole)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh, mm, ss = int(m.group(4)), int(m.group(5)), int(m.group(6))
        tkey = '%04d%02d%02d%02d%02d%02d000000' % (y, mo, d, hh, mm, ss)
        tsec = calendar_date(y, mo, d).toordinal() * 86400 + hh * 3600 + mm * 60 + ss
        return tkey, tsec, True

    date = None
    m = DATE_RE.search(whole)
    if m:
        date = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        whole = whole[:m.start()] + ' ' + whole[m.end():]
    else:
        m = D8_RE.search(whole)
        if m:
            date = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
            whole = whole[:m.start()] + ' ' + whole[m.end():]

    hh = mm = ss = frac = 0
    m = TIME_RE.search(whole)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        ss = int(m.group(3) or 0)
        frac = int((m.group(4) or '0').ljust(6, '0'))
    else:
        m = T6_RE.search(whole)
        if m:
            hh, mm, ss = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if date is None and hh == 0 and mm == 0 and ss == 0 and frac == 0:
        return None, None, False

    if date is not None:
        y, mo, d = date
        dkey = '%04d%02d%02d' % (y, mo, d)
        dsec = calendar_date(y, mo, d).toordinal() * 86400
    else:
        dkey = '00000000'
        dsec = 0
    tkey = '%s%02d%02d%02d%06d' % (dkey, hh, mm, ss, frac)
    tsec = dsec + hh * 3600 + mm * 60 + ss + frac / 1e6
    return tkey, tsec, date is not None


def tkey_disp(tkey, include_date):
    if not tkey:
        return ''
    t = '%s:%s:%s' % (tkey[8:10], tkey[10:12], tkey[12:14])
    if include_date and tkey[:8] != '00000000':
        return '%s-%s-%s %s' % (tkey[0:4], tkey[4:6], tkey[6:8], t)
    return t


# ---------------------------------------------------------------- 数据结构

class Fill(object):
    __slots__ = ('rid', 'contract', 'side', 'off', 'price', 'qty', 'qty0',
                 'fee', 'pnl', 'tkey', 'tsec', 'rem', 'tdisp', 'trade_id', 'sequence', 'pnl_valid', 'source_off')

    def __init__(self, rid, contract, side, off, price, qty, fee, pnl,
                 tkey, tsec):
        self.rid = rid
        self.contract = contract
        self.side = side
        self.off = off
        self.source_off = off
        self.price = price
        self.qty = qty
        self.qty0 = qty
        self.fee = fee
        self.pnl = pnl
        self.tkey = tkey
        self.tsec = tsec
        self.rem = qty
        self.tdisp = ''
        self.trade_id = None
        self.sequence = rid
        self.pnl_valid = True


class Entry(object):
    """待配腿1队列项：每笔成交单独排队，不能合并非连续同合约成交。"""
    __slots__ = ('contract', 'fills')

    def __init__(self, f):
        self.contract = f.contract
        self.fills = [f]

    def remaining(self):
        return sum(x.rem for x in self.fills)

    def allocate(self, n):
        out = []
        for f in self.fills:
            if n <= 0:
                break
            if f.rem <= 0:
                continue
            t = min(f.rem, n)
            f.rem -= t
            n -= t
            out.append((f, t))
        return out


class Group(object):
    """一个组合在同一方向上连续成交合并成的开仓组/平仓组。"""
    __slots__ = ('off', 'l1c', 'l2c', 'dirn', 'qty', 'l1p', 'l2p', 'fee',
                 'pnl', 'closed', 'unmatched', 't1first', 't1last', 'tany',
                 'l1ends', 'l2ends', 'execution_parts')

    def __init__(self, off, l1c, l2c, dirn):
        self.off = off
        self.l1c = l1c
        self.l2c = l2c
        self.dirn = dirn          # 空开/多开/空平/多平
        self.qty = 0
        self.l1p = []             # [(Fill, taken)]
        self.l2p = []
        self.l1ends = []
        self.l2ends = []
        self.execution_parts = []  # (实际先成交的时间, 手数)，与规范化后的腿序分开
        self.fee = 0.0
        self.pnl = 0.0            # 仅平仓组累计 逐笔盈亏
        self.closed = 0           # 已被平仓组匹配的手数（开仓组用）
        self.unmatched = 0         # 平仓组匹配不到开仓的手数
        self.t1first = None
        self.t1last = None
        self.tany = None

    def add_l1(self, f, t):
        self.l1p.append((f, t))
        self.l1ends.append((self.l1ends[-1] if self.l1ends else 0) + t)
        self.qty += t
        self.fee += f.fee * t / f.qty0
        if self.off == 'close':
            self.pnl += f.pnl * t / f.qty0
        if f.tkey and (self.t1first is None or f.tkey < self.t1first):
            self.t1first = f.tkey
        if f.tkey and (self.t1last is None or f.tkey > self.t1last):
            self.t1last = f.tkey
        if f.tsec is not None:
            self.tany = f.tsec if self.tany is None else max(self.tany, f.tsec)

    def add_l2(self, f, t):
        self.l2p.append((f, t))
        self.l2ends.append((self.l2ends[-1] if self.l2ends else 0) + t)
        self.fee += f.fee * t / f.qty0
        if self.off == 'close':
            self.pnl += f.pnl * t / f.qty0
        if f.tsec is not None:
            self.tany = f.tsec if self.tany is None else max(self.tany, f.tsec)

    def wavg(self, portions):
        s = sum(f.price * t for f, t in portions)
        q = sum(t for _, t in portions)
        return s / q if q else 0.0

    def restore_execution_times(self):
        times = [key for key, _ in self.execution_parts if key]
        if times:
            self.t1first, self.t1last = min(times), max(times)

    def l1_wavg(self):
        return self.wavg(self.l1p)

    def l2_wavg(self):
        return self.wavg(self.l2p)

    def rids(self):
        return sorted(set(f.rid for f, _ in self.l1p + self.l2p))


class St(object):
    """配对全过程状态。"""
    __slots__ = ('pending', 'current', 'done_opens', 'opens', 'closes',
                 'trades', 'trade_map', 'split', 'mult', 'notices',
                 'yd_rows', 'yd_qty', 'yd_pnl', 'yd_fee', 'allow_cross_product',
                 'leg2', 'unmatched_leg2', 'skip_yesterday', 'historical', 'contract_names', 'reversed_pairs')

    def __init__(self, split, mult, allow_cross_product=False, leg2=None, skip_yesterday=False, contract_names=None, reversed_pairs=()):
        # pending[off][side] = [Entry, ...]，off in ('open','close')，side B/S
        self.pending = {'open': {'S': [], 'B': []},
                        'close': {'S': [], 'B': []}}
        self.current = {}          # (off, l1c, l2c, dirn) -> Group
        self.done_opens = {}       # (l1c, l2c, 开仓方向) -> [Group] FIFO
        self.opens = []
        self.closes = []
        self.trades = []           # [{'O':Group,'C':Group,'qty':int}]
        self.trade_map = {}
        self.split = split
        self.mult = mult
        self.allow_cross_product = allow_cross_product
        self.leg2 = leg2 or {}
        self.unmatched_leg2 = []
        self.skip_yesterday = skip_yesterday
        self.historical = {}
        self.contract_names = contract_names or {}
        self.reversed_pairs = set(reversed_pairs)
        self.notices = []
        self.yd_rows = 0
        self.yd_qty = 0.0
        self.yd_pnl = 0.0
        self.yd_fee = 0.0


# ---------------------------------------------------------------- 配对核心

def dirn_for(off, side):
    # 进入的成交作为腿2，与方向相反的待配腿1组成一组
    if off == 'open':
        return '空开' if side == 'B' else '多开'
    return '空平' if side == 'S' else '多平'


def group_slice(g, start, qty):
    """按手数位置截取真实成交份额；累计数量索引避免反复扫描已用成交。"""
    part = Group(g.off, g.l1c, g.l2c, g.dirn)
    for portions, ends, add in ((g.l1p, g.l1ends, part.add_l1),
                                (g.l2p, g.l2ends, part.add_l2)):
        cursor = start
        stop = start + qty
        i = bisect_right(ends, start)
        while i < len(portions) and cursor < stop:
            f, n = portions[i]
            take = min(ends[i], stop) - cursor
            if take > 0:
                add(f, take)
                cursor += take
            i += 1
    cursor = 0
    for key, n in g.execution_parts:
        take = min(cursor + n, start + qty) - max(cursor, start)
        if take > 0:
            part.execution_parts.append((key, take))
        cursor += n
        if cursor >= start + qty:
            break
    part.restore_execution_times()
    return part


def append_part(target, part):
    for f, n in part.l1p:
        target.add_l1(f, n)
    for f, n in part.l2p:
        target.add_l2(f, n)
    target.execution_parts.extend(part.execution_parts)
    target.restore_execution_times()


def current_group(st, off, l1c, l2c, dirn, f):
    key = (off, l1c, l2c, dirn)
    g = st.current.get(key)
    if (g is not None and st.split > 0 and f.tsec is not None
            and g.tany is not None and f.tsec - g.tany > st.split):
        finalize_group(st, key, g)
        g = None
    if g is None:
        g = Group(off, l1c, l2c, dirn)
        st.current[key] = g
    return g


def finalize_group(st, key, g):
    st.current.pop(key, None)
    if g.off == 'open':
        st.done_opens.setdefault((g.l1c, g.l2c, g.dirn), deque()).append(g)
        st.opens.append(g)
    else:
        st.closes.append(g)


def finalize_involving(st, contract, off_kind):
    """相反类别的成交到达时，把涉及该合约的当前累积组定案。"""
    contract = st.contract_names.get(contract, contract)
    for key, g in list(st.current.items()):
        if g.off == off_kind and (g.l1c == contract or g.l2c == contract):
            finalize_group(st, key, g)


def match_close(st, g, take):
    """消耗实际开仓份额和本次新增平仓份额，不能按整组平均分摊。"""
    open_dirn = '空开' if g.dirn == '空平' else '多开'
    opens = st.done_opens.get((g.l1c, g.l2c, open_dirn), deque())
    q = take
    close_start = g.qty - take
    while q > 0 and opens:
        o = opens[0]
        avail = o.qty - o.closed
        if avail <= 0:
            opens.popleft()
            continue
        t = min(avail, q)
        k = (id(o), id(g))
        tr = st.trade_map.get(k)
        if tr is None:
            tr = {'O': Group(o.off, o.l1c, o.l2c, o.dirn),
                  'C': Group(g.off, g.l1c, g.l2c, g.dirn), 'qty': 0.0}
            st.trade_map[k] = tr
            st.trades.append(tr)
        append_part(tr['O'], group_slice(o, o.closed, t))
        append_part(tr['C'], group_slice(g, close_start, t))
        tr['qty'] += t
        o.closed += t
        close_start += t
        q -= t
        if o.closed >= o.qty:
            opens.popleft()
    if q > 0:
        if st.skip_yesterday:
            g.unmatched += q
        else:
            # 此刻没有今日开仓可用，不能用未来开仓倒配。
            history = st.historical.setdefault(id(g), Group(g.off, g.l1c, g.l2c, g.dirn))
            append_part(history, group_slice(g, close_start, q))


def consume(st, f):
    """只有固定腿2可以消耗对应品种的待配腿1，腿1之间不能互配。"""
    if f.contract not in st.leg2.values():
        return
    entries = st.pending[f.off]['B' if f.side == 'S' else 'S']
    i = 0
    while f.rem > 0 and i < len(entries):
        e = entries[i]
        if st.leg2.get(product(e.contract)) != f.contract:
            i += 1
            continue
        if e.contract == f.contract:
            i += 1
            continue
        if not st.allow_cross_product and product(e.contract) != product(f.contract):
            i += 1
            continue
        take = min(f.rem, e.remaining())
        if take > 0:
            # 配腿仍按实际先后；开平 FIFO 只使用真实组合身份。
            l1 = st.contract_names.get(e.contract, e.contract)
            l2 = st.contract_names.get(f.contract, f.contract)
            reverse = (l1, l2) in st.reversed_pairs
            direction = dirn_for(f.off, f.side)
            if reverse:
                l1, l2 = l2, l1
                direction = {'多开': '空开', '空开': '多开', '多平': '空平', '空平': '多平'}[direction]
            g = current_group(st, f.off, l1, l2, direction, f)
            portions = e.allocate(take)
            if reverse:
                # 价格/费用按规范化的腿保存，时间仍表示实际先成交的那条腿。
                g.add_l1(f, take)
                for sub, t in portions:
                    g.add_l2(sub, t)
            else:
                for sub, t in portions:
                    g.add_l1(sub, t)
                g.add_l2(f, take)
            g.execution_parts.extend((sub.tkey, t) for sub, t in portions)
            g.restore_execution_times()
            f.rem -= take
            if f.off == 'close':
                match_close(st, g, take)
        if e.remaining() <= 0:
            entries.pop(i)
        else:
            i += 1


def pend(st, f):
    """每笔剩余成交独立入队，保持全局 FIFO 先后。"""
    st.pending[f.off][f.side].append(Entry(f))


def process_fill(st, f):
    if f.off == 'yd':
        st.yd_rows += 1
        st.yd_qty += f.qty
        st.yd_pnl += f.pnl
        st.yd_fee += f.fee
        if st.skip_yesterday:
            return
        f.off = 'close'
    if f.off == 'open':
        # 新开仓到达 → 涉及该合约的当前平仓组定案（新一轮平仓结束）
        finalize_involving(st, f.contract, 'close')
    else:
        # 平仓到达 → 涉及该合约的当前开仓组定案（可供 FIFO 平仓匹配）
        finalize_involving(st, f.contract, 'open')
    consume(st, f)
    if f.rem > 0:
        if f.contract in st.leg2.values():
            # 此时没有足够的先成交腿1；不能留到未来反转两腿先后。
            st.unmatched_leg2.append(f)
        else:
            pend(st, f)


# ---------------------------------------------------------------- 读取文件

HEADER_EXACT = {
    'contract': ['合约', '合约代码', '合约名称', '合约编号', 'instrument',
                 'instrumentid'],
    'side': ['买卖', '买卖方向', '方向', '交易方向', '买卖标志'],
    'offset': ['开平', '开平标志', '开平类型', '开平方向'],
    'price': ['成交价格', '成交价', '价格', '成交单价', 'price'],
    'qty': ['成交数量', '成交手数', '手数', '数量', '成交量'],
    'fee': ['手续费', '费用', '佣金'],
    'pnl': ['平仓盈亏(逐笔)', '逐笔平仓盈亏'],
    'time': ['成交时间', '成交日期时间', '时间'],
    'date': ['交易日', '交易日期', '日期'],
    'trade_id': ['成交编号', '成交序号', 'tradeid', 'trade_id'],
}
HEADER_FUZZY = {
    'contract': lambda h: '合约' in h,
    'side': lambda h: '买卖' in h or h == '方向',
    'offset': lambda h: '开平' in h,
    'price': lambda h: '价格' in h or '成交价' in h,
    'qty': lambda h: ('手数' in h or '数量' in h or '成交量' in h
                      or h.endswith('量')),
    'fee': lambda h: '手续费' in h or '佣金' in h or '费用' in h,
    'pnl': lambda h: '逐笔' in h and '盈亏' in h,
    'time': lambda h: '时间' in h,
    'date': lambda h: '交易日' in h or '日期' in h,
}


def resolve_columns(rows):
    headers = []
    for k in (rows[0].keys() if rows else []):
        if k is None:
            continue
        headers.append(k)
    nh = {norm_header(h): h for h in headers}
    hmap = {}
    for key, cands in HEADER_EXACT.items():
        for c in cands:
            if norm_header(c) in nh:
                hmap[key] = nh[norm_header(c)]
                break
    for key, pred in HEADER_FUZZY.items():
        if key in hmap:
            continue
        for h in headers:
            n = norm_header(h)
            if n and pred(n):
                hmap[key] = h
                break
    required = ['contract', 'side', 'offset', 'price', 'qty']
    missing = [k for k in required if k not in hmap]
    if missing:
        die('缺少必要字段: %s' % '、'.join(missing),
            {'识别到的字段': {k: hmap[k] for k in hmap},
             '文件表头': headers})
    return hmap


def load_rows(path, encoding):
    if path.lower().endswith(('.xlsx', '.xls')):
        try:
            import pandas
        except ImportError:
            die('XLSX 需要 pandas + openpyxl。请把文件另存为 CSV，'
                '或 pip install pandas openpyxl 后重试。')
        df = pandas.read_excel(path)
        return [dict(r) for r in df.to_dict('records')]
    encodings = [encoding] if encoding else [
        'utf-8-sig', 'gb18030', 'utf-16', 'big5']
    last_err = None
    for enc in encodings:
        try:
            with open(path, 'r', encoding=enc, newline='') as fh:
                first = fh.readline()
                if not first.strip():
                    continue
                best = max([',', '\t', ';', '|'], key=first.count)
                if first.count(best) == 0:
                    best = ','
                fh.seek(0)
                rows = [dict(r) for r in csv.DictReader(fh, delimiter=best)]
                if rows:
                    return rows
        except (UnicodeDecodeError, UnicodeError) as e:
            last_err = str(e)
        except LookupError:
            die('不支持的编码: %s' % encoding)
    die('无法读取文件（编码或格式无法识别）。%s' % ('最后错误: ' + last_err
                                              if last_err else ''))


def build_fills(rows, hmap):
    fills, parse_errors = [], []
    summary_rows = 0
    pnl_col = 'pnl' in hmap
    any_pnl = False
    for i, r in enumerate(rows, start=1):
        vals_empty = all(v in (None, '') for v in r.values())
        if vals_empty:
            continue
        contract = str(r.get(hmap['contract']) or '').strip()
        if contract in ('', '合计', '总计', '小计', '汇总') or '合计' in contract:
            summary_rows += 1
            continue
        side = norm_side(r.get(hmap['side']))
        off = norm_offset(r.get(hmap['offset']))
        price = to_num(r.get(hmap['price']))
        qty = to_num(r.get(hmap['qty']))
        fee = to_num(r.get(hmap.get('fee')))
        fee = 0.0 if fee is None else fee
        pnl = to_num(r.get(hmap.get('pnl')))
        pnl_valid = pnl is not None
        if pnl is None:
            pnl = 0.0
        elif pnl != 0:
            any_pnl = True
        bad = None
        if side is None:
            bad = '买卖方向无法识别: %r' % r.get(hmap['side'])
        elif off is None:
            bad = '开平标志无法识别: %r' % r.get(hmap['offset'])
        elif price is None:
            bad = '成交价格无法识别: %r' % r.get(hmap['price'])
        elif qty is None or qty <= 0:
            bad = '成交数量无效: %r' % r.get(hmap['qty'])
        if bad:
            parse_errors.append({'行号': i, '原因': bad})
            continue
        try:
            tkey, tsec, _ = parse_time(
                r.get(hmap['date']) if 'date' in hmap else None,
                r.get(hmap['time']) if 'time' in hmap else None)
        except ValueError:
            # 日期无效不应阻止使用有效成交编号排序。
            tkey, tsec = None, None
        f = Fill(i, contract, side, off, price, qty, fee, pnl, tkey, tsec)
        f.pnl_valid = pnl_valid
        if 'trade_id' in hmap:
            raw_value = r.get(hmap['trade_id'])
            raw_id = '' if raw_value is None else str(raw_value).strip()
            if not re.fullmatch(r'\d+(?:\.0+)?', raw_id):
                die('成交编号缺失或不是非负整数，不能可靠排序。', {'行号': i})
            f.trade_id = int(raw_id.split('.')[0])
        fills.append(f)
    return fills, parse_errors, summary_rows, pnl_col, any_pnl


def normalize_times(fills, notices):
    """补齐缺失日期、排序、生成显示时间。"""
    has_any_date = any(f.tkey and f.tkey[:8] != '00000000' for f in fills)
    if has_any_date:
        known = None
        for f in fills:
            if f.tkey and f.tkey[:8] != '00000000':
                known = f.tkey[:8]
            elif f.tkey:
                f.tkey = known + f.tkey[8:] if known else f.tkey
    numbered = bool(fills) and all(f.trade_id is not None for f in fills)
    if numbered:
        fills.sort(key=lambda f: f.trade_id)
        order_note = '已按成交编号数值升序排序（编号小的先成交），不使用报单编号。'
        if len({f.trade_id for f in fills}) < len(fills):
            notices.append('存在相同成交编号，全部保留且同编号保持文件原行序；编号相同时不能进一步确认先后。')
    elif fills and all(f.tkey for f in fills):
        fills.sort(key=lambda f: f.tkey)
        order_note = '已按成交时间排序，同一时刻保持文件原始顺序。'
        notices.append('文件没有成交编号，已退回时间排序；同秒内顺序未验证，需要可靠腿序时请提供含成交编号的导出文件。')
    elif fills:
        order_note = '时间列缺失或无法解析，按文件原始顺序处理。'
        notices.append('缺少可用成交编号且时间不完整，文件原行序未验证，无法确认真实先后。')
    else:
        order_note = ''
    for sequence, f in enumerate(fills):
        f.sequence = sequence
    if numbered and not all(f.tkey for f in fills):
        notices.append('部分时间无法解析；成交编号排序仍有效，相关时间显示为空。')
    # 是否所有行同一天
    dates = set(f.tkey[:8] for f in fills if f.tkey) if fills else set()
    include_date = has_any_date and len(dates) > 1
    for f in fills:
        f.tdisp = tkey_disp(f.tkey, include_date) if f.tkey else ''
    # 疑似按合约分组（非时间序）提醒
    if not numbered and len(fills) > 2:
        seq = [f.contract for f in fills]
        uniq = set(seq)
        if len(uniq) > 1:
            trans = sum(1 for a, b in zip(seq, seq[1:]) if a != b)
            if trans <= 2 * (len(uniq) - 1):
                notices.append(
                    '文件疑似按合约分组而非按成交时间导出，同秒内腿1/腿2先后'
                    '可能失真。建议改用按成交时间排序的导出文件重新分析。')
    return order_note


# ---------------------------------------------------------------- 盈亏计算

def product(contract):
    m = re.match(r'([A-Za-z]+)', contract)
    return m.group(1).lower() if m else ''


def fmt2(v):
    r = round(v + 0.0, 2)
    return 0.0 if r == 0 else r


def fmt4(v):
    r = round(v + 0.0, 4)
    return 0.0 if r == 0 else r


def fallback_gross(o, c, q, mult, notices):
    """无"平仓盈亏(逐笔)"时的备用计算：按两腿分别算，乘数只认用户提供的。"""
    if o.dirn == '空开':
        pts1 = o.l1_wavg() - c.l1_wavg()   # 腿1 空头
        pts2 = c.l2_wavg() - o.l2_wavg()   # 腿2 多头
    else:
        pts1 = c.l1_wavg() - o.l1_wavg()
        pts2 = o.l2_wavg() - c.l2_wavg()
    p1, p2 = product(o.l1c), product(c.l2c)
    m1 = mult.get(p1)
    m2 = mult.get(p2)
    if m1 is not None and m2 is not None:
        return (pts1 * m1 + pts2 * m2) * q
    if m1 is not None and p1 == p2:
        return (pts1 + pts2) * m1 * q
    notices.append('缺少"平仓盈亏(逐笔)"字段且未提供合约乘数，毛盈亏为'
                   '点数×手数（未乘合约乘数）；净盈亏留空，不与人民币手续费相减。需要人民币金额请提供乘数，'
                   '例如 --multiplier %s=15' % (p1 or 'ag'))
    return (pts1 + pts2) * q


# ---------------------------------------------------------------- 主流程

def resolve_leg2(fills, specified, allow_cross_product, notices, skip_yesterday=False):
    """优先用户指定；仅两合约文件可由先成交为腿1确定另一合约为腿2。"""
    result = dict(specified or {})
    for prefix, contract in result.items():
        if not re.fullmatch(r'[a-z]+', prefix) or not re.fullmatch(r'[A-Za-z]+\d+', contract):
            die('固定腿2格式应为 品种=合约，例如 ag=ag2610。')
        if not allow_cross_product and product(contract) != prefix:
            die('跨品种固定腿2需要用户明确启用 --allow-cross-product。')
    contracts = {}
    first = {}
    for f in fills:
        if f.off == 'yd' and skip_yesterday:
            continue
        prefix = product(f.contract)
        contracts.setdefault(prefix, set()).add(f.contract)
        first.setdefault(prefix, f.contract)
    for prefix, members in contracts.items():
        if prefix in result:
            continue
        # 跨品种目标合约不是另一个需要推断腿2的腿1品种。
        if members.issubset(set(result.values())):
            continue
        if len(members) == 2 and not allow_cross_product:
            result[prefix] = next(c for c in members if c != first[prefix])
            notices.append('%s 仅有两个纳入分析的合约，按先成交为腿1锁定固定腿2=%s。' %
                           (prefix, result[prefix]))
        elif len(members) > 1:
            die('无法唯一确定固定腿2，请提供 --leg2 品种=合约；不能把任意后到合约当腿2。',
                {'待确认品种': prefix, '合约': sorted(members)})
    return result


def analyze(path, encoding=None, multipliers=None, split_seconds=0, allow_cross_product=False, leg2=None, skip_yesterday=False, *, contract_names=None, reversed_pairs=()):
    notices = []
    rows = load_rows(path, encoding)
    if not rows:
        die('文件没有数据行。')
    hmap = resolve_columns(rows)
    (fills, parse_errors, summary_rows, pnl_col, any_pnl_raw
     ) = build_fills(rows, hmap)
    if 'fee' not in hmap:
        notices.append('文件缺少手续费字段，手续费按 0 处理。')
    order_note = normalize_times(fills, notices)
    fixed_leg2 = resolve_leg2(fills, leg2, allow_cross_product, notices, skip_yesterday)

    st = St(split_seconds, multipliers or {}, allow_cross_product, fixed_leg2, skip_yesterday, contract_names, reversed_pairs)
    for f in fills:
        process_fill(st, f)
    for key, g in list(st.current.items()):
        finalize_group(st, key, g)

    # 字段存在时零值仍是有效盈亏；缺值不得偷偷按零计算或混入备用单位。
    pnl_source = ('CSV字段"平仓盈亏(逐笔)"' if pnl_col else
                  '备用计算（CSV无"平仓盈亏(逐笔)"列）')
    st.trades.sort(key=lambda tr: (tr['O'].l1p[0][0].sequence,
                                   tr['C'].l1p[0][0].sequence))
    details = []
    summary = {}
    for idx, tr in enumerate(st.trades, start=1):
        o, c, q = tr['O'], tr['C'], tr['qty']
        valid_pnl = all(f.pnl_valid for f, _ in c.l1p + c.l2p)
        contains_yd = any(f.source_off == 'yd' for f, _ in c.l1p + c.l2p)
        have_mult = all(product(k) in st.mult for k in (o.l1c, o.l2c))
        currency = pnl_col or all(product(k) in st.mult for k in (o.l1c, o.l2c))
        gross = (c.pnl if valid_pnl else None) if pnl_col else \
            fallback_gross(o, c, q, st.mult, notices)
        if pnl_col and not valid_pnl:
            notices.append('部分已配平仓成交缺少有效逐笔盈亏，该明细毛盈亏及净盈亏留空；请补全源数据。')
        fee = o.fee + c.fee
        if contains_yd:
            # 回报盈亏采用账户旧仓成本，不能冒充今日流水匹配的收益。
            gross = fallback_gross(o, c, q, st.mult, []) if have_mult else None
            currency = True
            notices.append('今日流水配对涉及原始平昨：成交回报盈亏单独保留；未提供乘数时今日配对人民币毛/净盈亏留空，另列今日开平点数。')
        net = gross - fee if currency and gross is not None else None
        row = {
            '序号': idx,
            '组合': '%s-%s' % (o.l1c, o.l2c),
            '开仓方向': o.dirn,
            '手数': int(q) if q == int(q) else q,
            '开仓时间': span_disp(o),
            '开仓点位': fmt4(o.l1_wavg() - o.l2_wavg()),
            '平仓时间': span_disp(c),
            '平仓点位': fmt4(c.l1_wavg() - c.l2_wavg()),
            '毛盈亏': fmt2(gross) if gross is not None else None,
            '手续费': fmt2(fee),
            '净盈亏': fmt2(net) if net is not None else None,
            '盈亏单位': '元' if currency else '点数×手数',
            '仓位来源': '今日记录FIFO',
            '含原始平昨': contains_yd,
            '成交回报盈亏': fmt2(c.pnl) if pnl_col and valid_pnl else None,
            '今日开平点数': fmt4(fallback_gross(o, c, q, {}, [])),
            '腿1开仓均价': fmt4(o.l1_wavg()),
            '腿2开仓均价': fmt4(o.l2_wavg()),
            '腿1平仓均价': fmt4(c.l1_wavg()),
            '腿2平仓均价': fmt4(c.l2_wavg()),
            '开仓行号': o.rids(),
            '开仓成交编号': sorted(set(f.trade_id for f, _ in o.l1p + o.l2p if f.trade_id is not None)),
            '平仓行号': c.rids(),
            '平仓成交编号': sorted(set(f.trade_id for f, _ in c.l1p + c.l2p if f.trade_id is not None)),
        }
        details.append(row)
        key = (row['组合'], row['盈亏单位'])
        s = summary.setdefault(key, {'组合': row['组合'], '完整开平手数': 0,
                                    '毛盈亏': 0.0, '手续费': 0.0, '净盈亏': 0.0,
                                    '盈亏单位': row['盈亏单位']})
        s['完整开平手数'] += q
        for field, value in [('毛盈亏', gross), ('手续费', fee), ('净盈亏', net)]:
            s[field] = None if value is None or s[field] is None else s[field] + value

    summary_rows_out = []
    for key in sorted(summary):
        entry = dict(summary[key])
        for field in ('毛盈亏', '手续费', '净盈亏'):
            entry[field] = fmt2(entry[field]) if entry[field] is not None else None
        summary_rows_out.append(entry)
    units = {x['盈亏单位'] for x in summary.values()}
    total = {'组合': '合计',
             '完整开平手数': sum(x['完整开平手数'] for x in summary.values()),
             '盈亏单位': next(iter(units)) if len(units) == 1 else '混合单位' if units else '元'}
    for field in ('毛盈亏', '手续费', '净盈亏'):
        values = [x[field] for x in summary.values()]
        total[field] = (None if any(v is None for v in values) or
                        (field != '手续费' and len(units) > 1)
                        else fmt2(sum(values)))
    if len(units) > 1:
        notices.append('结果含不同盈亏单位，毛盈亏及净盈亏不跨单位合计；手续费单位始终为元。')
    summary_rows_out.append(total)

    historical = []
    for c in st.historical.values():
        valid_pnl = all(f.pnl_valid for f, _ in c.l1p + c.l2p)
        historical.append({
            '组合': '%s-%s' % (c.l1c, c.l2c), '平仓方向': c.dirn,
            '手数': c.qty, '仓位来源': '期初/文件外仓位（按今日流水推定）',
            '开仓时间': None, '开仓点位': None, '开仓手续费': None,
            '平仓时间': span_disp(c), '平仓点位': fmt4(c.l1_wavg()-c.l2_wavg()),
            '平仓手续费': fmt2(c.fee),
            '成交回报盈亏': fmt2(c.pnl) if pnl_col and valid_pnl else None,
            '毛盈亏': None, '净盈亏': None,
            '含原始平昨': any(f.source_off == 'yd' for f, _ in c.l1p+c.l2p),
            '平仓行号': c.rids(),
            '平仓成交编号': sorted({f.trade_id for f, _ in c.l1p+c.l2p if f.trade_id is not None})})

    # ---- 未平仓组合
    open_positions = []
    for o in st.opens:
        rem = o.qty - o.closed
        if rem > 1e-9:
            o = group_slice(o, o.closed, rem)
            open_positions.append({
                '组合': '%s-%s' % (o.l1c, o.l2c),
                '方向': o.dirn,
                '未平手数': int(rem) if rem == int(rem) else rem,
                '开仓时间': span_disp(o),
                '开仓点位': fmt4(o.l1_wavg() - o.l2_wavg()),
            })

    # ---- 异常
    anomalies = []
    for f in st.unmatched_leg2:
        anomalies.append({'类型': '固定腿2未配到足够的先成交腿1', '合约': f.contract,
                          '时间': f.tdisp, '方向': ('买' if f.side == 'B' else '卖') +
                          ('开' if f.off == 'open' else '平'),
                          '剩余未配手数': f.rem, '成交编号': f.trade_id, '行号': f.rid})
    for off in ('open', 'close'):
        for side in ('S', 'B'):
            for e in st.pending[off][side]:
                dir_txt = {'open': {'S': '卖开', 'B': '买开'},
                           'close': {'S': '卖平', 'B': '买平'}}[off][side]
                typ = ('开仓腿1未配到主力腿2'
                       if off == 'open' else '平仓腿1未配到另一腿'
                       '（可能平仓超开仓或方向不符）')
                first = min((f for f in e.fills), key=lambda f: f.tkey or '')
                anomalies.append({
                    '类型': typ,
                    '合约': e.contract,
                    '时间': first.tdisp,
                    '方向': dir_txt,
                    '成交编号': first.trade_id,
                    '行号': first.rid,
                    '剩余未配手数': int(e.remaining())
                        if e.remaining() == int(e.remaining()) else e.remaining(),
                })
    for c in st.closes:
        if c.unmatched > 1e-9:
            open_dirn = '空开' if c.dirn == '空平' else '多开'
            other = '多开' if open_dirn == '空开' else '空开'
            note = ''
            has_same = (c.l1c, c.l2c, open_dirn) in st.done_opens
            has_other = (c.l1c, c.l2c, other) in st.done_opens
            if not has_same and has_other:
                note = '该组合只有%s却出现%s，方向不符' % (other, c.dirn)
            anomalies.append({
                '类型': '平仓数量超过已开仓数量或无对应开仓',
                '组合': '%s-%s' % (c.l1c, c.l2c),
                '时间': span_disp(c),
                '方向': c.dirn,
                '剩余未配手数': int(c.unmatched)
                    if c.unmatched == int(c.unmatched) else c.unmatched,
                '说明': note,
            })
    for pe in parse_errors:
        anomalies.append({'类型': '解析失败行', '行号': pe['行号'],
                          '原因': pe['原因']})

    # 去重提示（同一内容提示可能从 fallback_gross 反复追加）
    seen = set()
    uniq_notices = []
    for n in notices:
        if n not in seen:
            seen.add(n)
            uniq_notices.append(n)

    return {
        '文件': path,
        '提示': uniq_notices,
        '数据概况': {
            '配对器版本': 'canonical-fifo-2026-11-17',
            '总数据行': len(rows),
            '纳入配对行数': len(fills) - (st.yd_rows if skip_yesterday else 0),
            '跳过汇总行': summary_rows,
            '成交顺序': order_note,
            '配对范围': '允许跨品种（用户明确启用）' if allow_cross_product else '仅同品种跨月',
            '固定腿2': fixed_leg2,
            '持仓口径': '兼容旧版：配对前跳过平昨' if skip_yesterday else '今日流水FIFO；无先前今日开仓的完整平仓记为期初/文件外仓位',
        },
        '跳过平昨': {
            '行数': st.yd_rows if skip_yesterday else 0,
            '手数': st.yd_qty if skip_yesterday else 0,
            '逐笔盈亏合计': fmt2(st.yd_pnl) if skip_yesterday else 0,
            '手续费合计': fmt2(st.yd_fee) if skip_yesterday else 0,
        },
        '原始平昨统计': {'行数': st.yd_rows, '手数': st.yd_qty,
                         '逐笔盈亏合计': fmt2(st.yd_pnl), '手续费合计': fmt2(st.yd_fee)},
        '盈亏来源': pnl_source,
        '组合汇总': summary_rows_out,
        '交易明细': details,
        '未平仓组合': open_positions,
        '期初仓位平仓': historical,
        '异常': anomalies,
    }


def span_disp(g):
    if not g.t1first or not g.t1last:
        return ''
    include_date = len(set(f.tkey[:8] for f, _ in g.l1p if f.tkey)) > 1
    a = tkey_disp(g.t1first, include_date)
    b = tkey_disp(g.t1last, include_date)
    return a if a == b else '%s–%s' % (a, b)


def parse_multipliers(s):
    out = {}
    if not s:
        return out
    for part in re.split(r'[,，;；]', s):
        part = part.strip()
        if not part:
            continue
        kv = re.split(r'[=:：]', part)
        if len(kv) != 2 or not kv[0].strip():
            die('--multiplier 格式应为 品种=乘数,品种=乘数，'
                '例如 ag=15,au=1000')
        try:
            out[kv[0].strip().lower()] = float(kv[1])
        except ValueError:
            die('--multiplier 乘数必须是数字: %r' % part)
        if not math.isfinite(out[kv[0].strip().lower()]) or out[kv[0].strip().lower()] <= 0:
            die('--multiplier 乘数必须是有限正数。')
    return out


def render_markdown(result, include_yesterday=False):
    """直接渲染确定性结果，避免模型重复读取、抄录或重新计算。"""
    def cell(value):
        if value is None:
            return '无'
        return str(value).replace('|', '\\|').replace('\r', ' ').replace('\n', ' ')

    lines = ['# 成交记录配对结果', '',
             '配对依据：成交先后、反方向、相同开平类别、1:1 手数及 FIFO。', '',
             '配对范围：' + result['数据概况']['配对范围'] + '。', '',
             '固定腿2：' + '，'.join('%s=%s' % item for item in result['数据概况']['固定腿2'].items()) + '。', '',
             result['数据概况']['成交顺序'], '',
             '盈亏来源：' + result['盈亏来源'] + '。手续费单位：元。', '',
             '时间区间表示本次实际配到的腿1成交时间；点位为腿1减腿2。', '',
             '持仓口径：' + result['数据概况']['持仓口径'] + '。', '',
             '原始平昨：%s 行；配对前跳过：%s 行。' %
             (result['原始平昨统计']['行数'], result['跳过平昨']['行数']), '',
             '期初仓位是本文件未见先前开仓的推定，不能据此确认实际持仓日期；“无”表示信息未知，并非数值0。', '',
             '成交回报盈亏是原文件账户口径；涉及平昨时，与今日开平点数及今日配对收益分开看。', '']
    for notice in result['提示']:
        lines += ['- ' + notice]
    lines += ['']

    def table(title, rows, columns):
        lines.extend(['## ' + title, ''])
        if not rows:
            lines.extend(['无。', ''])
            return
        lines.append('| ' + ' | '.join(columns) + ' |')
        lines.append('| ' + ' | '.join('---' for _ in columns) + ' |')
        for row in rows:
            lines.append('| ' + ' | '.join(cell(row.get(k, '')) for k in columns) + ' |')
        lines.append('')

    table('组合汇总', result['组合汇总'],
          ['组合', '完整开平手数', '毛盈亏', '手续费', '净盈亏', '盈亏单位'])
    columns = ['序号', '组合', '开仓方向', '手数', '开仓时间', '开仓点位',
               '平仓时间', '平仓点位', '毛盈亏', '手续费', '净盈亏', '盈亏单位']
    if any(row['含原始平昨'] for row in result['交易明细']):
        columns += ['含原始平昨', '成交回报盈亏', '今日开平点数']
    table('交易明细', result['交易明细'], columns)
    table('期初仓位平仓（开仓未知）', result['期初仓位平仓'],
          ['组合', '平仓方向', '手数', '开仓时间', '开仓点位', '平仓时间',
           '平仓点位', '成交回报盈亏', '平仓手续费', '开仓手续费', '净盈亏'])
    table('未平仓组合', result['未平仓组合'],
          ['组合', '方向', '未平手数', '开仓时间', '开仓点位'])
    table('异常', result['异常'],
          ['类型', '组合', '合约', '时间', '方向', '剩余未配手数', '成交编号', '行号', '原因', '说明'])
    if include_yesterday:
        table('跳过平昨统计' if result['跳过平昨']['行数'] else '原始平昨统计',
              [result['原始平昨统计']],
              ['行数', '手数', '逐笔盈亏合计', '手续费合计'])
    return '\n'.join(lines)


def main():
    ap = argparse.ArgumentParser(
        description='商品期货套利成交数据确定性 FIFO 配对分析')
    ap.add_argument('file', help='成交文件路径（CSV / XLSX）')
    ap.add_argument('--multiplier', default='',
                    help='备用计算的合约乘数，如 ag=15,au=1000（仅当文件'
                         '缺少"平仓盈亏(逐笔)"时使用）')
    ap.add_argument('--split-seconds', type=float, default=0,
                    help='同组合间隔超过该秒数的开仓视为不同批次；'
                         '默认 0 不拆分（汇总金额不受影响）')
    ap.add_argument('--encoding', default=None,
                    help='手动指定文件编码，如 gb18030 / utf-8-sig')
    ap.add_argument('--output', help='完整 JSON 输出路径；使用文件输出时 stdout 仅返回简短摘要')
    ap.add_argument('--report', help='直接生成中文 Markdown 表格的路径')
    ap.add_argument('--include-yesterday', action='store_true', help='报告展示平昨统计')
    ap.add_argument('--allow-cross-product', action='store_true',
                    help='仅用户明确说明跨品种交易时启用；默认只在同品种内配对')
    ap.add_argument('--leg2', default='', help='本文件固定腿2，例如 ag=ag2610,cu=cu2610,sc=sc2610')
    ap.add_argument('--skip-yesterday', action='store_true', help='仅兼容旧版：配对前跳过平昨；默认平今平昨统一参与两腿配对')
    args = ap.parse_args()
    if not os.path.isfile(args.file):
        die('文件不存在: %s' % args.file)
    if not math.isfinite(args.split_seconds) or args.split_seconds < 0:
        die('--split-seconds 必须为有限非负数。')
    targets = [Path(p).resolve() for p in (args.output, args.report) if p]
    if len(set(targets)) != len(targets) or Path(args.file).resolve() in targets:
        die('输入文件、JSON 输出和报告必须使用不同路径。')
    if any(p.exists() for p in targets):
        die('输出文件已存在，请换一个文件名，以保留已有文件。')
    started = time.perf_counter()
    fixed_leg2 = {}
    for entry in re.split(r'[,，]', args.leg2):
        if not entry.strip():
            continue
        fields = entry.strip().split('=')
        if len(fields) != 2 or fields[0].strip().lower() in fixed_leg2:
            die('--leg2 格式应为 品种=合约，每个品种只能指定一个固定腿2。')
        fixed_leg2[fields[0].strip().lower()] = fields[1].strip()
    result = analyze(args.file, args.encoding,
                     parse_multipliers(args.multiplier), args.split_seconds, args.allow_cross_product, fixed_leg2, args.skip_yesterday)
    if args.output:
        target = Path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=1, allow_nan=False), encoding='utf-8')
    if args.report:
        target = Path(args.report)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render_markdown(result, args.include_yesterday), encoding='utf-8')
    if targets:
        _emit({'数据概况': result['数据概况'], '盈亏来源': result['盈亏来源'],
               '交易明细条数': len(result['交易明细']),
               '未平仓组合条数': len(result['未平仓组合']), '异常条数': len(result['异常']),
               '期初仓位平仓条数': len(result['期初仓位平仓']),
               '跳过平昨行数': result['跳过平昨']['行数'], '提示': result['提示'],
               'JSON文件': str(Path(args.output).resolve()) if args.output else None,
               '表格文件': str(Path(args.report).resolve()) if args.report else None,
               '执行耗时秒': round(time.perf_counter() - started, 4)})
    else:
        _emit(result)


if __name__ == '__main__':
    main()
