# -*- coding: utf-8 -*-
"""Deploy the current workspace runtime code without creating a local commit.

Use this only when the remote application directory is deployed as a code tree
instead of a Git checkout. The script uploads a runtime-only archive, creates a
remote backup, runs a syntax gate, restarts ``dsa-api.service`` and rolls back
automatically when health verification fails.

Environment:
    DSA_DEPLOY_PW       Remote root password (required)
    DSA_DEPLOY_HOST     Remote host (default: 47.236.85.107)
"""

from __future__ import annotations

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
                archive.add(item, arcname=item.relative_to(source_dir).as_posix())
                count += 1
        else:
            for relative in RUNTIME_PATHS:
                source = REPO / relative
                if not source.exists():
                    continue
                if source.is_file():
                    if _should_include(source):
                        archive.add(source, arcname=relative)
                        count += 1
                    continue
                for item in source.rglob("*"):
                    if not item.is_file() or not _should_include(item):
                        continue
                    archive.add(item, arcname=item.relative_to(REPO).as_posix())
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
    paths = " ".join(RUNTIME_PATHS)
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
    build_package(source_dir=source_dir)
    if dry_run:
        print("[dry-run] package built; no remote changes made")
        return 0
    client = connect()
    try:
        upload(client)
        prepare_stage(client)
        backup_dir = backup_remote(client)
        deploy_and_restart(client, backup_dir=backup_dir)
        verify_public(client)
        print(f"\nworkspace deployment complete; rollback backup: {backup_dir}")
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
