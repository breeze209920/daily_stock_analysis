# -*- coding: utf-8 -*-
"""把服务器上的文件（运行期产物 / 文档 / 台账）拉回本地目录，使本地与线上对齐。

为什么需要
    ``scripts/check_code_alignment.py`` 只做「本地 vs 服务器」的对比，代码之外的
    运行期产物（评分快照、Kronos 台账、晋级率标定表、eval-baseline 等）一直只存在于
    服务器上，本地看不到也就无法核对。本脚本负责反方向：**按需把线上文件同步到本地**。

默认范围（相对仓库根）
    docs/eval-baseline、src/data/jiayi_score、data/*.json、data/short_term_review、
    data/recommendation、data/playbook、data/youzi、data/recheck_3d、data/watch、
    data/market_quant，以及三个台账 DB（kronos 次日 / 融合 / 打板概率）。

范围只含**运行期产物**：代码目录（src/、api/、apps/ 等）不在其中，因为代码以本地/提交为准；
若误拉代码文件，用 ``git checkout -- <path>`` 还原即可（本脚本不会主动改代码）。

默认**不拉**（体积大或含用户私有数据，需显式开关）
    data/warehouse.duckdb (--include-warehouse)、data/stock_analysis.db (--include-main-db)、
    data/stock_platform_users (--include-platform-users)、data/models、data/backups、data/cache、static。

行为
    先比大小，再比 sha256；只有不一致或本地缺失才下载（``--force`` 可强制覆盖）。
    逐个文件先写临时文件再替换，避免中断留下半成品。

用法
    .venv/bin/python scripts/pull_server_files.py --dry-run       # 只看会拉什么
    .venv/bin/python scripts/pull_server_files.py                 # 默认范围
    .venv/bin/python scripts/pull_server_files.py --include-warehouse
    .venv/bin/python scripts/pull_server_files.py --only data/ docs/eval-baseline

环境变量
    DSA_DEPLOY_PW    服务器口令（必需）
    DSA_DEPLOY_HOST  服务器地址（默认 47.236.85.107）
"""
from __future__ import annotations

import argparse
import os
import posixpath
import sys
from pathlib import Path
from typing import Dict, List, Tuple

try:
    import paramiko
except ImportError:  # pragma: no cover - 与其它部署脚本一致，缺依赖时给人话提示
    sys.exit("pull_server_files 需要 paramiko：pip install paramiko")

REPO = Path(__file__).resolve().parent.parent
HOST = os.environ.get("DSA_DEPLOY_HOST", "47.236.85.107")
USER = "root"
APP = "/root/daily_stock_analysis"

DEFAULT_PATHS = (
    "docs/eval-baseline",
    "src/data/jiayi_score",
    "data/short_term_review",
    "data/recommendation",
    "data/playbook",
    "data/youzi",
    "data/recheck_3d",
    "data/watch",
    "data/market_quant",
    "data/kronos_next_day_ledger.db",
    "data/kronos_next_day_fusion.db",
    "data/limit_up_prob_ledger.db",
)

#: 顶层 ``data/*.json``（标定表、快照、台账导出等），单独写 glob，避免把子目录卷进来。
DEFAULT_GLOBS = ("data/*.json",)

OPTIONAL_PATHS = {
    "--include-warehouse": ("data/warehouse.duckdb",),
    "--include-main-db": ("data/stock_analysis.db",),
    "--include-platform-users": ("data/stock_platform_users",),
}


def connect() -> "paramiko.SSHClient":
    pw = os.environ.get("DSA_DEPLOY_PW")
    if not pw:
        sys.exit("缺少服务器口令：请先设置环境变量 DSA_DEPLOY_PW")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=pw, timeout=25,
                   banner_timeout=30, auth_timeout=30)
    return client


def run(client: "paramiko.SSHClient", cmd: str, timeout: int = 300) -> str:
    _, out, err = client.exec_command(cmd, timeout=timeout)
    return (out.read().decode("utf-8", "replace") + err.read().decode("utf-8", "replace")).strip()


def remote_listing(client: "paramiko.SSHClient", paths: List[str], globs: List[str]) -> Dict[str, int]:
    """返回 ``{相对仓库根的路径: 字节数}``；目录展开为其中所有文件。"""
    found: Dict[str, int] = {}
    chunks: List[str] = []
    for rel in paths:
        quoted = f"'{rel}'"
        chunks.append(f"find {quoted} -type f -printf '%s\\t%p\\n' 2>/dev/null")
    for pattern in globs:
        directory, _, name = pattern.rpartition("/")
        chunks.append(
            f"find '{directory or '.'}' -maxdepth 1 -type f -name '{name}' -printf '%s\\t%p\\n' 2>/dev/null"
        )
    script = "cd " + APP + " && { " + " ; ".join(chunks) + " ; }"
    for line in run(client, script, timeout=600).splitlines():
        size, _, path = line.partition("\t")
        if not path or not size.strip().isdigit():
            continue
        rel = posixpath.normpath(path.strip()).lstrip("/")
        if rel.startswith(".."):
            continue
        found[rel] = int(size)
    return found


def remote_hashes(client: "paramiko.SSHClient", rel_paths: List[str]) -> Dict[str, str]:
    """批量取远端 sha256（分批，避免超命令行长度）。"""
    hashes: Dict[str, str] = {}
    batch = 150
    for i in range(0, len(rel_paths), batch):
        chunk = rel_paths[i:i + batch]
        quoted = " ".join("'" + p.replace("'", "'\\''") + "'" for p in chunk)
        out = run(client, f"cd {APP} && sha256sum {quoted} 2>/dev/null", timeout=600)
        for line in out.splitlines():
            digest, _, path = line.partition("  ")
            if digest and path:
                hashes[posixpath.normpath(path.strip())] = digest.strip()
    return hashes


def local_hash(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f}{unit}" if unit == "B" else f"{value:.1f}{unit}"
        value /= 1024.0
    return f"{value:.1f}GB"


def main() -> int:
    ap = argparse.ArgumentParser(description="把服务器文件拉回本地（对齐本地目录）")
    ap.add_argument("--dry-run", action="store_true", help="只列出将拉取的文件，不写盘")
    ap.add_argument("--force", action="store_true", help="忽略 sha 一致性，强制覆盖")
    ap.add_argument("--only", nargs="*", default=None, help="只处理这些路径（替换默认范围）")
    ap.add_argument("--exclude", nargs="*", default=None, help="从范围里排除这些前缀（如 data/market_quant）")
    for flag in OPTIONAL_PATHS:
        ap.add_argument(flag, action="store_true", help=f"额外包含 {OPTIONAL_PATHS[flag][0]}")
    args = ap.parse_args()

    if args.only:
        paths = list(args.only)
        globs: List[str] = []
    else:
        paths = list(DEFAULT_PATHS)
        globs = list(DEFAULT_GLOBS)
        for flag, extra in OPTIONAL_PATHS.items():
            if getattr(args, flag.lstrip("-").replace("-", "_"), False):
                paths.extend(extra)
    if args.exclude:
        paths = [p for p in paths if not any(p.startswith(prefix) for prefix in args.exclude)]
        globs = [g for g in globs if not any(g.startswith(prefix) for prefix in args.exclude)]

    client = connect()
    try:
        listing = remote_listing(client, paths, globs)
        if not listing:
            print("服务器上没有匹配的文件")
            return 0

        todo: List[Tuple[str, int]] = []
        unchanged = 0
        for rel, size in sorted(listing.items()):
            local = REPO / rel
            if local.is_file() and not args.force:
                if local.stat().st_size == size:
                    unchanged += 1
                    continue
            todo.append((rel, size))

        print(f"服务器匹配 {len(listing)} 个文件；本地已一致 {unchanged} 个；待拉取 {len(todo)} 个")
        if args.force:
            print("（--force：所有匹配文件都会重下）")

        if args.dry_run:
            for rel, size in todo[:80]:
                print(f"   would pull  {rel}  ({_human(size)})")
            if len(todo) > 80:
                print(f"   ... 其余 {len(todo) - 80} 个")
            return 0

        if not todo:
            print("无需下载：本地已与服务器一致")
            return 0

        # 先比 sha：大小相同但内容不同的也要拉
        hashes = remote_hashes(client, [rel for rel, _ in todo])
        final: List[Tuple[str, int]] = []
        for rel, size in todo:
            local = REPO / rel
            if local.is_file() and not args.force and hashes.get(rel) == local_hash(local):
                unchanged += 1
                continue
            final.append((rel, size))

        print(f"sha256 复核后仍需拉取 {len(final)} 个")
        sftp = client.open_sftp()
        sftp.get_channel().settimeout(900)
        written = 0
        total_bytes = 0
        try:
            for rel, size in final:
                target = REPO / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_suffix(target.suffix + ".pulltmp")
                sftp.get(f"{APP}/{rel}", str(tmp))
                tmp.replace(target)
                written += 1
                total_bytes += size
                print(f"   pulled  {rel}  ({_human(size)})")
        finally:
            sftp.close()
        print(f"完成：写入 {written} 个文件，合计 {total_bytes / 1048576:.2f} MB")
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
