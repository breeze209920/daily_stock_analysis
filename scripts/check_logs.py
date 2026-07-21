import subprocess
import sys

ssh_opts = ["-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=10"]
sshpass_cmd = ["sshpass", "-p", "Ljfluojinfu99"]
host = "root@47.236.85.107"

ssh_cmd = sshpass_cmd + ["ssh"] + ssh_opts + [host, "docker logs --tail 50 stock-server"]
result = subprocess.run(ssh_cmd, capture_output=True, text=True)
print(result.stdout)
if result.stderr:
    print(f"Error: {result.stderr}", file=sys.stderr)
