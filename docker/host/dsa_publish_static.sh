#!/bin/bash
# Publish a completed build without emptying the live static directory.
set -euo pipefail
APP=/root/daily_stock_analysis
SRC=${1:-"$APP/static-stage"}
LIVE="$APP/static"
GWDIR=/root/jiayi-super-admin/aliyun-gateway/data/stock-static
LOCK=/tmp/dsa-static-publish.lock

exec 9>"$LOCK"
flock -n 9 || { echo "publish already running"; exit 0; }

if [ ! -f "$SRC/index.html" ]; then
  echo "missing $SRC/index.html" >&2
  exit 1
fi

mkdir -p "$LIVE/assets" "$GWDIR/assets"

while IFS= read -r -d '' file; do
  if [ -f "$file.gz" ] && gzip -t "$file.gz" 2>/dev/null && [ "$file.gz" -nt "$file" ]; then
    continue
  fi
  gzip -9 -k -f "$file"
done < <(find "$SRC" -type f \( -name '*.js' -o -name '*.css' -o -name '*.html' \) -print0)

# 预压缩 brotli（2026-10-24）：网关 nginx 用 brotli_static 直接发 .br，
# 比 gzip -9 再小 10~20%，且不占运行时 CPU。q10 是体积/耗时的折中。
while IFS= read -r -d '' file; do
  if [ -f "$file.br" ] && [ "$file.br" -nt "$file" ]; then
    continue
  fi
  brotli -q 10 -f -o "$file.br" "$file"
done < <(find "$SRC" -type f \( -name '*.js' -o -name '*.css' -o -name '*.html' -o -name 'stocks.index*.json' \) -print0)

# Hashed assets are additive. Keep old chunks for clients that are still
# finishing requests against a previous index.
if [ "$SRC" = "$LIVE" ]; then
  rsync -a --exclude '*.map' "$LIVE/assets/" "$GWDIR/assets/"
else
  rsync -a --exclude '*.map' "$SRC/assets/" "$LIVE/assets/"
  rsync -a --exclude '*.map' "$SRC/assets/" "$GWDIR/assets/"
fi

# 自动清理网关旧 chunk（2026-10-26）：发布只做增量复制，历史构建的 hash chunk
# 会在网关目录长期堆积（实测 288MB / 13k 文件）。这里只删「当前线上没有 + 修改
# 超过 24h」的文件：保留近一天内的旧 chunk，给仍在收尾请求的客户端兜底。
if [ -d "$GWDIR/assets" ]; then
  find "$LIVE/assets" -maxdepth 1 -type f -printf '%f\n' | sort > /tmp/dsa-live-assets.txt
  find "$GWDIR/assets" -maxdepth 1 -type f ! -newermt '24 hours ago' -printf '%f\n' \
    | sort | grep -Fxv -f /tmp/dsa-live-assets.txt > /tmp/dsa-gw-prune.txt || true
  if [ -s /tmp/dsa-gw-prune.txt ]; then
    (cd "$GWDIR/assets" && xargs -r rm -f < /tmp/dsa-gw-prune.txt)
    echo "pruned $(wc -l < /tmp/dsa-gw-prune.txt) stale gateway chunks"
  fi
  rm -f /tmp/dsa-live-assets.txt /tmp/dsa-gw-prune.txt
fi

for dest in "$LIVE" "$GWDIR"; do
  if ! cmp -s "$SRC/index.html" "$dest/index.html"; then
    install -m 0644 "$SRC/index.html" "$dest/.index.html.tmp.$$"
    mv -f "$dest/.index.html.tmp.$$" "$dest/index.html"
  fi
  if ! cmp -s "$SRC/index.html.gz" "$dest/index.html.gz"; then
    install -m 0644 "$SRC/index.html.gz" "$dest/.index.html.gz.tmp.$$"
    mv -f "$dest/.index.html.gz.tmp.$$" "$dest/index.html.gz"
  fi
done

chmod -R a+rX "$LIVE" "$GWDIR"
