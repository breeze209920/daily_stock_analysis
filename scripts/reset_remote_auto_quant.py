#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run the automatic-quant reset on the configured remote application."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import paramiko

HOST = os.environ.get("DSA_DEPLOY_HOST", "47.236.85.107")
USER = "root"
APP = "/root/daily_stock_analysis"


def connect() -> paramiko.SSHClient:
    password = os.environ.get("DSA_DEPLOY_PW")
    if not password:
        raise SystemExit("missing DSA_DEPLOY_PW")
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


def remote(client: paramiko.SSHClient, command: str, timeout: int = 300) -> tuple[int, str]:
    _, stdout, stderr = client.exec_command(command, timeout=timeout)
    text = (
        stdout.read().decode("utf-8", "replace")
        + stderr.read().decode("utf-8", "replace")
    ).strip()
    return stdout.channel.recv_exit_status(), text


def wait_for_health(client: paramiko.SSHClient, attempts: int = 30) -> tuple[bool, str]:
    last = ""
    for _ in range(attempts):
        code, last = remote(
            client,
            "curl -s -o /dev/null -w '%{http_code}' --max-time 5 "
            "http://127.0.0.1:8000/api/v1/health",
            timeout=20,
        )
        if code == 0 and last.strip() == "200":
            return True, last.strip()
        time.sleep(3)
    return False, last.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-id", type=int, default=7)
    parser.add_argument("--account-name", default="全新量化模拟-20260929")
    parser.add_argument("--strategy-name", default="全自动量化-稳健版")
    parser.add_argument("--initial-capital", type=float, default=100_000.0)
    args = parser.parse_args(argv)

    client = connect()
    summary: dict[str, object] = {
        "host": HOST,
        "app": APP,
        "user_id": args.user_id,
        "account_name": args.account_name,
        "strategy_name": args.strategy_name,
        "initial_capital": args.initial_capital,
    }
    stopped = False
    try:
        code, text = remote(client, "systemctl stop dsa-api; systemctl is-active dsa-api || true")
        stopped = True
        summary["stop"] = {"exit_code": code, "output": text}

        reset_cmd = (
            f"cd {APP} && .venv/bin/python scripts/reset_auto_quant.py "
            f"--db data/stock_analysis.db --data-dir data "
            f"--user-id {int(args.user_id)} "
            f"--account-name {args.account_name!r} "
            f"--strategy-name {args.strategy_name!r} "
            f"--initial-capital {float(args.initial_capital)} "
            "--reset-files --create-account --apply"
        )
        code, text = remote(client, reset_cmd, timeout=600)
        summary["reset"] = {
            "exit_code": code,
            "output_tail": text[-4000:],
        }
        if code != 0:
            raise RuntimeError("remote reset failed")

        code, text = remote(
            client,
            "docker exec dsa-mongo mongosh --quiet stock_agent "
            "--eval 'printjson(db.screening_tasks.deleteMany({}))'",
            timeout=120,
        )
        summary["screening_tasks"] = {"exit_code": code, "output": text}
        if code != 0:
            raise RuntimeError("screening task cleanup failed")
    except Exception as exc:
        summary["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        if stopped:
            code, text = remote(client, "systemctl start dsa-api")
            healthy, health = wait_for_health(client)
            summary["restart"] = {
                "exit_code": code,
                "output": text,
                "healthy": healthy,
                "health": health,
            }
        client.close()
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
