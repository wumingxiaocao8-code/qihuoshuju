"""11-29 结构整理兼容层：旧研究脚本「从外面改入口模块常量」要照旧改到权威纯模块。
根目录运行 `python -B 测试/回归/test_兼容层.py`。不连行情、不写文件。"""
import sys
import unittest
from pathlib import Path

TICK = Path(__file__).resolve().parents[2] / "开盘tick"
sys.path.insert(0, str(TICK))

import 竞价判断 as jd  # noqa: E402
import 竞价规则 as gz  # noqa: E402
import 成交复盘 as cf  # noqa: E402
import 成交账本 as zb  # noqa: E402
import 开盘tick as kt  # noqa: E402
import 天勤行情 as tq  # noqa: E402
import 外盘涨跌 as wz  # noqa: E402
import 外盘数据 as wd  # noqa: E402
import 开盘复盘 as rv  # noqa: E402
import 预估模型 as ym  # noqa: E402

CASES = [(jd, gz, "SEED"), (jd, gz, "FIT_Q"), (jd, gz, "DELIVERY_SKIP"), (jd, gz, "FIT"),
         (cf, zb, "PAIRS"), (cf, zb, "TRADES"), (cf, zb, "assign_legs"), (cf, zb, "account_day"),
         (kt, tq, "connect"), (kt, tq, "minute_klines"), (wz, wd, "fetch"), (rv, ym, "PAGE_DIR")]


class 兼容层(unittest.TestCase):
    def test_改入口别名会改到权威模块(self):
        for entry, src, name in CASES:
            with self.subTest(f"{entry.__name__}.{name}"):
                old, mark = getattr(src, name), object()
                try:
                    setattr(entry, name, mark)
                    self.assertIs(getattr(src, name), mark)
                finally:
                    setattr(entry, name, old)
                self.assertIs(getattr(src, name), old)

    def test_FITS_还是同一个缓存(self):
        self.assertIs(jd._FITS, gz._FITS)

    def test_本模块自己的名字不转发(self):
        old = jd.PAGE_DIR
        try:
            jd.PAGE_DIR = "测试"
            self.assertNotEqual(getattr(gz, "PAGE_DIR", None), "测试")
        finally:
            jd.PAGE_DIR = old


if __name__ == "__main__":
    unittest.main()
