# -*- coding: utf-8 -*-
"""生成「行业势力图」的申万一级 / 二级层级词典。

用法::

    python scripts/sync_industry_hierarchy.py                    # 拉取并写入 data/industry_hierarchy.json
    python scripts/sync_industry_hierarchy.py --out path.json    # 指定输出
    python scripts/sync_industry_hierarchy.py --upload           # 额外上传到部署服务器

为什么要单独落盘：层级词典（一级 31 个 / 二级 131 个 + 成分股）变化很慢，
而接口是高频读；把它物化成 JSON 后，运行时的接口只读本地仓库日线，不依赖外网。

上传需要环境变量 ``DSA_DEPLOY_PW``（服务器口令）与可选 ``DSA_DEPLOY_HOST``。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.industry_hierarchy_service import (  # noqa: E402
    build_hierarchy_payload,
    save_hierarchy,
)

REMOTE_PATH = "/root/daily_stock_analysis/data/industry_hierarchy.json"


def upload_to_server(local_path: Path, host: str, password: str) -> None:
    import paramiko

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(host, port=22, username="root", password=password, timeout=25)
    try:
        sftp = client.open_sftp()
        try:
            sftp.put(str(local_path), REMOTE_PATH)
            size = sftp.stat(REMOTE_PATH).st_size
        finally:
            sftp.close()
    finally:
        client.close()
    print(f"已上传 {local_path} -> {host}:{REMOTE_PATH}（{size} 字节）")


def main() -> int:
    parser = argparse.ArgumentParser(description="生成申万一级/二级行业层级词典")
    parser.add_argument("--out", default="", help="输出路径（默认 data/industry_hierarchy.json）")
    parser.add_argument("--upload", action="store_true", help="生成后上传到部署服务器")
    args = parser.parse_args()

    print("拉取申万一级 / 二级行业与成分股（走 akshare，需要外网）…")
    payload = build_hierarchy_payload()

    level1_count = len(payload["levels"])
    level2_count = sum(len(level["children"]) for level in payload["levels"])
    member_count = sum(
        len(child["members"]) for level in payload["levels"] for child in level["children"]
    )
    print(f"一级行业 {level1_count} 个，二级行业 {level2_count} 个，成分股条目 {member_count} 条")
    if payload.get("missing_children"):
        print(f"⚠ 有 {len(payload['missing_children'])} 个二级行业没取到成分股："
              f"{', '.join(payload['missing_children'][:10])}")

    out_path = Path(args.out) if args.out else Path("data/industry_hierarchy.json")
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    written = save_hierarchy(payload, out_path)
    print(f"已写入 {written}（{written.stat().st_size} 字节）")

    if args.upload:
        password = os.environ.get("DSA_DEPLOY_PW")
        if not password:
            sys.exit("上传需要设置 DSA_DEPLOY_PW")
        upload_to_server(written, os.environ.get("DSA_DEPLOY_HOST", "47.236.85.107"), password)

    return 0


if __name__ == "__main__":
    sys.exit(main())
