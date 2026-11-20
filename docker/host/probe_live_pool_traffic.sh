#!/usr/bin/env bash
# 复核：线上到底有没有真的走「读公共池」这条路——进程内计数器 + 访问日志 + API 日志。
set -uo pipefail
cd /root/daily_stock_analysis

echo "=== 进程内计数（有没有真的读池）==="
.venv/bin/python - <<'PY'
from src.services import stock_pool
from src.services import kline_service

print("pooled_quote_stats:", stock_pool.pooled_quote_stats())
print("进程内行情缓存条目:", len(getattr(kline_service, "_realtime_cache", {}) or {}))
PY

echo
echo "=== API 日志（今天/最新）里 pool / realtime 关键字 ==="
LOG=$(ls -1t logs/api_server_*.log 2>/dev/null | head -1)
echo "log=$LOG"
if [ -n "${LOG:-}" ] && [ -r "$LOG" ]; then
    echo "总行数: $(wc -l < "$LOG")"
    echo "-- 池优先读取失败（warning）最近 10 条 --"
    grep -F '[pool]' "$LOG" | tail -10 || echo "(无)"
    echo "-- Realtime 相关最近 10 条 --"
    grep -iE 'realtime' "$LOG" | tail -10 || echo "(无)"
else
    echo "(没有可读的 API 日志)"
fi

echo
echo "=== nginx access：最近 20000 条里 API 路径分布 ==="
if [ -r /var/log/nginx/access.log ]; then
    tail -n 20000 /var/log/nginx/access.log | awk '{print $7}' | cut -d'?' -f1 \
        | grep '^/api/v1/' | sort | uniq -c | sort -rn | head -15
    echo "-- 含 stocks/ 或 realtime 的最近 8 条 --"
    grep -E ' /api/v1/(stocks|realtime)' /var/log/nginx/access.log | tail -8
else
    echo "(读不到 access.log)"
fi

echo "=== done ==="
