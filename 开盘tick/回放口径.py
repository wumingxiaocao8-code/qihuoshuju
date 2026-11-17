"""历史程序回放的样本选择和费用参考；不是实盘费用表。"""
import 开盘基础  # 使用项目运行环境；不读取行情
import numpy as np
import pandas as pd

BOARD = {"ao": ("前月", "后月"), "br": ("后月",), "ss": ("后月",), "sp": ("前2月", "后2月"), "rb": ("下个主力",),
         "hc": ("下个主力", "后2月"), "ru": ("下个主力",)}

FEES = {"ao": 20.6, "br": 6.5, "sp": 1.9, "rb": 12.2, "hc": 12.9, "ru": 6.1, "ss": 4.1, "cu": 162, "ag": 25, "al": 13, "zn": 13, "pb": 13,
        "sn": 12, "ni": 12, "fu": 5, "bu": 5, "sc": 80, "nr": 12}

FEE_KIND = {("hc", "后2月"): 7.8}

f = lambda v: float(v) if pd.notna(v) else np.nan

nn = lambda v: None if pd.isna(v) else float(v)

def snap(r, n):
    vol = float(r[f"{n}竞价手数"]) if pd.notna(r[f"{n}竞价手数"]) else 0
    chg = float(r[f"{n}竞价持仓变化"]) if pd.notna(r.get(f"{n}竞价持仓变化")) else 0.0
    return {"竞价价": nn(r.get(f"{n}竞价")) if vol > 0 else None, "竞价手数": vol, "持仓": float(r[f"{n}持仓"]) + chg, "持仓变化": chg,
            "买一": nn(r[f"{n}买1价"]), "卖一": nn(r[f"{n}卖1价"]), "买一量": float(r[f"{n}买1量"]), "卖一量": float(r[f"{n}卖1量"])}
