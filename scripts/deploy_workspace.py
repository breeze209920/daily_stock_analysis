# -*- coding: utf-8 -*-
"""Deploy the current workspace runtime code without creating a local commit.

Use this only when the remote application directory is deployed as a code tree
instead of a Git checkout. The script uploads a runtime-only archive, creates a
remote backup, runs a syntax gate, restarts ``dsa-api.service`` and rolls back
automatically when health verification fails.

Freshness guard
    Before uploading anything, compare mtimes of the high-risk code paths
    (``src`` / ``api`` / ``data_provider`` / ``bot`` / ``apps/dsa-web/src`` /
    ``main.py`` / ``server.py``) between the server and this workspace.
    If the server holds newer or server-only files, abort: this is exactly the
    2026-10-23 incident where syncing the local tree overwrote a newer remote
    console. ``--force`` overrides; ``--check-only`` only runs the comparison.

Environment:
    DSA_DEPLOY_PW       Remote root password (required)
    DSA_DEPLOY_HOST     Remote host (default: 47.236.85.107)
"""

from __future__ import annotations

import hashlib
import io
import os
import sys
import tarfile
import tempfile
import time
from pathlib import Path

try:
    import paramiko
except ImportError:  # pragma: no cover - deployment dependency
    sys.exit("workspace deployment requires paramiko")

REPO = Path(__file__).resolve().parent.parent
HOST = os.environ.get("DSA_DEPLOY_HOST", "47.236.85.107")
USER = "root"
APP = "/root/daily_stock_analysis"
SERVICE = "dsa-api.service"
REMOTE_PACKAGE = "/root/dsa_workspace_deploy.tar.gz"
REMOTE_STAGE = "/root/dsa_workspace_stage"
BACKUP_ROOT = "/root/dsa_workspace_backups"
KEEP_BACKUPS = 5
LOCAL_PACKAGE = Path(tempfile.gettempdir()) / "dsa_workspace_deploy.tar.gz"
# 保新核对只盯高风险代码面：运行期数据、文档、脚本由定时任务或人工生成，
# 服务器侧存在更新文件是常态，不应拦住部署。
CORE_PATHS = ("src", "api", "data_provider", "bot", "apps/dsa-web/src", "main.py", "server.py")
# 允许服务器时间与本地时间戳有少量偏差；超过该值才判定服务器更新。
FRESHNESS_TOLERANCE_SECONDS = 2.0

# 运行期产物：服务器每次部署都会重写，本地值永远是旧的，不参与保新核对。
FRESHNESS_IGNORED = ("src/deploy_info.json",)

RUNTIME_PATHS = (
    ".claude",
    ".dockerignore",
    ".env.example",
    ".gitattributes",
    ".github",
    ".gitignore",
    "AGENTS.md",
    "CLAUDE.md",
    "LICENSE",
    "README.md",
    "SKILL.md",
    "main.py",
    "server.py",
    "api",
    "src",
    "data_provider",
    "bot",
    "agent_config",
    "templates",
    "strategies",
    "scripts",
    "docs",
    "tests",
    "docker",
    "clickhouse_users.xml",
    "deployment_audit.md",
    "docker-compose.stock-platform.yml",
    "memory_config.xml",
    "memory_users.xml",
    "pyproject.toml",
    "remote-docker-compose.yml",
    "requirements.txt",
    "requirements-ml.txt",
    "requirements-broker.txt",
    "setup.cfg",
    "stock_analysis.spec",
    "clear_all.py",
    "clear_auto_stocks.py",
    "find_unused.py",
    "fix_build.py",
    "fix_db.py",
    "fix_lint.py",
    "fix_manager.py",
    "fix_medium_pymongo.py",
    "fix_medium_rating.py",
    "fix_medium_sqlite.py",
    "fix_notification.py",
    "fix_shims.py",
    "fix_stockbar.py",
    "list_stocks.py",
    "rewrite_styles.py",
    "apps/dsa-web/index.html",
    "apps/dsa-web/package.json",
    "apps/dsa-web/package-lock.json",
    "apps/dsa-web/vite.config.ts",
    "apps/dsa-web/tailwind.config.js",
    "apps/dsa-web/tsconfig.json",
    "apps/dsa-web/tsconfig.app.json",
    "apps/dsa-web/tsconfig.node.json",
    "apps/dsa-web/src",
    "apps/dsa-web/tests",
    "apps/dsa-web/public",
    "apps/dsa-desktop/package.json",
    "apps/dsa-desktop/package-lock.json",
    "apps/dsa-desktop/src",
)

SKIP_PARTS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".DS_Store",
    ".git",
    ".venv",
    "node_modules",
    "dist",
    "coverage",
    "test-results",
    "playwright-report",
}

# 运行期产物目录：由定时任务/请求写入或重建，**绝不能随代码发布覆盖线上**。
#   data/jiayi_score/  甲乙评分快照（jiayi_composite_score.refresh_composite_snapshot 写入）
# 注意 src/data/ 下同时有代码（data_warehouse_sync.py 等），只能按子路径排除，不能整目录跳过。
# 背景：2026-10-11 排查发现「甲乙K线分析预测」卡片的生成时间回退到旧快照——
# 就是因为一次后端发布把仓库里那份 10/10 的快照推上了线。
# 2026-10-14：快照落盘路径修正为仓库根 data/jiayi_score（修复 _root_dir off-by-one）；
# 旧路径 src/data/jiayi_score 为子串，仍被本规则覆盖，弃用前无需额外配置。
SKIP_SUBPATHS = (
    "data/jiayi_score",
)


def connect() -> "paramiko.SSHClient":
    password = os.environ.get("DSA_DEPLOY_PW")
    if not password:
        sys.exit("missing DSA_DEPLOY_PW")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        HOST,
        username=USER,
        password=password,
        timeout=25,
        banner_timeout=30,
        auth_timeout=30,
    )
    return client


def remote(
    client: "paramiko.SSHClient",
    command: str,
    *,
    timeout: int = 300,
) -> tuple[int, str]:
    _, stdout, stderr = client.exec_command(command, timeout=timeout)
    text = (
        stdout.read().decode("utf-8", "replace")
        + stderr.read().decode("utf-8", "replace")
    )
    return stdout.channel.recv_exit_status(), text.strip()


def _should_include(path: Path) -> bool:
    if any(part in SKIP_PARTS for part in path.parts):
        return False
    if any(sub in path.as_posix() for sub in SKIP_SUBPATHS):
        return False
    if any(".bak" in part for part in path.parts):
        return False
    return path.name not in {".env", ".env_remote", "server.log", "server.pid"}


def _md5_variants(path: Path) -> set[str]:
    """本地文件的等价校验和集合：原始字节 + CRLF 归一后。

    Windows 侧 ``core.autocrlf=true`` 把文本文件签出成 CRLF，服务器上是 LF；反向上传
    Windows 文件时又会出现服务器 CRLF、本地 LF。同一个提交在两边字节不同、内容却一致，
    按单一字节比对会把整棵树误判成「服务器有新版」（2026-10-26 实测 106 个文件里
    105 个只是换行差异）。这里把两种形态都当作本地等价值，只有归一后仍不同才算差异。
    """
    data = path.read_bytes()
    return {
        hashlib.md5(data).hexdigest(),
        hashlib.md5(data.replace(b"\r\n", b"\n")).hexdigest(),
    }


def assert_local_is_newest(client: "paramiko.SSHClient", *, force: bool = False) -> None:
    """部署前保新核对：服务器代码树不得新于本地，也不得存在本地没有的代码文件。

    同时比对 mtime 与 md5：手工上传过的文件 mtime 会是上传时刻（比本地新），
    但内容相同，不能误判成「服务器有新版」；只有内容不同且服务器更新时才拦截。
    """
    print("[0/6] 保新核对：服务器代码树不得新于本地 …")
    paths = " ".join(CORE_PATHS)
    code, output = remote(
        client,
        f"cd {APP} && find {paths} -type f -printf '%T@\\t%p\\n' 2>/dev/null",
        timeout=240,
    )
    if code != 0:
        sys.exit(f"无法读取服务器代码树时间戳（exit={code}），已中止部署")
    remote_mtimes: dict[str, float] = {}
    for line in output.splitlines():
        stamp, sep, relative = line.partition("\t")
        if not sep:
            continue
        try:
            remote_mtimes[relative] = float(stamp)
        except ValueError:
            continue

    code, output = remote(
        client,
        f"cd {APP} && find {paths} -type f -print0 2>/dev/null | xargs -0 -r md5sum",
        timeout=240,
    )
    if code != 0:
        sys.exit(f"无法读取服务器代码树校验和（exit={code}），已中止部署")
    remote_hashes: dict[str, str] = {}
    for line in output.splitlines():
        hash_value, sep, relative = line.partition("  ")
        if sep and len(hash_value) == 32:
            remote_hashes[relative] = hash_value

    newer: list[str] = []
    remote_only: list[tuple[str, float]] = []
    checked = 0
    same_content = 0
    newest_local = 0.0
    for relative, remote_ts in remote_mtimes.items():
        local = REPO / relative
        # __pycache__/.bak 等本来就不参与发布的文件不进入核对，避免误拦。
        # deploy_info.json 是部署时写入的运行期构建信息（git 已忽略），本地旧值不代表代码落后。
        if not _should_include(local) or relative in FRESHNESS_IGNORED:
            continue
        if not local.is_file():
            remote_only.append((relative, remote_ts))
            continue
        checked += 1
        local_ts = local.stat().st_mtime
        if local_ts > newest_local:
            newest_local = local_ts
        if remote_hashes.get(relative) in _md5_variants(local):
            same_content += 1
            continue
        if remote_ts > local_ts + FRESHNESS_TOLERANCE_SECONDS:
            newer.append(relative)

    # 只有「比本地任何代码都新」的服务器独有文件才算风险；更早的是历史遗留副本
    # （历史重构删掉但服务器没删的旧模块），本次部署不会删除它们，也不覆盖新版。
    blocking_only = [p for p, ts in remote_only if ts > newest_local + FRESHNESS_TOLERANCE_SECONDS]
    legacy_only = [p for p, ts in remote_only if ts <= newest_local + FRESHNESS_TOLERANCE_SECONDS]
    if legacy_only:
        print(f"    提示：服务器有 {len(legacy_only)} 个早于本地最新改动的独有代码文件（历史遗留，不拦截）")

    offenders = newer + blocking_only
    if offenders:
        detail = "\n".join(f"    - {path}" for path in offenders[:15])
        more = f"\n    … 共 {len(offenders)} 个" if len(offenders) > 15 else ""
        message = (
            f"服务器上有 {len(newer)} 个「内容不同且比本地更新」的代码文件、"
            f"{len(blocking_only)} 个比本地更新的独有代码文件，已拒绝部署（避免覆盖线上新版）：\n"
            f"{detail}{more}\n"
            "请先从服务器取回这些文件并合入本地；确认要覆盖时加 --force。"
        )
        if not force:
            sys.exit(message)
        print("    !! --force：忽略服务器更新检查\n    " + message.replace("\n", "\n    "))
    else:
        print(f"    通过：核对 {checked} 个文件（{same_content} 个内容一致），"
              "服务器无更新/独有代码文件")


#: 打包时需要统一成 LF 的文本类型。Windows 工作区（core.autocrlf=true）检出的是
#: CRLF，直接打进 tar 会让服务器文件与 main 的 LF blob 逐行不同，部署闸门每次都
#: 刷一屏假 "WIP"。二进制与换行敏感的格式不在白名单内，保持原样。
LF_SUFFIXES = frozenset({
    ".py", ".pyi", ".sh", ".bash", ".j2", ".jinja", ".jinja2",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
    ".md", ".txt", ".html", ".css", ".js", ".ts", ".tsx", ".jsx",
    ".sql", ".csv", ".env",
})


def _add_normalized(archive: tarfile.TarFile, source: Path, arcname: str) -> None:
    """把单个文件写入包，保留权限位并按需把 CRLF 归一成 LF。"""
    info = archive.gettarinfo(str(source), arcname)
    # 符号链接（如 CLAUDE.md -> AGENTS.md）只在 tar 头里存链接目标，不能附带数据：
    # 按普通文件写入会把后续成员的头挤歪，解包只能读到前一部分。
    if not info.isreg():
        archive.addfile(info)
        return
    suffix = source.suffix.lower()
    if suffix in {".sh", ".bash"}:
        # Windows 无执行位，tar 会写成 0666，解包后服务器脚本就丢了 +x。
        info.mode = 0o755
    if suffix in LF_SUFFIXES:
        data = source.read_bytes().replace(b"\r\n", b"\n")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
        return
    with source.open("rb") as handle:
        archive.addfile(info, handle)


def build_package(source_dir: Path | None = None) -> None:
    print("[1/6] packaging runtime patch ...")
    count = 0
    with tarfile.open(LOCAL_PACKAGE, "w:gz") as archive:
        if source_dir is not None:
            source_dir = source_dir.resolve()
            if not source_dir.is_dir():
                sys.exit(f"source directory not found: {source_dir}")
            for item in source_dir.rglob("*"):
                if not item.is_file() or not _should_include(item):
                    continue
                _add_normalized(archive, item, item.relative_to(source_dir).as_posix())
                count += 1
        else:
            for relative in RUNTIME_PATHS:
                source = REPO / relative
                if not source.exists():
                    continue
                if source.is_file():
                    if _should_include(source):
                        _add_normalized(archive, source, relative)
                        count += 1
                    continue
                for item in source.rglob("*"):
                    if not item.is_file() or not _should_include(item):
                        continue
                    _add_normalized(archive, item, item.relative_to(REPO).as_posix())
                    count += 1
    if count == 0:
        sys.exit("no runtime files found")
    print(f"    {LOCAL_PACKAGE.name}: {LOCAL_PACKAGE.stat().st_size / 1048576:.2f} MB, {count} files")


def upload(client: "paramiko.SSHClient") -> None:
    print("[2/6] uploading runtime package ...")
    sftp = client.open_sftp()
    try:
        sftp.get_channel().settimeout(600)
        sftp.put(str(LOCAL_PACKAGE), REMOTE_PACKAGE)
    finally:
        sftp.close()


def prepare_stage(client: "paramiko.SSHClient") -> None:
    print("[3/6] validating package on remote staging ...")
    script = f"""
set -e
rm -rf {REMOTE_STAGE}
mkdir -p {REMOTE_STAGE}
tar -xzf {REMOTE_PACKAGE} -C {REMOTE_STAGE}
test -f {REMOTE_STAGE}/api/v1/endpoints/call_auction.py
test -f {REMOTE_STAGE}/src/services/comprehensive_analysis_service.py
cd {REMOTE_STAGE}
find . -type f -name "*.py" -print0 | xargs -0 -r {APP}/.venv/bin/python -m py_compile
echo "stage_files=$(find {REMOTE_STAGE} -type f | wc -l)"
"""
    code, output = remote(client, script, timeout=600)
    print("    " + output.replace("\n", "\n    "))
    if code != 0:
        sys.exit(f"remote staging validation failed ({code})")


def backup_remote(client: "paramiko.SSHClient") -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir = f"{BACKUP_ROOT}/{stamp}"
    paths = " ".join(RUNTIME_PATHS)
    script = f"""
set -e
mkdir -p {backup_dir}
cd {APP}
existing=""
for path in {paths}; do
  [ -e "$path" ] && existing="$existing $path"
done
if [ -n "$existing" ]; then
  tar -czf {backup_dir}/runtime_before.tar.gz $existing
fi
echo "$existing" > {backup_dir}/manifest.txt
echo "{backup_dir}"
"""
    code, output = remote(client, script, timeout=300)
    if code != 0:
        sys.exit(f"remote backup failed ({code}): {output}")
    print(f"[4/6] remote backup: {output.splitlines()[-1]}")
    return backup_dir


def deploy_and_restart(
    client: "paramiko.SSHClient",
    *,
    backup_dir: str,
) -> None:
    print("[5/6] deploying runtime code and restarting service ...")
    script = f"""
set -e
tar -xzf {REMOTE_PACKAGE} -C {APP}
cd {APP}
{APP}/.venv/bin/python -m compileall -q api src data_provider bot main.py server.py
if [ -x /root/dsa_pre_deploy_gate.sh ]; then
  /root/dsa_pre_deploy_gate.sh
fi
systemctl restart {SERVICE}
ok=0
for i in $(seq 1 60); do
  sleep 3
  health=$(curl -s -o /dev/null -w "%{{http_code}}" --max-time 5 http://127.0.0.1:8000/api/v1/health || true)
  home=$(curl -s -o /dev/null -w "%{{http_code}}" --max-time 5 http://127.0.0.1:8000/ || true)
  runtime=$({APP}/.venv/bin/python -c 'from src.services.comprehensive_analysis_service import build_comprehensive_analysis; from src.services.call_auction_service import CallAuctionService; from api.v1.schemas.history import AnalysisReport; assert hasattr(CallAuctionService(), "evaluate_stock"); assert "comprehensive_analysis" in AnalysisReport.model_fields; print("runtime_import_ok")' 2>/dev/null || true)
  if [ "$health" = "200" ] && [ "$home" = "200" ] && [ "$runtime" = "runtime_import_ok" ]; then
    ok=1
    echo "runtime_import_ok"
    break
  fi
done
if [ "$ok" != "1" ]; then
  echo "post-deploy verification failed"
  exit 20
fi
find {BACKUP_ROOT} -mindepth 1 -maxdepth 1 -type d | sort | head -n -{KEEP_BACKUPS} | xargs -r rm -rf
echo "deploy_ok"
"""
    code, output = remote(client, script, timeout=600)
    print("    " + output.replace("\n", "\n    "))
    if code == 0:
        return
    print("deployment verification failed; rolling back ...")
    rollback(client, backup_dir=backup_dir)
    sys.exit(f"deployment failed and was rolled back ({code})")


def rollback(client: "paramiko.SSHClient", *, backup_dir: str) -> None:
    print("[rollback] restoring previous runtime ...")
    backup_file = f"{backup_dir}/runtime_before.tar.gz"
    paths = " ".join(RUNTIME_PATHS)
    script = f"""
set -e
cd {APP}
for path in {paths}; do
  rm -rf -- "$path"
done
if [ -f {backup_file} ]; then
  tar -xzf {backup_file} -C {APP}
fi
systemctl restart {SERVICE}
ok=0
for i in $(seq 1 60); do
  sleep 3
  code=$(curl -s -o /dev/null -w "%{{http_code}}" --max-time 5 http://127.0.0.1:8000/api/v1/health || true)
  if [ "$code" = "200" ]; then ok=1; break; fi
done
[ "$ok" = "1" ]
echo "rollback_ok"
"""
    code, output = remote(client, script, timeout=600)
    print("    " + output.replace("\n", "\n    "))
    if code != 0:
        sys.exit("rollback completed with errors; manual intervention required")


def refresh_snapshot(client: "paramiko.SSHClient") -> None:
    """把服务器上的部署快照刷新成当前线上代码。

    不刷新就会踩坑（2026-10-26 复盘）：``check_pool_ledgers.py --auto-heal`` 由 cron 每
    30 分钟执行，恢复源是 ``data/deploy_snapshot``。快照停在旧版本时，一次误判就会把
    线上代码整块盖回快照那天，而且回退后标记齐全、巡检显示 missing=0，问题完全隐形。
    """
    print("[deploy] refreshing deploy snapshot ...")
    command = (
        f"cd {APP} && {APP}/.venv/bin/python scripts/check_pool_ledgers.py --refresh-snapshot"
    )
    code, output = remote(client, command, timeout=180)
    print("    " + output.replace("\n", "\n    "))
    if code != 0:
        # 部署本身已经成功，这里只告警：失败意味着下次 auto-heal 仍可能回退，需要人工补跑。
        print("    WARNING: snapshot refresh failed; run it manually before the next auto-heal")


def verify_public(client: "paramiko.SSHClient") -> None:
    print("[6/6] public verification ...")
    checks = (
        ("health", "curl -s -o /dev/null -w '%{http_code}' --max-time 10 https://stock.jiayiai.vip/api/v1/health"),
        ("home", "curl -s -o /dev/null -w '%{http_code}' --max-time 15 https://stock.jiayiai.vip/"),
    )
    for name, command in checks:
        code, output = remote(client, command, timeout=60)
        print(f"    {name}: {output}")
        if code != 0 or output.strip() != "200":
            sys.exit(f"public {name} verification failed")


def main() -> int:
    args = sys.argv[1:]
    dry_run = "--dry-run" in args
    force = "--force" in args
    check_only = "--check-only" in args
    rollback_dir = None
    source_dir = None
    for index, value in enumerate(args):
        if value == "--rollback" and index + 1 < len(args):
            rollback_dir = args[index + 1]
        elif value.startswith("--rollback="):
            rollback_dir = value.split("=", 1)[1]
        if value == "--source-dir" and index + 1 < len(args):
            source_dir = Path(args[index + 1])
        elif value.startswith("--source-dir="):
            source_dir = Path(value.split("=", 1)[1])
    if rollback_dir:
        client = connect()
        try:
            rollback(client, backup_dir=rollback_dir)
            verify_public(client)
        finally:
            client.close()
        return 0
    if check_only:
        client = connect()
        try:
            assert_local_is_newest(client, force=force)
        finally:
            client.close()
        print("\n保新核对完成；--check-only 未上传、未修改服务器。")
        return 0
    build_package(source_dir=source_dir)
    if dry_run:
        print("[dry-run] package built; no remote changes made")
        return 0
    client = connect()
    try:
        assert_local_is_newest(client, force=force)
        upload(client)
        prepare_stage(client)
        backup_dir = backup_remote(client)
        deploy_and_restart(client, backup_dir=backup_dir)
        verify_public(client)
        refresh_snapshot(client)
        print(f"\nworkspace deployment complete; rollback backup: {backup_dir}")
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
