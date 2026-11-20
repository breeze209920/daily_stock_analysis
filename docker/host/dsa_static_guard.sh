#!/bin/bash
set -u
STATIC=${1:-/root/daily_stock_analysis/static}
LOCK=/tmp/dsa_static_guard.lock
exec 9>"$LOCK"
flock -n 9 || exit 0

ENTRY=""
HOMEPAGE=""
ok=0

has_marker() {
  grep -q -F "$1" "$STATIC"/assets/*.js 2>/dev/null
}

if [ -f "$STATIC/index.html" ]; then
  ENTRY=$(grep -oE '/assets/index-[A-Za-z0-9._-]+\.js' "$STATIC/index.html" 2>/dev/null | head -1)
fi
if [ -n "$ENTRY" ] && [ -f "$STATIC$ENTRY" ]; then
  HOMEPAGE=$(grep -oE 'HomePage-[A-Za-z0-9_-]+\.js' "$STATIC$ENTRY" 2>/dev/null | head -1)
fi

if [ -n "$ENTRY" ] && [ -f "$STATIC$ENTRY" ] \
  && [ -n "$HOMEPAGE" ] && [ -f "$STATIC/assets/$HOMEPAGE" ] \
  && has_marker 'jiayi-console-layout' \
  && has_marker 'left-wide-right-narrow' \
  && has_marker 'jiayi-score-overview' \
  && has_marker 'jiayi-score-auxiliary' \
  && has_marker 'factor-force-canvas' \
  && has_marker 'data-association-coverage' \
  && [ -f "$STATIC/industry-force/index.html" ] \
  && grep -q '行业势力图' "$STATIC/industry-force/index.html"; then
  ok=1
fi

if [ "$ok" = 1 ]; then
  if [ "${DRY_RUN:-0}" = 1 ]; then
    echo "build ok (entry=$ENTRY homepage=$HOMEPAGE)"
    exit 0
  fi
  bash /root/dsa_publish_static.sh "$STATIC" >/dev/null 2>&1 || true
  exit 0
fi

echo "$(date '+%F %T') invalid current build (entry=${ENTRY:-none} homepage=${HOMEPAGE:-none})"
exit 2
