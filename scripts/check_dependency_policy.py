#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""依赖供应链策略门禁（棘轮式，纯标准库，零网络依赖）。

与 scripts/check_repo_hygiene.py 互补：
  - check_repo_hygiene.py 校验 requirements.lock 一致性与 VCS commit 固定；
  - 本脚本校验版本上界棘轮与凭据安全。

检查三项：
  1. 版本上界棘轮：以 `docs/architecture/dependency-policy-baseline.json` 为基线，
     禁止新增无上界（不含 `<`）的顶层依赖；存量允许逐步补上界（减少不违规）。
  2. VCS 依赖安全：`git+` 依赖必须固定 40 位 commit hash。
  3. 禁止凭据 URL：依赖声明中不得出现 `https://user:pass@host` 形式的明文凭据。

用法：
  python3 scripts/check_dependency_policy.py
  python3 scripts/check_dependency_policy.py --json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "requirements.txt"
BASELINE = ROOT / "docs" / "architecture" / "dependency-policy-baseline.json"
CREDENTIAL_URL_RE = re.compile(r"https?://[^/\s:]+:[^@\s]+@")
VCS_HASH_RE = re.compile(r"@[0-9a-f]{40}\b")


def _top_level(text: str) -> List[str]:
    return [line.strip() for line in text.splitlines() if re.match(r"^[A-Za-z0-9]", line)]


def check_policy(text: str, baseline: dict) -> List[str]:
    """返回违规列表（纯函数，便于单测）。"""
    problems: List[str] = []
    unbounded_allowed = set(baseline.get("unbounded_requirements", []))

    for spec in _top_level(text):
        if CREDENTIAL_URL_RE.search(spec):
            problems.append(f"依赖声明含明文凭据 URL: {spec[:80]}")
        if spec.startswith("git+"):
            if not VCS_HASH_RE.search(spec):
                problems.append(f"VCS 依赖未固定 40 位 commit hash: {spec[:80]}")
        elif "<" not in spec and spec not in unbounded_allowed:
            problems.append(f"新增无上界顶层依赖（易受上游大版本破坏）: {spec}")

    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = parser.parse_args()

    text = REQUIREMENTS.read_text(encoding="utf-8")
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    problems = check_policy(text, baseline)

    if args.json:
        print(json.dumps({"violations": problems}, ensure_ascii=False, indent=2))
    elif problems:
        for p in problems:
            print(f"[dependency-policy] {p}", file=sys.stderr)
    else:
        print("[dependency-policy] OK: version upper-bound ratchet & VCS/credential policy passed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
