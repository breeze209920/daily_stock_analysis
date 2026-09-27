# -*- coding: utf-8 -*-
"""一条命令上线：推送后端（服务器钩子自动部署）+ 按需重建并部署前端。

后端
    ``git push origin main`` 后，由服务器 ``/root/daily_stock_analysis.git`` 的
    ``post-receive`` 钩子把代码检出到 ``/root/daily_stock_analysis``、重启
    ``dsa-api.service`` 并轮询健康接口；健康检查失败会回滚到上一个提交。
    部署日志：``/var/log/dsa-deploy.log``

前端
    ``static/`` 是构建产物、不入库，所以这里先看本次推送是否动过 ``apps/dsa-web/``；
    动过（或显式 ``--frontend``）才调用 ``deploy_frontend.py`` 重新构建并上传，
    免得纯后端改动也白跑一次 npm build。

依赖
    纯后端推送只用 git；部署前端另需 ``paramiko``（``pip install paramiko``）。

用法
    python scripts/deploy.py                # 推后端 +（前端有改动时才）部署前端
    python scripts/deploy.py --frontend     # 强制连前端一起部署
    python scripts/deploy.py --no-frontend  # 只推后端
    python scripts/deploy.py --dry-run      # 只看会做什么，不动任何东西

环境变量
    DSA_DEPLOY_PW     服务器口令（必需）
    DSA_DEPLOY_HOST   服务器地址（仅前端部署用，默认见 deploy_frontend.py）
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
FRONTEND_PREFIX = "apps/dsa-web/"


def git(*args: str) -> tuple[int, str]:
    """在仓库根跑一条 git 命令，返回 (returncode, stdout.strip())。"""
    proc = subprocess.run(["git", *args], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    return proc.returncode, (proc.stdout or "").strip()


def main() -> int:
    args = set(sys.argv[1:])
    dry = "--dry-run" in args

    if not os.environ.get("DSA_DEPLOY_PW"):
        sys.exit("缺少服务器口令：请先设置环境变量 DSA_DEPLOY_PW")

    rc, out = git("ls-remote", "origin", "refs/heads/main")
    if rc != 0:
        sys.exit("连不上 origin（部署服务器），检查网络与 DSA_DEPLOY_PW")
    remote_main = out.split()[0] if out else ""

    _, pending = git("rev-list", f"{remote_main}..HEAD")
    commits = [c for c in pending.splitlines() if c]
    if commits:
        _, files = git("diff", "--name-only", remote_main, "HEAD")
        changed = [f for f in files.splitlines() if f]
        print(f"后端：{len(commits)} 个提交待推送，涉及 {len(changed)} 个文件")
    else:
        changed = []
        print("后端：已是最新，无需推送")

    frontend_touched = any(f.startswith(FRONTEND_PREFIX) for f in changed)
    if "--frontend" in args:
        do_frontend = True
    elif "--no-frontend" in args:
        do_frontend = False
    else:
        do_frontend = frontend_touched
        if commits and not frontend_touched:
            print("前端：本次提交未改动 apps/dsa-web/，跳过（需要时用 --frontend 强制）")

    if do_frontend:
        for path in [f for f in changed if f.startswith(FRONTEND_PREFIX)][:5]:
            print(f"        前端改动: {path}")
        if not frontend_touched:
            print("        前端：强制部署（未检测到前端改动）")

    if dry:
        print(f"[dry-run] 将推送后端: {bool(commits)}；将部署前端: {do_frontend}")
        return 0

    if commits:
        print("\n=== 推送后端（服务器钩子自动部署，约 1 分钟）===")
        if subprocess.run(["git", "push", "origin", "main"], cwd=REPO).returncode != 0:
            sys.exit("推送失败")
        _, head = git("log", "--oneline", "-1")
        print(f"    已推送: {head}")

    if do_frontend:
        print("\n=== 部署前端 ===")
        cmd = [sys.executable, str(HERE / "deploy_frontend.py")]
        if "--skip-build" in args:
            cmd.append("--skip-build")
        if subprocess.run(cmd, cwd=REPO).returncode != 0:
            sys.exit("前端部署失败")

    if "--skip-check" not in args:
        print("\n=== 校验本地与服务器代码基线 ===")
        check_cmd = [
            sys.executable,
            str(HERE / "check_code_alignment.py"),
            "--check-frontend",
        ]
        if subprocess.run(check_cmd, cwd=REPO).returncode != 0:
            sys.exit("部署后代码对齐检查失败")

    print("\n上线完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
