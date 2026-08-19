import subprocess
import sys
import time

ssh_opts = ["-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=10", "-o", "IdentitiesOnly=yes"]
sshpass_cmd = ["sshpass", "-p", "Ljfluojinfu99"]
host = "root@47.236.85.107"
dir_path = "/root/daily_stock_analysis"

print("Uploading backend_update.tar.gz...", flush=True)
scp_cmd = sshpass_cmd + ["scp"] + ssh_opts + ["backend_update.tar.gz", f"{host}:{dir_path}/"]

max_retries = 6
for attempt in range(max_retries):
    result = subprocess.run(scp_cmd, capture_output=True, text=True)
    if result.returncode == 0:
        print("Upload successful!", flush=True)
        break
    print(f"SCP failed (attempt {attempt + 1}): {result.stderr.strip()}", flush=True)
    time.sleep(3)
else:
    sys.exit(1)

print("Extracting and restarting docker...", flush=True)
ssh_cmd = sshpass_cmd + ["ssh"] + ssh_opts + [host, f"cd {dir_path} && tar -xzf backend_update.tar.gz && docker restart stock-server"]
for attempt in range(max_retries):
    result = subprocess.run(ssh_cmd, capture_output=True, text=True)
    if result.returncode == 0:
        print(f"Extraction output: {result.stdout}", flush=True)
        break
    print(f"SSH command failed (attempt {attempt + 1}): {result.stderr.strip()}", flush=True)
    time.sleep(3)
else:
    sys.exit(1)

print("Deployment completed successfully!", flush=True)
