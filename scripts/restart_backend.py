# -*- coding: utf-8 -*-
"""后端发布重启：先确认没有重数据任务在跑，重启后等 /health 200 才算发布完成。

为什么需要它
    服务是单进程 uvicorn，重启窗口里网关会连续返回 502；如果重启时正好有
    warehouse 刷新 / 公共池预热这类 oneshot 在跑，2 核会被压满，启动从十几秒
    拖到 30s+，前端一分钟能攒出几百条失败请求。这个脚本把
    「检查空闲 -> 重启 -> 等就绪」固定下来，避免手工重启漏掉等待。

用法
    python scripts/restart_backend.py            # 空闲检查 + 重启 + 等就绪
    python scripts/restart_backend.py --check    # 只检查当前是否适合发布
    python scripts/restart_backend.py --force    # 无视忙碌状态强制重启

环境变量
    DSA_DEPLOY_PW          服务器口令（必需）
    DSA_DEPLOY_HOST        服务器地址（默认 47.236.85.107）
    DSA_API_HEALTH_TIMEOUT 等待 /health 的超时秒数（默认 180）
"""
from __future__ import annotations

import os
import sys
import time

for _stream in (sys.stdout, sys.stderr):
    reconfigure = getattr(_stream, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8", errors="replace")

try:
    import paramiko
except ImportError:  # pragma: no cover - 部署依赖缺失时给人话提示
    sys.exit("后端重启需要 paramiko：pip install paramiko")

HOST = os.environ.get("DSA_DEPLOY_HOST", "47.236.85.107")
USER = "root"
APP = "/root/daily_stock_analysis"
HEALTH_TIMEOUT = int(os.environ.get("DSA_API_HEALTH_TIMEOUT", "180"))

# 预编译范围：覆盖服务启动会导入的代码树。实测 2 核机器上 import api.app
# 冷启动 34s、有可用 .pyc 时 23s，预编译能把「重启窗口」里的编译开销提前付掉。
PRECOMPILE_TARGETS = "api src data_provider bot main.py server.py"

# 这些 oneshot 都是重 CPU/IO 的数据任务：跑着的时候重启 API，
# 启动会被拖慢，502 窗口从十几秒变成半分钟以上。
BUSY_UNITS = (
    "dsa-warehouse-refresh",
    "dsa-pool-day",
    "dsa-pool-night",
    "dsa-pool-report",
    "dsa-fourprice-build",
    "dsa-ledger-backtest",
    "dsa-ledger-market",
)


def connect() -> "paramiko.SSHClient":
    password = os.environ.get("DSA_DEPLOY_PW")
    if not password:
        sys.exit("缺少服务器口令：请先设置环境变量 DSA_DEPLOY_PW")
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


def run(client: "paramiko.SSHClient", command: str, timeout: int = 300) -> str:
    _, stdout, stderr = client.exec_command(command, timeout=timeout)
    output = (stdout.read() + stderr.read()).decode("utf-8", "replace")
    return output.strip()


def busy_units(client: "paramiko.SSHClient") -> list:
    """返回当前处于 active 状态的数据任务单元。"""
    probe = " ".join(f"if systemctl is-active --quiet {unit}; then echo {unit}; fi;" for unit in BUSY_UNITS)
    active = run(client, probe, timeout=60)
    return [line.strip() for line in active.splitlines() if line.strip()]


def precompile(client: "paramiko.SSHClient") -> None:
    """把启动要导入的代码树预编译成 .pyc，避免每次都把编译算进重启窗口。"""
    started = time.time()
    output = run(
        client,
        f"cd {APP} && .venv/bin/python -m compileall -q {PRECOMPILE_TARGETS} 2>&1 | tail -3",
        timeout=900,
    )
    if output:
        print("   ", output)
    print(f"[precompile] 完成，用时 {time.time() - started:.1f}s")


def wait_health(client: "paramiko.SSHClient") -> bool:
    """轮询本机 /health，直到 200 或超时。"""
    started = time.time()
    deadline = started + HEALTH_TIMEOUT
    last = ""
    while time.time() < deadline:
        code = run(
            client,
            "curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:8000/health",
            timeout=30,
        )
        last = code.strip() or "(empty)"
        if last == "200":
            print(f"[health] 200，用时 {time.time() - started:.1f}s")
            return True
        time.sleep(2)
    print(f"[health] 超时 {HEALTH_TIMEOUT}s，最后返回 {last}")
    print("[health] 最近日志：")
    print(run(client, "journalctl -u dsa-api -n 20 --no-pager | tail -20", timeout=60))
    return False


def main() -> int:
    check_only = "--check" in sys.argv
    force = "--force" in sys.argv
    skip_precompile = "--no-precompile" in sys.argv

    client = connect()
    try:
        active = busy_units(client)
        if active:
            print("[busy] 以下数据任务正在运行： " + ", ".join(active))
            print("[busy] 现在重启会把启动拖到 30s+，建议等它们结束；确实要发就加 --force。")
            if check_only or not force:
                return 2
        else:
            print("[idle] 没有重数据任务在跑，可以发布。")

        if check_only:
            return 0

        if not skip_precompile:
            precompile(client)

        started = time.time()
        print("[restart] systemctl restart dsa-api …")
        run(client, "systemctl restart dsa-api", timeout=180)
        print("[restart] 已触发，等待 /health 就绪（重启窗口内网关会短暂 502，属预期）")
        ok = wait_health(client)
        print(f"[restart] 用时 {time.time() - started:.1f}s，unit={run(client, 'systemctl is-active dsa-api')}")
        return 0 if ok else 1
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
