# -*- coding: utf-8 -*-
"""
生成部署指纹文件 src/deploy_info.json。

在打包部署前运行：python3 scripts/generate_deploy_info.py
生成内容：version / git_sha / build_time / frontend_md5 / backend_md5。
输出文件随 src/ 一起打包部署，供 /api/v1/system/version 返回。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "src" / "deploy_info.json"

# 后端指纹覆盖范围：与部署包一致（排除静态资源与运行时数据）
BACKEND_ROOTS = ["main.py", "api", "src", "data_provider", "bot", "agent_config", "strategies"]
RUNTIME_ARTIFACT_DIRS = {ROOT / "src" / "reports"}
RELATIVE_OUTPUT = OUTPUT.relative_to(ROOT)
RELATIVE_RUNTIME_ARTIFACT_DIRS = {
    path.relative_to(ROOT) for path in RUNTIME_ARTIFACT_DIRS
}
TEXT_SUFFIXES = {
    ".cfg",
    ".ini",
    ".json",
    ".md",
    ".proto",
    ".py",
    ".sh",
    ".toml",
    ".txt",
    ".yaml",
    ".yml",
}


def _git_sha() -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(ROOT), "log", "-1", "--format=%h"],
            capture_output=True, text=True, timeout=5,
        )
        sha = result.stdout.strip()
        return sha if sha else "unknown"
    except Exception:  # noqa: BLE001 - CLI/CI 脚本有意 print 或探测降级（审计 H3 第九批）
        return "unknown"


def _file_md5(path: Path) -> str:
    h = hashlib.md5()
    if path.suffix.lower() in TEXT_SUFFIXES:
        h.update(path.read_bytes().replace(b"\r\n", b"\n"))
    else:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
    return h.hexdigest()


def _backend_md5() -> str:
    entries = []
    for root in BACKEND_ROOTS:
        p = ROOT / root
        if p.is_file():
            if p.name in (".DS_Store",) or p.suffix in (".pyc", ".pyo"):
                continue
            entries.append(f"{p.relative_to(ROOT).as_posix()}:{_file_md5(p)}")
        elif p.is_dir():
            for fp in sorted(p.rglob("*")):
                if not fp.is_file():
                    continue
                rel = fp.relative_to(ROOT)
                if rel == RELATIVE_OUTPUT or any(
                    parent in RELATIVE_RUNTIME_ARTIFACT_DIRS for parent in rel.parents
                ):
                    continue
                if fp.name == ".DS_Store" or "__pycache__" in fp.parts or fp.suffix in (".pyc", ".pyo"):
                    continue
                entries.append(f"{rel.as_posix()}:{_file_md5(fp)}")
    entries.sort()
    digest = hashlib.md5("\n".join(entries).encode("utf-8")).hexdigest()
    return digest


def _frontend_md5() -> str:
    index = ROOT / "static" / "index.html"
    if not index.exists():
        return "unknown"
    return _file_md5(index)


def main() -> int:
    info = {
        "version": "3.11",
        "git_sha": _git_sha(),
        "build_time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "frontend_md5": _frontend_md5(),
        "backend_md5": _backend_md5(),
    }
    OUTPUT.write_text(
        json.dumps(info, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"deploy info written: {OUTPUT}")
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
