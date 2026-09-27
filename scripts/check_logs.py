import os
import subprocess
import sys

ssh_opts = ["-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=10"]
password = os.environ.get("DSA_DEPLOY_PW")
if not password:
    raise SystemExit("缺少服务器口令：请先设置环境变量 DSA_DEPLOY_PW")
sshpass_cmd = ["sshpass", "-p", password]
host = os.environ.get("DSA_DEPLOY_HOST", "root@47.236.85.107")

ssh_cmd = sshpass_cmd + ["ssh"] + ssh_opts + [host, "docker logs --tail 50 stock-server"]
result = subprocess.run(ssh_cmd, capture_output=True, text=True)
print(result.stdout)
if result.stderr:
    print(f"Error: {result.stderr}", file=sys.stderr)
