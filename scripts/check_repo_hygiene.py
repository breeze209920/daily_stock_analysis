#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""仓库卫生门禁（棘轮式，只允许收敛不允许新增违规）。

检查两项 + 一项只读可观测：
  1. 根目录临时 md 棘轮：AGENTS.md 规定临时报告/方案/核查报告不得新增到仓库根目录，
     应归入 docs/ 或 docs/archive/。以 `docs/architecture/root-md-baseline.json`
     为基线，禁止新增基线之外的根目录 .md 文件；存量允许逐步归档（减少不违规）。
  2. 依赖锁文件一致性：P2-1 可复现构建要求 `requirements.txt` 的顶层依赖都能在
     `requirements.lock` 中找到精确版本（== 或 @），且 VCS 依赖固定到 40 位 commit hash。
  3. `.git` 垃圾包只读可观测（非阻断）：检测 `.git/objects/pack/tmp_pack_*` 残留；
     有并发 git 进程时不能自动 `git gc`，仅提示运维择机清理。

用法：
  python3 scripts/check_repo_hygiene.py
  python3 scripts/check_repo_hygiene.py --json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = ROOT / "docs" / "architecture" / "root-md-baseline.json"
REQUIREMENTS = ROOT / "requirements.txt"
LOCK = ROOT / "requirements.lock"


def check_root_md_baseline() -> List[str]:
    """返回相对基线新增的根目录 md 文件名（违规项）。"""
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    allowed = set(baseline.get("root_md_files", []))
    current = {p.name for p in ROOT.glob("*.md") if p.is_file()}
    return sorted(current - allowed)


def _top_level_requirements(text: str) -> List[str]:
    return [line.strip() for line in text.splitlines() if re.match(r"^[A-Za-z0-9]", line)]


def _pkg_key(spec: str) -> str:
    return re.split(r"[>=<!,\[ ;@]", spec)[0].strip().lower().replace("_", "-")


def check_lock_consistency() -> List[str]:
    """返回锁文件一致性问题列表。"""
    problems: List[str] = []
    if not REQUIREMENTS.exists():
        return ["缺少 requirements.txt"]
    if not LOCK.exists():
        return ["缺少 requirements.lock（需 uv pip compile 生成以锁定依赖）"]

    req_text = REQUIREMENTS.read_text(encoding="utf-8")
    lock_text = LOCK.read_text(encoding="utf-8")
    lock_lines = lock_text.splitlines()

    for spec in _top_level_requirements(req_text):
        # VCS 依赖：要求在 lock 中以 `name @ git+...@<40hex>` 形式固定 commit
        if spec.startswith("git+"):
            m = re.search(r"@([0-9a-f]{40})", spec)
            name = "alphasift"  # 当前唯一 VCS 依赖；按 egg= 兜底提取
            egg = re.search(r"#egg=([A-Za-z0-9_.-]+)", spec)
            if egg:
                name = egg.group(1)
            pinned = re.search(
                r"(?m)^" + re.escape(name) + r" @ git\+[^\s]*@([0-9a-f]{40})",
                lock_text,
                re.IGNORECASE,
            )
            if not m or not pinned or pinned.group(1) != m.group(1):
                problems.append(f"VCS 依赖 {name} 未在 requirements.lock 固定到同一 commit hash")
            continue

        key = _pkg_key(spec)
        # 顶层依赖须在 lock 中以精确版本行出现（name==ver 或 name[extra]==ver）
        pattern = re.compile(
            r"(?mi)^" + re.escape(key) + r"(?:\[[^\]]+\])?==",
        )
        if not any(pattern.match(line) for line in lock_lines):
            problems.append(f"顶层依赖 {spec} 在 requirements.lock 中缺少精确版本锁定")

    return problems


def check_git_garbage() -> Dict[str, object]:
    """只读检测 .git 残留垃圾包（非阻断，P2-3 可观测化）。

    不执行 git gc：并发会话运行 git 时重写 pack 有风险。仅报告残留文件，
    由运维在确认无并发 git 进程后择机执行 `git gc --prune=now`。
    """
    pack_dir = ROOT / ".git" / "objects" / "pack"
    try:
        tmp_packs = sorted(
            {"name": p.name, "size_bytes": p.stat().st_size}
            for p in pack_dir.glob("tmp_pack_*")
            if p.is_file()
        )
    except OSError:
        tmp_packs = []
    return {"tmp_pack_count": len(tmp_packs), "tmp_packs": tmp_packs}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = parser.parse_args()

    new_root_md = check_root_md_baseline()
    lock_problems = check_lock_consistency()
    git_garbage = check_git_garbage()
    violations = [f"根目录新增临时 md: {n}" for n in new_root_md] + lock_problems

    if args.json:
        print(json.dumps(
            {"new_root_md": new_root_md, "lock_problems": lock_problems, "git_garbage": git_garbage},
            ensure_ascii=False, indent=2,
        ))
    else:
        for v in violations:
            print(f"[repo-hygiene] {v}", file=sys.stderr)
        if git_garbage["tmp_pack_count"]:
            print(
                f"[repo-hygiene] 提示：.git/objects/pack 有 {git_garbage['tmp_pack_count']} 个 "
                "tmp_pack 残留（非阻断），确认无并发 git 后可 git gc --prune=now",
                file=sys.stderr,
            )
        if not violations:
            print("[repo-hygiene] OK: root md ratchet & lock consistency passed")

    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
