#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""配置注册表漂移检测（P1-5 可观测化切口）。

背景
────
环境变量的「声明」分散在多处：``src.core.config_registry_data._FIELD_DEFINITIONS``
是配置 UI / 校验 / 文档的单一真源；而代码里通过 ``os.getenv`` / ``os.environ``
直接读取的名字有数百个。两者靠人肉对齐，必然漂移（评估报告实测 618 读取名 vs
243 注册字段）。本脚本把这份漂移变成**可执行、可追踪、可棘轮**的指标：

- AST 扫描源码里所有字符串字面量的 ``os.getenv(...)`` / ``os.environ.get(...)`` /
  ``os.environ[...]`` 读取（动态拼接名无法静态确定，忽略）；
- 与注册表字段集合对比，给出覆盖率、未注册清单（按读取频次排序）、
  注册但未见静态读取的字段（潜在僵尸配置，仅提示）；
- ``--baseline`` 启用棘轮：允许存量未注册字段，但**禁止新增**，防止继续恶化；
- 默认只打印报告（退出码 0），``--strict`` / 覆盖率低于 ``--min-coverage`` /
  超出基线时才返回非 0，便于接入 CI 非阻断观测或逐步收紧为门禁。

用法::

    python scripts/check_config_drift.py
    python scripts/check_config_drift.py --json
    python scripts/check_config_drift.py --baseline docs/architecture/config-drift-baseline.json
    python scripts/check_config_drift.py --write-baseline docs/architecture/config-drift-baseline.json
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SCAN_DIRS = ("src", "api", "data_provider", "bot", "scripts")
SCAN_FILES = ("main.py", "server.py")
SKIP_DIRS = {"__pycache__", ".venv", "venv", "node_modules", ".git", "archive"}


def _iter_py_files() -> Iterable[Path]:
    seen: Set[Path] = set()
    for rel in SCAN_DIRS:
        base = ROOT / rel
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            seen.add(path)
    for rel in SCAN_FILES:
        path = ROOT / rel
        if path.is_file():
            seen.add(path)
    return sorted(seen)


def _literal_env_names(tree: ast.AST) -> List[str]:
    """提取字符串字面量的 env 读取名；动态名跳过。"""
    names: List[str] = []

    def _const(node: ast.AST) -> Optional[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        return None

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        # os.getenv("NAME", default) / os.environ.get("NAME", default)
        if isinstance(func, ast.Attribute) and func.attr == "getenv":
            if node.args:
                name = _const(node.args[0])
                if name:
                    names.append(name)
        elif isinstance(func, ast.Attribute) and func.attr == "get":
            if isinstance(func.value, ast.Attribute) and func.value.attr == "environ":
                if node.args:
                    name = _const(node.args[0])
                    if name:
                        names.append(name)
        # os.environ["NAME"]
        elif isinstance(func, ast.Subscript):
            if isinstance(func.value, ast.Attribute) and func.value.attr == "environ":
                name = _const(func.slice)
                if name:
                    names.append(name)
    return names


def scan_env_reads() -> Tuple[Counter, Dict[str, List[str]]]:
    counts: Counter = Counter()
    locations: Dict[str, List[str]] = {}
    for path in _iter_py_files():
        try:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        rel = path.relative_to(ROOT).as_posix()
        for name in _literal_env_names(tree):
            counts[name] += 1
            locs = locations.setdefault(name, [])
            if rel not in locs:
                locs.append(rel)
    return counts, locations


def registered_keys() -> Set[str]:
    from src.core.config_registry import get_registered_field_keys

    return set(get_registered_field_keys())


def build_report() -> Dict[str, object]:
    counts, locations = scan_env_reads()
    registered = registered_keys()
    read_names = set(counts)
    unregistered = sorted(read_names - registered, key=lambda k: (-counts[k], k))
    registered_unread = sorted(registered - read_names)
    covered = read_names & registered
    coverage = round(len(covered) / len(read_names) * 100.0, 2) if read_names else 100.0
    return {
        "registered_count": len(registered),
        "read_count": len(read_names),
        "covered_count": len(covered),
        "coverage_pct": coverage,
        "unregistered_count": len(unregistered),
        "unregistered": [
            {"name": name, "reads": counts[name], "files": locations[name][:5]}
            for name in unregistered
        ],
        "registered_unread_count": len(registered_unread),
        "registered_unread": registered_unread,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="配置注册表漂移检测")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--baseline", help="基线 JSON 路径，启用棘轮（禁止新增未注册 env）")
    parser.add_argument("--write-baseline", help="把当前未注册清单写为基线 JSON")
    parser.add_argument("--min-coverage", type=float, default=0.0, help="最低覆盖率百分比")
    parser.add_argument("--strict", action="store_true", help="存在未注册字段即返回非 0")
    args = parser.parse_args(argv)

    report = build_report()

    if args.write_baseline:
        out = Path(args.write_baseline)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {"unregistered": sorted(item["name"] for item in report["unregistered"])},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        if not args.json:
            print(f"已写入基线: {out}")

    new_unregistered: List[str] = []
    if args.baseline:
        base_path = Path(args.baseline)
        if not base_path.is_absolute():
            base_path = ROOT / base_path
        if base_path.exists():
            baseline = set(json.loads(base_path.read_text(encoding="utf-8")).get("unregistered", []))
            new_unregistered = sorted(
                item["name"]
                for item in report["unregistered"]
                if item["name"] not in baseline
            )
        report["new_unregistered"] = new_unregistered

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"配置漂移：注册表 {report['registered_count']} 字段 / "
            f"代码读取 {report['read_count']} 个 / "
            f"覆盖率 {report['coverage_pct']}% / "
            f"未注册 {report['unregistered_count']} 个 / "
            f"注册但未见静态读取 {report['registered_unread_count']} 个"
        )
        for item in report["unregistered"][:20]:
            print(f"  - {item['name']} ({item['reads']} 处, {item['files'][0]})")
        if report["unregistered_count"] > 20:
            print(f"  ... 另有 {report['unregistered_count'] - 20} 个（--json 查看全部）")
        if args.baseline:
            print(f"相对基线新增未注册 env：{len(new_unregistered)} 个")
            for name in new_unregistered[:20]:
                print(f"  + {name}")

    failed = bool(
        args.strict
        or (args.min_coverage and report["coverage_pct"] < args.min_coverage)
        or new_unregistered
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
