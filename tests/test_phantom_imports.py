# -*- coding: utf-8 -*-
"""静态守卫：禁止「幻影导入」（``from X import Y`` 而 Y 并不存在于模块 X）。

为什么需要单独的守卫：ruff 的 ``F821`` 只判「名字未定义」，抓不到这种形态——``Y``
有明确的来源模块 ``X``，只是 ``X`` 里根本没有 ``Y``，因此 ``F821`` 与 ``F401`` 都不报。
这类缺陷要等到执行到那一行才炸，或被外层 ``except Exception`` 吞掉而静默失效。
本仓已实打实踩过两批：

* **产品代码 6 处**（``FundamentalAdapter`` / ``get_fundamental_data``、
  ``send_routed_notification``、``DataProviderManager``、
  ``get_engine_signal_service``、``StockMetadata``、``DEFAULT_AGENT_SKILLS``）——
  其中分红服务那处在生产日志里每只股票报一条，另两处让盘中盯盘与麻雀战法整条链路不可用；
* **测试代码里的陈旧导入**，例如 ``from src.storage import StrategyParamsRepo``
  （该类定义在 ``src/repositories/strategy_params_repo.py``，``src/storage.py`` 里只有
  同名的 ``StrategyParams`` 模型）——长期以「模块级 ImportError」的形态让整个测试文件
  无法运行，29 条用例从没真正执行过，还被多轮误判为「测试侧陈旧断言」。

检测思路（纯 AST 解析，不执行被检代码）：

1. 遍历仓库内 ``TOP_PACKAGES`` 下的所有 ``.py``，取每条
   ``from <仓内包>.<模块> import a, b as c``；
2. 把 ``<仓内包>.<模块>`` 解析到文件（``<模块>.py`` 或包的 ``__init__.py``），收集该
   文件的顶层定义名；
3. 导入名既不在顶层定义里、也不是该包的子模块时，判为幻影导入。

顶层定义名含 ``def`` / ``class`` / 赋值 / 顶层 ``import`` 进来的名字 / ``__all__`` 一类
的字符串项。若目标模块定义了顶层 ``__getattr__``（PEP 562 惰性导出），则把该模块内所有
字符串常量都视为可接受——宁可漏报，也不误报（``factor_selection`` 包就是这种写法）。

两个「不许静默」的设计（都是踩过才知道的）：

* **读源码用 ``tokenize.open``**：它按 PEP 263 处理编码声明并剥掉 UTF-8 BOM。若改用
  ``Path.read_text(encoding="utf-8")``，带 BOM 的文件（Windows 编辑器常见）会因首字符
  U+FEFF 直接 ``SyntaxError``，进而被下面的异常分支**静默跳过**——守卫就此失效；
* **解析不了的文件要显式报出**：不做「跳过就算过」，否则一个语法错误的文件就等于给守卫
  开了一个合法的后门。

已知边界：本守卫只判「符号是否存在」，不判「模块是否存在」（``import a.b`` 指向不存在的
模块属另一类问题，且会在导入期直接报错，不会静默）。
"""

from __future__ import annotations

import ast
import tokenize
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

TOP_PACKAGES = ("src", "api", "data_provider", "bot", "scripts", "tests")

SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".ruff_cache",
    ".pytest_cache",
    "data",
    "logs",
    "reports",
    "static",
    "apps",
    "dist",
    "build",
    "site-packages",
    ".electron-builder-cache",
}


def _iter_py_files(root: Path):
    for path in root.rglob("*.py"):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts[:-1]):
            continue
        yield path


def _module_candidates(root: Path, dotted: str) -> list[Path]:
    """把 ``a.b.c`` 映射到可能的文件/包路径。"""
    base = root.joinpath(*dotted.split("."))
    return [base.with_suffix(".py"), base / "__init__.py"]


def _parse(path: Path):
    """返回 ``(tree, error)``：能解析时 ``error`` 为 ``None``，否则 ``tree`` 为 ``None``。"""
    try:
        with tokenize.open(path) as fh:  # PEP 263 编码声明 + BOM 剥离
            source = fh.read()
    except (OSError, SyntaxError, UnicodeDecodeError) as exc:
        return None, f"读取失败 {type(exc).__name__}: {exc}"
    try:
        return ast.parse(source), None
    except SyntaxError as exc:
        return None, f"语法错误 {exc}"


def _top_level_names(module_file: Path) -> set[str] | None:
    """收集模块的顶层定义名；解析失败返回 ``None``（该文件自身会被报为解析失败）。"""
    tree, _err = _parse(module_file)
    if tree is None:
        return None

    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.If, ast.Try)):
            # 顶层条件/异常分支里的定义，以及 __all__ = ["a", "b"] 之类的字符串项
            for sub in ast.walk(node):
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(sub.name)
                elif isinstance(sub, ast.Assign):
                    for target in sub.targets:
                        if isinstance(target, ast.Name):
                            names.add(target.id)
                elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
                    names.add(sub.target.id)
                elif isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    names.add(sub.value)

    # PEP 562 惰性导出：名字由 _LAZY_EXPORTS 一类的字符串映射提供，静态拿不到准确的
    # 键集合，这里把模块内所有字符串常量都视为可接受。
    if any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "__getattr__"
        for node in tree.body
    ):
        for sub in ast.walk(tree):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                names.add(sub.value)

    return names


def scan_phantom_imports(root: Path) -> list[str]:
    """扫描 ``root``，返回问题列表（幻影导入 + 无法解析的文件）。"""
    problems: list[str] = []
    cache: dict[Path, set[str] | None] = {}

    for path in _iter_py_files(root):
        rel = path.relative_to(root)
        tree, err = _parse(path)
        if tree is None:
            problems.append(f"{rel}: {err}（本守卫无法检查该文件）")
            continue

        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or node.level or not node.module:
                continue
            if node.module.split(".")[0] not in TOP_PACKAGES:
                continue

            targets = [p for p in _module_candidates(root, node.module) if p.is_file()]
            if not targets:
                continue  # 模块本身不存在，属另一类问题（见模块 docstring 的边界说明）
            module_file = targets[0]
            if module_file not in cache:
                cache[module_file] = _top_level_names(module_file)
            defined = cache[module_file]
            if defined is None:
                continue

            for alias in node.names:
                if alias.name == "*" or alias.name in defined:
                    continue
                # from pkg import submodule 形式
                if any(p.is_file() for p in _module_candidates(root, f"{node.module}.{alias.name}")):
                    continue
                problems.append(
                    f"{rel}:{node.lineno}: from {node.module} import {alias.name}"
                )

    return problems


def test_no_phantom_imports():
    """全仓不得存在幻影导入，且所有待检文件都必须能被解析（不许静默跳过）。"""
    problems = scan_phantom_imports(REPO_ROOT)
    assert problems == [], (
        "静态导入守卫失败：\n  "
        + "\n  ".join(problems)
        + "\n`from X import Y` 形式的报错请改为导入真实存在的符号（或删除该导入）；"
        "解析失败的文件请修掉编码/语法问题。"
    )


def test_detector_reports_phantom_and_accepts_valid_imports(tmp_path):
    """守卫自身的自检：必须能报出幻影导入，且不误报正常导入与惰性导出。

    没有这条用例，上面的全仓断言可能因为检测器退化成「永远返回空」而空转。
    """
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "__init__.py").write_text(
        # PEP 562 惰性导出：名字只以字符串形式出现在映射里
        "def __getattr__(name):\n"
        "    raise AttributeError(name)\n\n"
        '_LAZY = {"LazyThing": "src.mod"}\n',
        encoding="utf-8",
    )
    (tmp_path / "src" / "mod.py").write_text(
        "def real_thing():\n    return 1\n",
        encoding="utf-8",
    )
    (tmp_path / "app.py").write_text(
        "from src.mod import real_thing\n"
        "from src.mod import missing_thing\n"
        "from src import LazyThing\n",
        encoding="utf-8",
    )
    # 带 UTF-8 BOM 的文件必须照样被检查（曾因 read_text 遇 BOM 抛 SyntaxError 而被静默跳过）
    (tmp_path / "bom.py").write_text(
        "from src.mod import bom_missing_thing\n",
        encoding="utf-8-sig",
    )

    problems = scan_phantom_imports(tmp_path)

    reported = "\n".join(problems)
    assert len(problems) == 2, problems
    assert "app.py:2: from src.mod import missing_thing" in reported
    assert "bom.py:1: from src.mod import bom_missing_thing" in reported
    assert "real_thing" not in reported
    assert "LazyThing" not in reported
    assert "（本守卫无法检查该文件）" not in reported
