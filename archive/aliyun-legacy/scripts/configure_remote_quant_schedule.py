#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Update remote warehouse/quant scheduling and restart the API service."""

from __future__ import annotations

import json
import os
import time

import paramiko

HOST = os.environ.get("DSA_DEPLOY_HOST", "47.236.85.107")
USER = "root"
APP = "/root/daily_stock_analysis"
SERVICE = "dsa-api.service"


def connect() -> paramiko.SSHClient:
    password = os.environ.get("DSA_DEPLOY_PW")
    if not password:
        raise SystemExit("missing DSA_DEPLOY_PW")
    last_error: Exception | None = None
    for _ in range(8):
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(
                HOST,
                username=USER,
                password=password,
                timeout=35,
                banner_timeout=40,
                auth_timeout=40,
            )
            return client
        except Exception as exc:  # noqa: BLE001 - retry transient server resets
            last_error = exc
            client.close()
            time.sleep(5)
    raise RuntimeError(f"unable to connect to {HOST}: {last_error}")


def remote(client: paramiko.SSHClient, command: str, timeout: int = 300) -> tuple[int, str]:
    _, stdout, stderr = client.exec_command(command, timeout=timeout)
    text = (
        stdout.read().decode("utf-8", "replace")
        + stderr.read().decode("utf-8", "replace")
    ).strip()
    return stdout.channel.recv_exit_status(), text


def wait_for_health(client: paramiko.SSHClient, attempts: int = 40) -> tuple[bool, str]:
    last = ""
    for _ in range(attempts):
        code, last = remote(
            client,
            "curl -s -o /dev/null -w '%{http_code}' --max-time 8 "
            "http://127.0.0.1:8000/api/v1/health",
            timeout=20,
        )
        if code == 0 and last.strip() == "200":
            return True, last.strip()
        time.sleep(3)
    return False, last.strip()


def main() -> int:
    updates = {
        "WAREHOUSE_REFRESH_ENABLED": "true",
        "WAREHOUSE_REFRESH_TIME": "18:30",
        "WAREHOUSE_REFRESH_WORKERS": "4",
        "WAREHOUSE_REFRESH_RETRY_ATTEMPTS": "1",
        "WAREHOUSE_REFRESH_STARTUP_CATCH_UP": "false",
        "MARKET_QUANT_PRECOMPUTE_ENABLED": "true",
        "MARKET_QUANT_PRECOMPUTE_TIME": "08:30,15:35",
        "STOCK_PLATFORM_LICENSE_STATUS_CACHE_SECONDS": "30",
        "STOCK_PLATFORM_HEARTBEAT_REPORT_INTERVAL_SECONDS": "60",
    }
    script = r'''
import os, shutil, time
from pathlib import Path

app = Path("/root/daily_stock_analysis")
updates = __UPDATES__
env = app / ".env"
backup = app / "backups" / "env" / f"env_schedule_{time.strftime('%Y%m%d-%H%M%S')}"
backup.parent.mkdir(parents=True, exist_ok=True)
shutil.copy2(env, backup)
lines = env.read_text(encoding="utf-8").splitlines()
seen = set()
output = []
for line in lines:
    if "=" in line and not line.lstrip().startswith("#"):
        key = line.split("=", 1)[0].strip()
        if key in updates:
            output.append(f"{key}={updates[key]}")
            seen.add(key)
            continue
    output.append(line)
if output and output[-1].strip():
    output.append("")
for key, value in updates.items():
    if key not in seen:
        output.append(f"{key}={value}")
temporary = env.with_suffix(".env.tmp")
temporary.write_text("\n".join(output) + "\n", encoding="utf-8")
os.replace(temporary, env)
print("env_backup=" + str(backup))
print("updated=" + ",".join(sorted(updates)))
'''.replace("__UPDATES__", repr(updates))

    client = connect()
    summary: dict[str, object] = {"host": HOST, "updates": updates}
    try:
        code, text = remote(
            client,
            f"{APP}/.venv/bin/python - <<'PY'\n{script}\nPY",
            timeout=60,
        )
        summary["environment"] = {"exit_code": code, "output": text}
        if code != 0:
            raise RuntimeError("remote environment update failed")

        code, text = remote(client, f"systemctl restart {SERVICE}", timeout=120)
        healthy, health = wait_for_health(client)
        summary["service"] = {
            "exit_code": code,
            "output": text,
            "healthy": healthy,
            "health": health,
        }
        if not healthy:
            raise RuntimeError("service health check failed after restart")
    finally:
        client.close()
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
