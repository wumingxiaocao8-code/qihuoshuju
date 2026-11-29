"""架构规范防回归单测（纯标准库，不连行情、不写正式目录）。

验证本轮结构整理确立的全部机器可检规则：
1. 入口脚本之间禁止互相 import，任何支持模块也禁止反向 import 入口脚本（含函数内懒 import）；
2. 核心业务规则常量与关键算法函数只能在唯一权威模块中定义（原入口仅保留重导出兼容历史脚本）；
3. 纯计算模块不引入 tqsdk/ctypes/PIL，浮层链路不引入 pandas/scipy/tqsdk（保护 59 分浮层秒开）；
4. 单文件工具（套利盘口查询、关浮层、自检）零项目内部耦合；同事版模块满足本地依赖闭包；
5. 开盘tick.py 故障隔离：外盘涨跌.py 或 开盘复盘.py 损坏时不得连累 开盘tick.py 顶层加载；
6. 私密配置与实盘数据路径必须在 .gitignore 保护范围内。
"""
import ast
import shutil
import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
TICK_DIR = ROOT / "开盘tick"
sys.path.insert(0, str(TICK_DIR))
sys.dont_write_bytecode = True

import 自检 as check  # noqa: E402


class ArchitectureInvariantTests(unittest.TestCase):
    def test_author_and_colleague_architecture_clean(self):
        """当前代码库在作者版与同事版口径下均零架构违规。"""
        self.assertEqual(check.check_architecture(TICK_DIR, "作者"), [])
        self.assertEqual(check.check_architecture(TICK_DIR, "同事"), [])

    def _copy_minimal_tree(self, tmp: Path) -> Path:
        root = tmp / "repo"
        tick = root / "开盘tick"
        tick.mkdir(parents=True)
        for src in list(TICK_DIR.glob("*.py")) + list(TICK_DIR.glob("*.pyw")):
            shutil.copy2(src, tick / src.name)
        for name in check.UP_MODULES:
            s = ROOT / f"{name}.py"
            if s.is_file():
                shutil.copy2(s, root / s.name)
        return tick

    def test_detects_entry_to_entry_and_lazy_entry_imports(self):
        """不论顶层还是函数内懒 import 入口脚本，自检都必须拦截。"""
        with tempfile.TemporaryDirectory() as td:
            tick = self._copy_minimal_tree(Path(td))
            target = tick / "开盘复盘.py"
            orig = target.read_text(encoding="utf-8")
            target.write_text(orig + "\ndef _bad():\n    import 竞价判断\n", encoding="utf-8")
            errs = check.check_architecture(tick, "作者")
            self.assertTrue(any("开盘复盘.py 违规 import 入口脚本 竞价判断" in e for e in errs), errs)

            # 模块反向 import 入口脚本同样拦截
            target.write_text(orig, encoding="utf-8")
            mod = tick / "竞价规则.py"
            mod.write_text(mod.read_text(encoding="utf-8") + "\nfrom 开盘预估 import forecast\n", encoding="utf-8")
            errs2 = check.check_architecture(tick, "作者")
            self.assertTrue(any("竞价规则.py 违规 import 入口脚本 开盘预估" in e for e in errs2), errs2)

    def test_detects_duplicate_ssot_constants_and_defs(self):
        """在非权威模块重复定义门槛、手数、挂价比例或核心函数时必须拦截；别名重导出放行。"""
        with tempfile.TemporaryDirectory() as td:
            tick = self._copy_minimal_tree(Path(td))
            jd = tick / "竞价判断.py"
            orig = jd.read_text(encoding="utf-8")

            # 别名重导出允许
            jd.write_text(orig + "\nNEEDLE_GATE = rv.NEEDLE_GATE\n", encoding="utf-8")
            self.assertEqual(check.check_architecture(tick, "作者"), [])

            # 字面量重复定义拦截
            jd.write_text(orig + "\nNEEDLE_GATE = {'sc': 15}\nLOTS = {'sc': (4, 6, 10)}\n", encoding="utf-8")
            errs = check.check_architecture(tick, "作者")
            self.assertTrue(any("重复定义了规则常量 NEEDLE_GATE" in e for e in errs), errs)
            self.assertTrue(any("重复定义了规则常量 LOTS" in e for e in errs), errs)

            # 关键函数重复定义拦截
            jd.write_text(orig + "\ndef close_avg(*a):\n    return None\n", encoding="utf-8")
            errs2 = check.check_architecture(tick, "作者")
            self.assertTrue(any("重复定义了 close_avg" in e for e in errs2), errs2)

    def test_detects_heavy_imports_in_overlay_and_pure_modules(self):
        """浮层链路引入 pandas/tqsdk 或纯模块引入 ctypes/PIL/tqsdk 必须拦截。"""
        with tempfile.TemporaryDirectory() as td:
            tick = self._copy_minimal_tree(Path(td))
            board = tick / "看板配置.py"
            orig_b = board.read_text(encoding="utf-8")
            board.write_text("import pandas\n" + orig_b, encoding="utf-8")
            errs = check.check_architecture(tick, "作者")
            self.assertTrue(any("看板配置.py 违规引入重依赖 pandas" in e for e in errs), errs)
            board.write_text(orig_b, encoding="utf-8")

            pure = tick / "色块规则.py"
            pure.write_text("import ctypes\n" + pure.read_text(encoding="utf-8"), encoding="utf-8")
            errs2 = check.check_architecture(tick, "作者")
            self.assertTrue(any("纯模块 色块规则.py 违规引入外部行情/界面库：ctypes" in e for e in errs2), errs2)

    def test_detects_standalone_and_colleague_closure_violations(self):
        """套利盘口查询保持单文件零内部耦合；同事版模块不得依赖作者私有模块。"""
        with tempfile.TemporaryDirectory() as td:
            tick = self._copy_minimal_tree(Path(td))
            q = tick / "套利盘口查询.py"
            orig_q = q.read_text(encoding="utf-8")
            q.write_text("import 开盘基础\n" + orig_q, encoding="utf-8")
            errs = check.check_architecture(tick, "作者")
            self.assertTrue(any("套利盘口查询.py 必须保持零项目内部模块依赖" in e for e in errs), errs)
            q.write_text(orig_q, encoding="utf-8")

            jd = tick / "竞价判断.py"
            jd.write_text(jd.read_text(encoding="utf-8") + "\nimport 成交账本\n", encoding="utf-8")
            errs2 = check.check_architecture(tick, "作者")
            self.assertTrue(any("同事版模块 竞价判断.py 依赖了未纳入同事版的模块 成交账本" in e for e in errs2), errs2)

    def test_opening_tick_fault_isolation_at_ast_level(self):
        """11-10 铁律：开盘tick.py 顶层决不能 import 开盘复盘 或 外盘涨跌，坏了也不能连累存 tick。"""
        tree = ast.parse((TICK_DIR / "开盘tick.py").read_text(encoding="utf-8"))
        top_imports = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                top_imports.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                top_imports.add(node.module.split(".")[0])
        self.assertNotIn("开盘复盘", top_imports)
        self.assertNotIn("外盘涨跌", top_imports)

    def test_gitignore_protects_private_data(self):
        """核对 .gitignore 覆盖私密文件与本机数据目录。"""
        gi = (ROOT / ".gitignore").read_text(encoding="utf-8")
        for must in ("开盘tick/合约.txt", "开盘tick/看板.txt", "开盘tick/数据/", "成交/", "AI笔记/", "测试/"):
            self.assertIn(must, gi, f".gitignore 缺少保护项：{must}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
