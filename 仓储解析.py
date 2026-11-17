"""仓储 HTML 解析与明细核对：纯标准库，无网络与文件副作用。"""
from __future__ import annotations
import re
from html.parser import HTMLParser

INE_PRODUCTS = ("中质含硫原油", "低硫燃料油", "20号胶", "铜(BC)")

ID_COLUMNS = ("地区", "仓库", "品级", "油种")

PRODUCT_CODES = {
    "铜": "cu", "铜(BC)": "bc", "铝": "al", "锌": "zn", "铅": "pb", "镍": "ni", "锡": "sn",
    "氧化铝": "ao", "铸造铝合金": "ad", "黄金": "au", "白银": "ag",
    "螺纹钢": "rb", "线材": "wr", "热轧卷板": "hc", "不锈钢": "ss",
    "中质含硫原油": "sc", "低硫燃料油": "lu", "燃料油": "fu", "石油沥青": "bu",
    "丁二烯橡胶": "br", "天然橡胶": "ru", "20号胶": "nr", "纸浆": "sp", "胶版印刷纸": "op",
}

def to_number(s: str) -> float | None:
    s = s.replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None

def fmt_number(v: float) -> str:
    return str(int(v)) if v == int(v) else f"{v:g}"

class _TableParser(HTMLParser):
    """把页面里每个 <table> 拆成行和单元格，保留 rowspan / colspan。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[dict] = []
        self._table: dict | None = None
        self._row: dict | None = None
        self._cell: dict | None = None
        self._in_thead = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self._table = {"head": [], "body": []}
            self.tables.append(self._table)
        elif tag == "thead":
            self._in_thead = True
        elif tag == "tr" and self._table is not None:
            self._row = {"cls": a.get("class") or "", "cells": [], "head": self._in_thead}
        elif tag in ("td", "th") and self._row is not None:
            self._cell = {
                "text": "",
                "rowspan": int(a.get("rowspan") or 1),
                "colspan": int(a.get("colspan") or 1),
            }
        elif tag == "br" and self._cell is not None:
            self._cell["text"] += " "

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._cell["text"] = re.sub(r"\s+", " ", self._cell["text"]).strip()
            self._row["cells"].append(self._cell)
            self._cell = None
        elif tag == "tr" and self._row is not None and self._table is not None:
            self._table["head" if self._row["head"] else "body"].append(self._row)
            self._row = None
        elif tag == "thead":
            self._in_thead = False
        elif tag == "table":
            self._table = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell["text"] += data

def _expand(rows: list[dict]) -> list[list[str]]:
    """按 rowspan / colspan 把行展开成规整的二维表。"""
    grid: list[list[str]] = []
    carry: dict[int, tuple[str, int]] = {}  # 列号 -> (文字, 还要往下占几行)
    for row in rows:
        out: list[str] = []
        col = 0
        cells = list(row["cells"])
        while cells or any(c >= col for c in carry):
            if col in carry:
                text, left = carry[col]
                out.append(text)
                if left > 1:
                    carry[col] = (text, left - 1)
                else:
                    del carry[col]
                col += 1
                continue
            if not cells:
                break
            cell = cells.pop(0)
            for _ in range(cell["colspan"]):
                out.append(cell["text"])
                if cell["rowspan"] > 1:
                    carry[col] = (cell["text"], cell["rowspan"] - 1)
                col += 1
        grid.append(out)
    return grid

SEP = "·"  # 两层表头拼成一个列名时用的分隔符，如「本周库存·小计」（不是减号）

def _header_names(head_rows: list[dict]) -> list[str]:
    grid = _expand(head_rows)
    if not grid:
        return []
    width = max(len(r) for r in grid)
    names = []
    for c in range(width):
        parts: list[str] = []
        for r in grid:
            if c < len(r) and r[c] and (not parts or parts[-1] != r[c]):
                parts.append(r[c])
        names.append(SEP.join(parts))
    return names

def parse_stock_html(text: str) -> dict:
    """返回 {"title": 期号说明, "tables": [{product, unit, exchange, columns, rows}]}。"""
    p = _TableParser()
    p.feed(text)
    title = ""
    tables = []
    for t in p.tables:
        if not t["head"]:
            # 页首的说明表：第一行是日期和期号
            if not title and t["body"] and t["body"][0]["cells"]:
                title = t["body"][0]["cells"][0]["text"]
            continue
        columns = _header_names(t["head"])  # 如 地区, 仓库, 期货, 增减
        product, unit = "", ""
        body_rows = []
        for row in t["body"]:
            if "special_row_type" in row["cls"]:
                texts = [c["text"] for c in row["cells"]]
                product = texts[0] if texts else ""
                unit = texts[1].replace("单位：", "").replace("单位:", "") if len(texts) > 1 else ""
            else:
                body_rows.append(row)
        # 厂库 / 交割仓库 统一叫「仓库」，方便在 CSV 里筛选
        columns = ["仓库" if c in ("厂库", "交割仓库") else c for c in columns]
        grid = _expand(body_rows)
        id_cols = [c for c in columns if c in ID_COLUMNS]
        rows = []
        for raw, cells in zip(body_rows, grid):
            if not any(cells):
                continue
            rec = dict(zip(columns, cells))
            if "isTotal" in raw["cls"]:
                # 汇总行：「合计 / 总计 / 保税商品总计」可能落在任意一个文字列里，
                # 它前面跨行延续下来的文字（地区或厂库名）就是它所汇总的那一组
                ids = [rec.get(c, "") for c in id_cols]
                label = next((v for v in ids if "计" in v), "合计")
                group = next((v for v in ids if v and v != label), "")
                rec["行类型"] = label
                rec["分组"] = "" if "总计" in label else group
                for c in id_cols:
                    rec[c] = ""
            else:
                rec["行类型"] = "明细"
                rec["分组"] = ""
            rows.append(rec)
        base = re.sub(r"\((仓库|厂库)\)$", "", product)
        tables.append({
            "product": product,
            "base": base,
            "code": PRODUCT_CODES.get(base, ""),
            "unit": unit,
            "exchange": "上期能源" if base in INE_PRODUCTS else "上期所",
            "columns": columns,
            "id_columns": id_cols,
            "rows": rows,
        })
    return {"title": title, "tables": tables}

def row_label(table: dict, r: dict) -> str:
    if r["行类型"] == "明细":
        return " ".join(dict.fromkeys(v for v in (r.get(c, "") for c in table["id_columns"]) if v)) or "全部"
    return f"{r['分组']} {r['行类型']}".strip()

def summary_rows(table: dict) -> list[dict]:
    """每个品种挑出最能代表全貌的行：有「总计」用总计，否则用各「合计」，都没有就列出明细。"""
    rows = table["rows"]
    total = [r for r in rows if r["行类型"] == "总计"]
    if total:
        return total
    subtotal = [r for r in rows if r["行类型"] != "明细"]
    return subtotal or rows

def check_totals(table: dict) -> list[str]:
    """自检：明细行逐列相加应等于交易所给的「总计」，对不上说明表格格式可能变了。"""
    total = [r for r in table["rows"] if r["行类型"] == "总计"]
    if not total:
        return []
    detail = [r for r in table["rows"]
              if r["行类型"] == "明细" and not any(r.get(c) == "小计" for c in table["id_columns"])]
    problems = []
    for c in table["columns"]:
        if c in table["id_columns"]:
            continue
        want = to_number(total[0].get(c, ""))
        vals = [to_number(r.get(c, "")) for r in detail]
        if want is None or any(v is None for v in vals) or not vals:
            continue
        got = sum(vals)
        if abs(got - want) > 1e-6:
            problems.append(f"{table['product']}「{c}」：明细相加 {fmt_number(got)} ≠ 总计 {fmt_number(want)}")
    return problems
