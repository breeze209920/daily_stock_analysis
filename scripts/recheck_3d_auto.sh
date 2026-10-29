#!/usr/bin/env bash
# 3 日命中率自动复核（口径 A）—— 由 cron 每个交易日收盘后调用。
#
# 行为：
#   1) 先跑就绪门禁：目标日（默认 2026-10-09）之前的预测 cohort 是否都已具备 3 日窗口数据；
#   2) 未就绪 → 只记一行日志，退出码 0（不打扰、不产出半成品）；
#   3) 已就绪且尚未复核过 → 产出 recheck_3d_<target>.md/.json，并写哨兵文件防重复。
#
# 幂等：哨兵文件 data/recheck_3d/done_<target>.ok 存在即直接退出。
# 用法：bash scripts/recheck_3d_auto.sh [YYYY-MM-DD]

set -uo pipefail

# 仓库根由脚本自身位置推导，不硬编码部署路径：脚本位于 <repo>/scripts/。
APP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET="${1:-2026-10-09}"
OUT_DIR="$APP_ROOT/data/recheck_3d"
LOG="$OUT_DIR/auto.log"
SENTINEL="$OUT_DIR/done_${TARGET}.ok"

mkdir -p "$OUT_DIR"
cd "$APP_ROOT" || exit 1

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >>"$LOG"; }

if [ -f "$SENTINEL" ]; then
  exit 0
fi

PY="$APP_ROOT/.venv/bin/python"
[ -x "$PY" ] || PY="python3"

OUTPUT="$("$PY" "$APP_ROOT/scripts/recheck_3d.py" --target "$TARGET" --out-dir "$OUT_DIR" 2>&1)"
RC=$?

case "$RC" in
  0)
    log "[READY] 目标日 $TARGET 复核完成 → $OUT_DIR/recheck_3d_${TARGET}.md"
    printf '%s\n' "$OUTPUT" >>"$LOG"
    date '+%Y-%m-%d %H:%M:%S' >"$SENTINEL"
    ;;
  2)
    log "[WAIT] 目标日 $TARGET 数据未齐：$(printf '%s' "$OUTPUT" | head -1)"
    ;;
  *)
    log "[ERR] 目标日 $TARGET 运行异常（exit=$RC）：$(printf '%s' "$OUTPUT" | tail -5 | tr '\n' ' ')"
    ;;
esac

exit 0
