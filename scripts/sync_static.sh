#!/bin/bash
# ===================================
# 将前端构建产物 static-stage/ 同步到服务端读取的 static/
# ===================================
#
# 背景：vite build 写入 static-stage/（emptyOutDir=true，每代干净），
# 而 8000 端口的 Python 服务读取 static/。早期用 `cp -a static-stage/. static/`
# 只覆盖不删除，导致 static/assets 累积数千个旧 hash chunk（116MB）。
#
# 本脚本做两件事：
#   1) 镜像同步：static/ 与 static-stage/ 完全一致（含删除已不存在的旧文件）；
#   2) 同步后跑闭包校验，确认 index.html 引用的资源全部存在。
#
# 用法（仓库根目录）：
#   bash scripts/sync_static.sh            # 同步 + 校验
#   bash scripts/sync_static.sh --dry-run  # 只看会删什么，不动文件

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/static-stage"
DST="$ROOT/static"
DRY_RUN="${1:-}"

if [[ ! -f "$SRC/index.html" ]]; then
  echo "[sync] 找不到 $SRC/index.html，请先运行 npm run build（在 apps/dsa-web/）" >&2
  exit 2
fi

if ! command -v rsync >/dev/null 2>&1; then
  echo "[sync] 未检测到 rsync，退化为「先清 assets 再复制」+" \
       "scripts/prune_static_assets.py 做代次兜底。" >&2
  if [[ "$DRY_RUN" == "--dry-run" ]]; then
    "$ROOT/.venv/Scripts/python.exe" "$ROOT/scripts/prune_static_assets.py" --static-dir "$DST" --keep-generations 2
    exit 0
  fi
  mkdir -p "$DST/assets"
  # 只清 assets（哈希产物）；data-api/industry-force 等运行时目录保持不动
  find "$DST/assets" -maxdepth 1 -type f -delete
  cp -a "$SRC/." "$DST/"
else
  # --delete 覆盖旧 chunk；排除运行时可能写入的目录差异由 src 端同名结构保证
  RSYNC_ARGS=(-a --delete --exclude='data-api/**' --exclude='industry-force/**')
  [[ "$DRY_RUN" == "--dry-run" ]] && RSYNC_ARGS+=(--dry-run --itemize-changes)
  rsync "${RSYNC_ARGS[@]}" "$SRC/" "$DST/"
fi

if [[ "$DRY_RUN" != "--dry-run" ]]; then
  PY="$ROOT/.venv/Scripts/python.exe"
  [[ -x "$PY" ]] || PY=python
  "$PY" "$ROOT/scripts/check_static_assets.py" "$DST"
  echo "[sync] 完成：$SRC -> $DST"
fi
