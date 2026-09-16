# -*- coding: utf-8 -*-
"""
一键全量部署脚本：打包 backend + frontend static + web apps 一次性安全推送至生产服务器
"""

import subprocess
import sys
import time

ssh_opts = ["-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=20", "-o", "IdentitiesOnly=yes", "-o", "PubkeyAuthentication=no"]
sshpass_cmd = ["sshpass", "-p", "Ljfluojinfu99"]
host = "root@47.236.85.107"
dir_path = "/root/daily_stock_analysis"

print("[Deploy] 正在打包全量生产资源 full_release.tar.gz ...", flush=True)
pack_cmd = [
    "tar", "--no-xattrs", "-czf", "full_release.tar.gz",
    "api/", "src/", "data_provider/", "docs/", "static/", "apps/dsa-web/src/"
]
res = subprocess.run(pack_cmd)
if res.returncode != 0:
    print("[Deploy] 打包失败")
    sys.exit(1)

print("[Deploy] 上传全量包到远程服务器...", flush=True)
scp_cmd = sshpass_cmd + ["scp"] + ssh_opts + ["full_release.tar.gz", f"{host}:{dir_path}/"]

max_retries = 5
for attempt in range(max_retries):
    result = subprocess.run(scp_cmd, capture_output=True, text=True)
    if result.returncode == 0:
        print("[Deploy] 上传成功！", flush=True)
        break
    print(f"[Deploy] SCP 尝试 {attempt + 1} 失败: {result.stderr.strip()}", flush=True)
    time.sleep(4)
else:
    print("[Deploy] 上传最终失败")
    sys.exit(1)

print("[Deploy] 远程解压并重启 stock-server 容器...", flush=True)
ssh_cmd = sshpass_cmd + ["ssh"] + ssh_opts + [
    host,
    f"cd {dir_path} && tar -xzf full_release.tar.gz && docker restart stock-server && docker exec stock-server pip install pywencai || true"
]
for attempt in range(max_retries):
    result = subprocess.run(ssh_cmd, capture_output=True, text=True)
    if result.returncode == 0:
        print("[Deploy] 远程解压与服务重启成功！", result.stdout.strip(), flush=True)
        break
    print(f"[Deploy] SSH 尝试 {attempt + 1} 失败: {result.stderr.strip()}", flush=True)
    time.sleep(4)
else:
    print("[Deploy] 远程命令执行失败")
    sys.exit(1)

print("[Deploy] 全量上线部署圆满完成！", flush=True)
