#!/bin/bash
# Keep test/build/browser workloads off the production API's CPU budget.
# Managed by cron every minute.
PATS='pytest|vitest|chrome-headless|playwright|vite build|npm run build|npm exec tsc|tsc -b|tsc --build|esbuild'
NICE_ONLY_PATS='pool_analyze_batch'
LAST_CPU=$(( $(nproc) - 1 ))
if [ "$LAST_CPU" -lt 0 ]; then
  LAST_CPU=0
fi

for pat in $PATS; do
  pgrep -f "$pat" 2>/dev/null | while read -r pid; do
    [ "$pid" = "$$" ] && continue
    [ "$pid" = "$PPID" ] && continue
    renice 19 -p "$pid" >/dev/null 2>&1 || true
    ionice -c3 -p "$pid" >/dev/null 2>&1 || true
    if command -v taskset >/dev/null 2>&1; then
      taskset -apc "$LAST_CPU" "$pid" >/dev/null 2>&1 || true
    fi
  done
done

for pat in $NICE_ONLY_PATS; do
  pgrep -f "$pat" 2>/dev/null | while read -r pid; do
    [ "$pid" = "$$" ] && continue
    [ "$pid" = "$PPID" ] && continue
    renice 19 -p "$pid" >/dev/null 2>&1 || true
    ionice -c3 -p "$pid" >/dev/null 2>&1 || true
  done
done
