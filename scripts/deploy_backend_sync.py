"""部署后端 Python 文件到服务器（SSH 直传 + 重启服务）。

仅上传本次新增/修改的后端文件，不动前端。
用法：python scripts/deploy_backend_sync.py
依赖：paramiko（deploy_frontend.py 已安装）
环境变量：DSA_DEPLOY_PW（必需），DSA_DEPLOY_HOST（默认 47.236.85.107）
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import paramiko

HOST = os.environ.get("DSA_DEPLOY_HOST", "47.236.85.107")
USER = "root"
APP = "/root/daily_stock_analysis"

# 本次新增/修改的后端文件（相对仓库根）
FILES = [
    "src/stock_platform/sync_event_hub.py",
    "src/stock_platform/user_watchlist.py",
    "src/stock_platform/user_activity.py",
    "src/stock_platform/user_favorites.py",
    "src/stock_platform/user_settings.py",
    "api/v1/schemas/platform_watchlist.py",
    "api/v1/endpoints/platform_watchlist.py",
    "api/v1/endpoints/platform_activity.py",
    "api/v1/endpoints/platform_favorites.py",
    "api/v1/endpoints/platform_settings.py",
    "api/v1/endpoints/platform_events.py",
    "api/v1/endpoints/platform_sync.py",
    "api/v1/endpoints/__init__.py",
    "api/v1/router.py",
]

REPO = Path(__file__).resolve().parent.parent


def connect() -> paramiko.SSHClient:
    pw = os.environ.get("DSA_DEPLOY_PW")
    if not pw:
        sys.exit("缺少服务器口令：请先设置环境变量 DSA_DEPLOY_PW")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=pw, timeout=25,
                   banner_timeout=30, auth_timeout=30)
    return client


def remote(client: paramiko.SSHClient, cmd: str, timeout: int = 120) -> tuple[int, str]:
    _, out, err = client.exec_command(cmd, timeout=timeout)
    text = out.read().decode("utf-8", "replace") + err.read().decode("utf-8", "replace")
    return out.channel.recv_exit_status(), text.strip()


def main() -> int:
    client = connect()
    try:
        sftp = client.open_sftp()
        for rel in FILES:
            local = REPO / rel
            remote_path = f"{APP}/{rel}"
            # 确保远端目录存在
            remote_dir = str(Path(remote_path).parent)
            remote(client, f"mkdir -p {remote_dir}")
            sftp.put(str(local), remote_path)
            print(f"  上传 {rel}")
        sftp.close()

        print("重启 dsa-api 服务 …")
        rc, text = remote(client, "systemctl restart dsa-api && sleep 2 && systemctl is-active dsa-api")
        print(f"  服务状态: {text}")

        print("健康检查 …")
        # dsa-api.service 监听 TCP/8000（见 unit 描述与 systemd 启动日志）；此前误写 5041，
        # 那是另一个 docker-proxy 占用的端口，返回 404 会让健康检查假失败。
        rc, text = remote(client, "curl -s -o /dev/null -w '%{http_code}' --max-time 20 http://127.0.0.1:8000/api/v1/health", timeout=30)
        print(f"  health: {text}")

        print("\n后端部署完成。")
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
