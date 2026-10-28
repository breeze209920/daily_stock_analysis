# -*- coding: utf-8 -*-
"""Compare local source/config structure with the deployed server.

The check intentionally separates code from environment-specific values:

* source files are compared by SHA256;
* ``.env.example`` is compared as source;
* local and remote ``.env`` files are compared by variable names only;
* frontend code is represented by the active ``index-*.js`` entry.

Sensitive environment values are never printed.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shlex
import sys
import textwrap
from pathlib import Path
from typing import Iterable

try:
    import paramiko
except ImportError:  # pragma: no cover - deployment dependency
    sys.exit("alignment check requires paramiko")

REPO = Path(__file__).resolve().parent.parent
HOST = os.environ.get("DSA_DEPLOY_HOST", "47.236.85.107")
USER = "root"
APP = "/root/daily_stock_analysis"
MANIFEST_SCHEMA = 1

CODE_PATHS = (
    # Only the shipped collaboration assets; ``.claude/reviews`` holds local
    # analysis artifacts and must never be compared against the server.
    ".claude/skills",
    ".dockerignore",
    ".env.example",
    ".gitattributes",
    ".github",
    ".gitignore",
    "AGENTS.md",
    "CLAUDE.md",
    "LICENSE",
    "README.md",
    "SKILL.md",
    "main.py",
    "server.py",
    "api",
    "src",
    "data_provider",
    "bot",
    "agent_config",
    "templates",
    "strategies",
    "scripts",
    "docs",
    "tests",
    "docker",
    "clickhouse_users.xml",
    "deployment_audit.md",
    "docker-compose.stock-platform.yml",
    "memory_config.xml",
    "memory_users.xml",
    "pyproject.toml",
    "remote-docker-compose.yml",
    "requirements.txt",
    "requirements-ml.txt",
    "requirements-broker.txt",
    "setup.cfg",
    "stock_analysis.spec",
    "clear_all.py",
    "clear_auto_stocks.py",
    "find_unused.py",
    "fix_build.py",
    "fix_db.py",
    "fix_lint.py",
    "fix_manager.py",
    "fix_medium_pymongo.py",
    "fix_medium_rating.py",
    "fix_medium_sqlite.py",
    "fix_notification.py",
    "fix_shims.py",
    "fix_stockbar.py",
    "list_stocks.py",
    "rewrite_styles.py",
    "apps/dsa-web/index.html",
    "apps/dsa-web/package.json",
    "apps/dsa-web/package-lock.json",
    "apps/dsa-web/vite.config.ts",
    "apps/dsa-web/tailwind.config.js",
    "apps/dsa-web/tsconfig.json",
    "apps/dsa-web/tsconfig.app.json",
    "apps/dsa-web/tsconfig.node.json",
    "apps/dsa-web/src",
    "apps/dsa-web/tests",
    "apps/dsa-web/public",
    "apps/dsa-desktop/package.json",
    "apps/dsa-desktop/package-lock.json",
    "apps/dsa-desktop/src",
)

EXCLUDED_PARTS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".DS_Store",
    "node_modules",
    "dist",
    "coverage",
    "test-results",
    "playwright-report",
}

#: 运行期生成、不该参与对齐的路径（相对仓库根的前缀）。
#: 「甲乙综合评分」快照：2026-10-14 修复 `_root_dir` off-by-one 前落在
#: ``src/data/jiayi_score``（经 CODE_PATHS 的 ``src`` 被扫描到），修复后改落仓库根
#: ``data/jiayi_score``（不在 CODE_PATHS 内）。两条都列出：前者兼容尚未重新部署、
#: 仍写旧路径的服务器；后者显式留痕，避免后续有人把 ``data`` 加进扫描路径时漏排除。
RUNTIME_GENERATED_PREFIXES = (
    "data/jiayi_score",
    "src/data/jiayi_score",
    # 部署指纹：钩子/发布脚本每次上线都会重写（git 已忽略），
    # 本地值必然落后于服务器，不参与对齐判定。
    "src/deploy_info.json",
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    data = path.read_bytes()
    # Windows 检出与 Linux 服务器可能使用不同换行形式；文本内容先归一化为 LF，
    # 避免把 CRLF/LF 差异误判成代码断层。二进制文件保持原样。
    if b"\x00" not in data:
        data = data.replace(b"\r\n", b"\n")
    digest.update(data)
    return digest.hexdigest()


def _is_excluded(path: Path, root: Path) -> bool:
    relative = path.relative_to(root)
    if any(part in EXCLUDED_PARTS for part in relative.parts):
        return True
    relative_posix = relative.as_posix()
    if any(relative_posix == prefix or relative_posix.startswith(prefix + "/")
           for prefix in RUNTIME_GENERATED_PREFIXES):
        return True
    return any(
        ".bak" in part
        for part in relative.parts
    )


def collect_files(root: Path, paths: Iterable[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for relative in paths:
        source = root / relative
        if source.is_file():
            if not _is_excluded(source, root):
                result[relative] = _sha256_file(source)
            continue
        if not source.is_dir():
            continue
        for item in sorted(source.rglob("*")):
            if not item.is_file() or _is_excluded(item, root):
                continue
            result[item.relative_to(root).as_posix()] = _sha256_file(item)
    return result


def tree_digest(files: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(files[path].encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def _git_value(*args: str) -> str:
    import subprocess

    result = subprocess.run(
        ["git", *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def local_manifest() -> dict:
    files = collect_files(REPO, CODE_PATHS)
    status = _git_value("status", "--porcelain")
    return {
        "schema": MANIFEST_SCHEMA,
        "git_branch": _git_value("branch", "--show-current") or "detached",
        "git_sha": _git_value("rev-parse", "HEAD") or "unknown",
        "git_dirty": bool(status),
        "file_count": len(files),
        "tree_sha256": tree_digest(files),
    }


def connect() -> "paramiko.SSHClient":
    password = os.environ.get("DSA_DEPLOY_PW")
    if not password:
        sys.exit("missing DSA_DEPLOY_PW")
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


def remote(client: "paramiko.SSHClient", command: str, timeout: int = 300) -> tuple[int, str]:
    _, stdout, stderr = client.exec_command(command, timeout=timeout)
    text = (
        stdout.read().decode("utf-8", "replace")
        + stderr.read().decode("utf-8", "replace")
    )
    return stdout.channel.recv_exit_status(), text


def collect_remote_files(client: "paramiko.SSHClient") -> dict[str, str]:
    script = textwrap.dedent(
        f"""
        import base64
        import hashlib
        import json
        import pathlib

        root = pathlib.Path({APP!r})
        paths = json.loads({json.dumps(CODE_PATHS)!r})
        excluded = set(json.loads({json.dumps(sorted(EXCLUDED_PARTS))!r}))
        runtime_prefixes = tuple(json.loads({json.dumps(list(RUNTIME_GENERATED_PREFIXES))!r}))
        files = []
        for relative in paths:
            source = root / relative
            if source.is_file():
                files.append(source)
            elif source.is_dir():
                files.extend(item for item in source.rglob("*") if item.is_file())
        for item in sorted(set(files)):
            relative = item.relative_to(root)
            if any(part in excluded for part in relative.parts):
                continue
            relative_posix = relative.as_posix()
            if any(relative_posix == prefix or relative_posix.startswith(prefix + "/")
                   for prefix in runtime_prefixes):
                continue
            if any(".bak" in part for part in relative.parts):
                continue
            data = item.read_bytes()
            if b"\\x00" not in data:
                data = data.replace(b"\\r\\n", b"\\n")
            name = relative.as_posix().encode("utf-8", "surrogateescape")
            print(hashlib.sha256(data).hexdigest(), base64.b64encode(name).decode("ascii"))
        """
    ).strip()
    command = f"{shlex.quote(APP + '/.venv/bin/python')} - <<'PY'\n{script}\nPY"
    code, output = remote(client, command)
    if code != 0:
        raise RuntimeError(output.strip())
    result: dict[str, str] = {}
    for line in output.splitlines():
        match = re.match(r"^([0-9a-f]{64})\s+([A-Za-z0-9+/=]+)$", line.strip())
        if not match:
            continue
        digest, encoded = match.groups()
        path = base64.b64decode(encoded).decode("utf-8", "surrogateescape")
        result[path.removeprefix("./")] = digest
    return result


def frontend_entry(root: Path) -> str:
    # 本地构建产物在 ``static-stage/``（vite outDir，deploy_frontend.py 打包的就是它），
    # 服务器上前端落在 ``static/``。先看本地构建产物，缺失时再退回 ``static/``，
    # 避免本地没有 ``static/`` 时把“已对齐”误报成 missing。
    for candidate in (root / "static-stage" / "index.html", root / "static" / "index.html"):
        if not candidate.exists():
            continue
        match = re.search(
            r"/assets/(index-[A-Za-z0-9._-]+\.js)",
            candidate.read_text("utf-8", "replace"),
        )
        if match:
            return match.group(1)
    return ""


def remote_frontend_entry(client: "paramiko.SSHClient") -> str:
    code, output = remote(
        client,
        f"grep -oE '/assets/index-[A-Za-z0-9._-]+\\.js' {shlex.quote(APP + '/static/index.html')} | head -1",
        timeout=60,
    )
    return output.strip().split("/")[-1] if code == 0 else ""


def env_keys_from_text(text: str) -> set[str]:
    return {
        match.group(1)
        for match in re.finditer(r"(?m)^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", text)
    }


def remote_file_text(client: "paramiko.SSHClient", path: str) -> str:
    try:
        with client.open_sftp().open(path, "r") as handle:
            return handle.read().decode("utf-8", "replace")
    except OSError:
        return ""


def compare_files(
    local: dict[str, str],
    deployed: dict[str, str],
) -> tuple[list[str], list[str], list[str]]:
    local_paths = set(local)
    remote_paths = set(deployed)
    missing = sorted(remote_paths - local_paths)
    extra = sorted(local_paths - remote_paths)
    changed = sorted(
        path for path in local_paths & remote_paths if local[path] != deployed[path]
    )
    return missing, extra, changed


def print_paths(label: str, paths: list[str], limit: int = 30) -> None:
    if not paths:
        return
    print(f"{label}: {len(paths)}")
    for path in paths[:limit]:
        print(f"  - {path}")
    if len(paths) > limit:
        print(f"  ... {len(paths) - limit} more")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-manifest", type=Path, help="write local manifest JSON")
    parser.add_argument("--check-frontend", action="store_true", help="compare active frontend entry")
    parser.add_argument("--check-env-keys", action="store_true", help="compare .env variable names only")
    args = parser.parse_args()

    manifest = local_manifest()
    if args.write_manifest:
        args.write_manifest.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"local manifest written: {args.write_manifest}")
        return 0

    client = connect()
    try:
        deployed_files = collect_remote_files(client)
        local_files = collect_files(REPO, CODE_PATHS)
        missing, extra, changed = compare_files(local_files, deployed_files)

        print("=== CODE ALIGNMENT ===")
        print(f"local:  sha256={manifest['tree_sha256']} files={manifest['file_count']}")
        print(
            "remote: "
            f"sha256={tree_digest(deployed_files)} files={len(deployed_files)}"
        )
        print(f"git: branch={manifest['git_branch']} sha={manifest['git_sha']} dirty={manifest['git_dirty']}")
        print_paths("missing locally", missing)
        print_paths("missing on server", extra)
        print_paths("content differs", changed)

        frontend_ok = True
        if args.check_frontend:
            local_entry = frontend_entry(REPO)
            deployed_entry = remote_frontend_entry(client)
            frontend_ok = bool(local_entry) and local_entry == deployed_entry
            print("=== FRONTEND ALIGNMENT ===")
            print(f"local entry:  {local_entry or 'missing'}")
            print(f"remote entry: {deployed_entry or 'missing'}")
            print(f"frontend aligned: {frontend_ok}")

        env_ok = True
        if args.check_env_keys:
            local_env = (REPO / ".env").read_text("utf-8", "replace") if (REPO / ".env").exists() else ""
            remote_env = remote_file_text(client, APP + "/.env")
            local_keys = env_keys_from_text(local_env)
            remote_keys = env_keys_from_text(remote_env)
            missing_keys = sorted(remote_keys - local_keys)
            extra_keys = sorted(local_keys - remote_keys)
            env_ok = not missing_keys and not extra_keys
            print("=== ENV STRUCTURE (NAMES ONLY) ===")
            print(f"local keys:  {len(local_keys)}")
            print(f"remote keys: {len(remote_keys)}")
            print_paths("server-only keys", missing_keys, limit=100)
            print_paths("local-only keys", extra_keys, limit=100)
            print(f"env key structure aligned: {env_ok}")

        aligned = not missing and not extra and not changed and frontend_ok and env_ok
        print(f"ALIGNED={aligned}")
        return 0 if aligned else 1
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
