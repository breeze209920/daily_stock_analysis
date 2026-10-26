# -*- coding: utf-8 -*-
"""前端部署：本地构建 -> 打包 -> 上传 -> 服务器原子替换 -> 校验（失败可回滚）。

为什么不用 git
    ``static-stage/`` 是构建产物（约 18MB），不入库；它正好是
    ``apps/dsa-web/vite.config.ts`` 里的 ``outDir``，所以这里只需把该目录打包上传。

安全网
    服务器侧先把包解到临时目录 ``.static_new``，校验首页入口与它引用的资源齐备后，
    再整体替换 ``static/``；避免上传/解包中途失败把线上留成半成品页面。
    替换前会把旧目录备份到 ``/root/dsa_static_backup/``（默认只保留最近 1 份，可用 DSA_KEEP_BACKUPS 调整）。

依赖
    ``paramiko``（``pip install paramiko``）。

用法
    python scripts/deploy_frontend.py                # 构建 + 部署
    python scripts/deploy_frontend.py --skip-build   # 用现有 static-stage/ 直接部署
    python scripts/deploy_frontend.py --check-only   # 只做「保新核对」，不连服务器
    python scripts/deploy_frontend.py --rollback     # 回滚到最近一次备份

保新核对
    ``--skip-build`` 直接复用 ``static-stage/``，历史上曾把过期构建产物推上线
    （2026-10-26：线上入口是旧包 index-Bw68ueO-，缺少成本计算器 / T+0 预测四价）。
    因此部署前必须比对 ``static-stage/index.html`` 的构建时间与 ``apps/dsa-web``
    源码最新修改时间；构建比源码旧就拒绝部署。确认要强行发布时加 ``--force``。

环境变量
    DSA_DEPLOY_PW     服务器口令（必需）
    DSA_DEPLOY_HOST   服务器地址（默认 47.236.85.107）
    DSA_STATIC_ASSET_KEEP_MINUTES  资产保留窗口（分钟，默认 0 = 只留当前构建）
    DSA_KEEP_BACKUPS  静态备份保留份数（默认 0 = 不保留历史备份）
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    reconfigure = getattr(_stream, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8", errors="replace")

try:
    import paramiko
except ImportError:  # pragma: no cover - 部署依赖缺失时给人话提示
    sys.exit("前端部署需要 paramiko：pip install paramiko")

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
WEB = REPO / "apps" / "dsa-web"
STATIC = REPO / "static-stage"
LOCAL_TAR = Path(tempfile.gettempdir()) / "dsa_static_build.tar.gz"

HOST = os.environ.get("DSA_DEPLOY_HOST", "47.236.85.107")
USER = "root"
APP = "/root/daily_stock_analysis"
REMOTE_TAR = "/root/dsa_static_new.tar.gz"
BACKUP_DIR = "/root/dsa_static_backup"
KEEP_BACKUPS = int(os.environ.get("DSA_KEEP_BACKUPS", "0"))
# 资产清理保留窗口（分钟）：保留当前构建的资源，以及窗口内的历史资源；
# 窗口外的历史哈希资源会被删除。默认 0 = 只留当前构建（避免旧版 chunk 与新页面混用）；
# 需要照顾「昨天打开、今天再切路由」的旧标签页时，可调大到 1440（24h）。
ASSET_KEEP_MINUTES = int(os.environ.get("DSA_STATIC_ASSET_KEEP_MINUTES", "0"))

# 参与「构建是否过期」判定的是真正会进 bundle 的输入：src/、public/ 与 Web 根配置。
# 测试文件与 node_modules 不影响产物，排除掉避免误报拦截部署。
SOURCE_ROOTS = ("src", "public")
SOURCE_ROOT_FILES = (
    "index.html",
    "vite.config.ts",
    "package.json",
    "package-lock.json",
    "tailwind.config.js",
    "tsconfig.json",
    "tsconfig.app.json",
    "tsconfig.node.json",
)
SOURCE_SKIP_PARTS = {"__tests__", "node_modules", "dist", "coverage"}
SOURCE_SKIP_SUFFIXES = (".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx")
# 允许「构建时间」略早于源码时间（文件系统时间戳精度 / 检出时间差），超过该值才判定过期。
FRESHNESS_TOLERANCE_SECONDS = 1.0
PACK_SKIP_SUFFIXES = (".map", ".gz", ".br")


def read_entry_asset(static_dir: Path) -> str:
    """从 index.html 解出入口 chunk 文件名（如 index-xxxx.js），找不到返回空串。"""
    index_html = static_dir / "index.html"
    if not index_html.exists():
        return ""
    for line in index_html.read_text(encoding="utf-8", errors="replace").splitlines():
        match = re.search(r"/assets/(index-[A-Za-z0-9._-]+\.js)", line)
        if match:
            return match.group(1)
    return ""


def newest_source() -> tuple[float, str]:
    """返回（最新源码 mtime, 相对路径）。"""
    newest = (0.0, "")
    for root_name in SOURCE_ROOTS:
        root = WEB / root_name
        if not root.exists():
            continue
        for item in root.rglob("*"):
            if not item.is_file():
                continue
            if any(part in SOURCE_SKIP_PARTS for part in item.parts):
                continue
            if item.name.endswith(SOURCE_SKIP_SUFFIXES):
                continue
            mtime = item.stat().st_mtime
            if mtime > newest[0]:
                newest = (mtime, item.relative_to(REPO).as_posix())
    for name in SOURCE_ROOT_FILES:
        item = WEB / name
        if item.is_file() and item.stat().st_mtime > newest[0]:
            newest = (item.stat().st_mtime, item.relative_to(REPO).as_posix())
    return newest


def assert_artifact_fresh(*, force: bool = False) -> None:
    """部署前保新核对：构建产物必须不早于源码，且入口资源必须齐备。"""
    print("[0/6] 保新核对：static-stage 是否新于 apps/dsa-web 源码 …")
    index_html = STATIC / "index.html"
    if not index_html.exists():
        sys.exit(f"{STATIC} 里没有 index.html，先跑一次构建（npm run build）")
    built_at = index_html.stat().st_mtime
    built_text = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(built_at))
    source_at, source_path = newest_source()
    if source_at > built_at + FRESHNESS_TOLERANCE_SECONDS:
        source_text = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(source_at))
        message = (
            f"静态构建已过期：static-stage/index.html 构建于 {built_text}，"
            f"但源码 {source_path} 修改于 {source_text}。\n"
            "请先执行 npm run build 重新构建；确认要发布旧构建时加 --force。"
        )
        if not force:
            sys.exit(message)
        print("    !! --force：忽略构建过期检查\n    " + message.replace("\n", "\n    "))
    else:
        print(f"    构建 {built_text} ≥ 源码最新 {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(source_at))}"
              f"（{source_path or '无源码文件'}）")

    entry = read_entry_asset(STATIC)
    if not entry:
        sys.exit("static-stage/index.html 里找不到 entry chunk（/assets/index-*.js），构建产物不完整")
    if not (STATIC / "assets" / entry).exists():
        sys.exit(f"入口 chunk 缺失：static-stage/assets/{entry}，构建产物不完整")
    print(f"    入口 chunk 存在：{entry}")



def connect() -> "paramiko.SSHClient":
    pw = os.environ.get("DSA_DEPLOY_PW")
    if not pw:
        sys.exit("缺少服务器口令：请先设置环境变量 DSA_DEPLOY_PW")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=pw, timeout=25,
                   banner_timeout=30, auth_timeout=30)
    return client


def build() -> None:
    print("[1/6] 本地构建前端 …")
    started = time.time()
    proc = subprocess.run("npm run build", cwd=WEB, shell=True,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    for line in (proc.stdout or "").strip().splitlines()[-3:]:
        print("   ", line)
    if proc.returncode != 0:
        sys.exit(f"构建失败（exit={proc.returncode}）:\n" + (proc.stderr or "")[-1500:])
    print(f"    构建完成，{time.time() - started:.1f}s")


def pack() -> None:
    print("[2/6] 打包 static-stage/ …")
    if not (STATIC / "index.html").exists():
        sys.exit(f"{STATIC} 里没有 index.html，先跑一次构建")
    count = 0
    with tarfile.open(LOCAL_TAR, "w:gz") as tar:
        for item in sorted(STATIC.iterdir()):
            files = [item] if item.is_file() else [p for p in item.rglob("*") if p.is_file()]
            for file_path in files:
                # 源映射与预压缩副本不进包：线上由 dsa_publish_static.sh 重新生成，
                # 带上去只会让 static/ 与网关堆积过期 .map/.gz/.br（实测 15MB .map）。
                if file_path.name.endswith(PACK_SKIP_SUFFIXES):
                    continue
                tar.add(file_path, arcname=file_path.relative_to(STATIC).as_posix())
                count += 1
    print(f"    {LOCAL_TAR.name}  {LOCAL_TAR.stat().st_size / 1048576:.2f} MB, {count} files")


def upload(client: "paramiko.SSHClient") -> None:
    print("[3/6] 上传 …")
    started = time.time()
    sftp = client.open_sftp()
    sftp.get_channel().settimeout(600)
    sftp.put(str(LOCAL_TAR), REMOTE_TAR)
    sftp.close()
    print(f"    完成，{time.time() - started:.1f}s")


def remote(client: "paramiko.SSHClient", cmd: str, timeout: int = 300) -> tuple[int, str]:
    _, out, err = client.exec_command(cmd, timeout=timeout)
    text = out.read().decode("utf-8", "replace") + err.read().decode("utf-8", "replace")
    return out.channel.recv_exit_status(), text.strip()


def deploy(client: "paramiko.SSHClient") -> str:
    """解包校验 + 备份 + 原子替换；返回备份目录名（供回滚提示）。"""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    print("[4/6] 服务器侧解包到临时目录并校验 …")
    keep_old_assets = ASSET_KEEP_MINUTES > 0
    copy_old_assets = (
        "[ -d static/assets ] && cp -an static/assets/. .static_new/assets/ || true"
        if keep_old_assets else ""
    )
    script = f"""
set -e
cd {APP}
rm -rf .static_new && mkdir .static_new
tar -xzf {REMOTE_TAR} -C .static_new
mkdir -p .static_new/assets
{copy_old_assets}
[ -f .static_new/index.html ] || {{ echo "缺少 index.html"; exit 2; }}
[ -f .static_new/stocks.index.json ] || {{ echo "缺少 stocks.index.json"; exit 3; }}
missing=0
for a in $(grep -oE '/assets/[A-Za-z0-9._-]+' .static_new/index.html | sort -u); do
  [ -f ".static_new${{a}}" ] || {{ echo "入口引用的资源缺失: $a"; missing=1; }}
done
[ $missing -eq 0 ] || exit 4
echo "解包与校验通过: $(find .static_new -type f | wc -l) 个文件"
"""
    rc, text = remote(client, script)
    print("   ", text.replace("\n", "\n    "))
    if rc != 0:
        remote(client, f"rm -rf {APP}/.static_new")
        sys.exit(f"服务器侧校验失败（exit={rc}），线上文件未做任何改动")

    print("[5/6] 备份旧 static/、原子替换并清理历史资产 …")
    script = f"""
set -e
mkdir -p {BACKUP_DIR}
cp -a {APP}/static {BACKUP_DIR}/static-{stamp}
cd {APP}
mv static .static_old && mv .static_new static && rm -rf .static_old

# ── 资产清理 ──────────────────────────────────────────────────────────
# 默认只保留「当前构建」的资源（KEEP=0 时不再拷贝旧 assets，因此不会累积旧 chunk）。
assets_before=$(find static/assets -type f | wc -l)
size_before=$(du -sh static/assets | cut -f1)
{"find static/assets -type f -mmin +%d -delete" % ASSET_KEEP_MINUTES if keep_old_assets else ":"}
assets_after=$(find static/assets -type f | wc -l)
size_after=$(du -sh static/assets | cut -f1)

# ── 兜底校验：index.html 引用的资源绝不能被清掉 ────────────────────────
entry_missing=0
for a in $(grep -oE '/assets/[A-Za-z0-9._-]+' static/index.html | sort -u); do
  [ -f "static${{a}}" ] || {{ echo "清理误删入口资源: $a"; entry_missing=1; }}
done
if [ "$entry_missing" -ne 0 ]; then
  echo "资产清理校验失败，回滚 static/"
  rm -rf .static_rb && mv static .static_rb && cp -a {BACKUP_DIR}/static-{stamp} static && rm -rf .static_rb
  exit 5
fi

# 按修改时间倒序保留最近 KEEP_BACKUPS 份；显式跳过本次新建的备份，
# 避免命名规则差异（static-<时间戳> 与 static-<标签>-<时间戳>）导致字典序错序误删新备份
ls -1t {BACKUP_DIR} | tail -n +{KEEP_BACKUPS + 1} | while read -r d; do
  if [ "$d" != "static-{stamp}" ]; then rm -rf "{BACKUP_DIR}/$d"; fi
done
echo "已替换；备份: {BACKUP_DIR}/static-{stamp}"
echo "资产清理: $assets_before -> $assets_after 个文件, $size_before -> $size_after"
echo "当前 static: $(find static -type f | wc -l) 个文件, $(du -sh static | cut -f1)"
"""
    rc, text = remote(client, script)
    print("   ", text.replace("\n", "\n    "))
    if rc != 0:
        sys.exit(f"替换/清理失败（exit={rc}）")
    return f"static-{stamp}"


def verify(client: "paramiko.SSHClient") -> None:
    print("[6/6] 线上校验 …")
    entry = read_entry_asset(STATIC)
    checks = [
        ("首页", 'curl -s -o /dev/null -w "%{http_code} %{time_total}s" --max-time 20 http://127.0.0.1:8000/'),
        ("健康接口", 'curl -s -o /dev/null -w "%{http_code} %{time_total}s" --max-time 20 http://127.0.0.1:8000/api/v1/health'),
        ("stock 索引", 'curl -s -o /dev/null -w "%{http_code} %{size_download}B" --max-time 30 http://127.0.0.1:8000/stocks.index.json'),
    ]
    if entry:
        checks.append((f"入口 {entry}",
                       f'curl -s -o /dev/null -w "%{{http_code}} %{{time_total}}s" --max-time 20 '
                       f'http://127.0.0.1:8000/assets/{entry}'))
    for name, cmd in checks:
        _, text = remote(client, cmd)
        print(f"    {name:<24} {text}")
    _, text = remote(client, 'curl -s --max-time 20 https://stock.jiayiai.vip/ '
                             '| grep -oE "/assets/index-[A-Za-z0-9._-]+\\.js" | head -1')
    print(f"    {'经域名取到的入口':<22} {text}")
    if entry and entry not in text:
        print(f"    !! 域名返回的入口与本地构建不一致（本地 {entry}）")
        print("    !! 网关尚未同步到本次构建：等待 dsa_static_guard 发布，"
              "或手动执行 /root/dsa_publish_static.sh /root/daily_stock_analysis/static")


def rollback(client: "paramiko.SSHClient") -> None:
    _, text = remote(client, f"ls -1 {BACKUP_DIR} 2>/dev/null | sort | tail -1")
    latest = text.strip().splitlines()[-1] if text.strip() else ""
    if not latest:
        sys.exit("没有可用备份")
    print(f"回滚到 {BACKUP_DIR}/{latest}")
    _, text = remote(client, f"set -e; cd {APP} && rm -rf .static_rb && mv static .static_rb "
                             f"&& cp -a {BACKUP_DIR}/{latest} static && rm -rf .static_rb "
                             f"&& echo '已回滚: '$(find static -type f | wc -l)' 个文件'")
    print("   ", text)


def main() -> int:
    args = set(sys.argv[1:])
    force = "--force" in args
    if "--rollback" in args:
        client = connect()
        try:
            rollback(client)
            return 0
        finally:
            client.close()
    if "--skip-build" in args:
        print("[1/6] 跳过构建，使用现有 static-stage/")
    else:
        build()
    assert_artifact_fresh(force=force)
    if "--check-only" in args:
        print("\n保新核对通过；--check-only 未连接服务器、未做任何改动。")
        return 0
    client = connect()
    try:
        pack()
        upload(client)
        backup = deploy(client)
        verify(client)
        print(f"\n前端部署完成。回滚：python scripts/deploy_frontend.py --rollback（本次备份 {backup}）")
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
