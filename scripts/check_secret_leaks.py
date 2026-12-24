#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CI 密钥泄露门禁（防止真实凭据误提交入库）。

设计原则（零误报优先，避免阻断型门禁把正常 PR 打红）：
  - 只扫描 git 跟踪文件（``git ls-files``），不扫未跟踪的本地 `.env` 等；
  - 排除测试文件/测试目录（测试夹具大量使用假密钥，如 ``sk-1234567890...``）；
  - 排除明显的占位符/示例值（your-key / changeme / example / placeholder / 掩码）；
  - 仅命中高置信真实凭据模式：OpenAI/DeepSeek ``sk-`` 长随机串、GitHub token、
    AWS Access Key、Slack token、私钥 PEM 头等。

用法：
  python3 scripts/check_secret_leaks.py            # 扫描 git 跟踪文件，发现泄露退出码 1
  python3 scripts/check_secret_leaks.py --json     # 以 JSON 输出命中列表
  python3 scripts/check_secret_leaks.py --root DIR # 指定仓库根（默认脚本上级目录）
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

# 高置信密钥模式：足以证明是真实凭据而非普通文本
SECRET_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("openai_sk", re.compile(r"\bsk-[A-Za-z0-9]{32,}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b")),
    ("private_key_header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
]

# 测试路径排除：测试夹具中的假密钥不构成泄露
TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|__tests__|test|testing|fixtures?)(/|$)|"
    r"(^|/)[^/]*\.(test|spec)\.[^/]+$|"
    r"(^|/)test_[^/]*\.py$"
)

# 占位符/示例值关键词：命中这些说明是文档示例或模板占位
PLACEHOLDER_RE = re.compile(
    r"(your[-_]?|changeme|change[-_]?me|example|placeholder|dummy|fake|"
    r"sample|xxxxxxxx|123456|repeat\(|REDACTED|MASKED|\*\*\*|test[-_]?key)",
    re.IGNORECASE,
)


def is_test_path(rel_path: str) -> bool:
    return bool(TEST_PATH_RE.search(rel_path.replace("\\", "/")))


def looks_like_placeholder(value: str) -> bool:
    return bool(PLACEHOLDER_RE.search(value))


def tracked_files(root: Path) -> List[str]:
    """返回 git 跟踪的文本文件相对路径列表。"""
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=str(root),
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(f"无法列出 git 跟踪文件: {exc}") from exc
    return [p for p in out.stdout.decode("utf-8", "replace").split("\0") if p]


def scan_text(rel_path: str, text: str) -> List[dict]:
    """扫描单个文件内容，返回命中列表。"""
    hits: List[dict] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for name, pattern in SECRET_PATTERNS:
            for match in pattern.finditer(line):
                value = match.group(0)
                if looks_like_placeholder(value):
                    continue
                hits.append(
                    {
                        "file": rel_path,
                        "line": lineno,
                        "type": name,
                        "redacted": value[:6] + "***" + value[-4:],
                    }
                )
    return hits


def scan_repo(root: Path) -> List[dict]:
    hits: List[dict] = []
    for rel in tracked_files(root):
        if is_test_path(rel):
            continue
        path = root / rel
        if not path.is_file():
            continue
        # 跳过二进制文件（含 NUL 字节）
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\0" in raw:
            continue
        hits.extend(scan_text(rel, raw.decode("utf-8", "replace")))
    return hits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default="", help="仓库根目录（默认脚本上级目录）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = parser.parse_args()

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
    try:
        hits = scan_repo(root)
    except RuntimeError as exc:
        print(f"[secret-leaks] ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps({"hits": hits}, ensure_ascii=False, indent=2))
    elif hits:
        for h in hits:
            print(f"[secret-leaks] {h['file']}:{h['line']} ({h['type']}) {h['redacted']}")
    else:
        print("[secret-leaks] OK: no high-confidence secrets in tracked files")

    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
