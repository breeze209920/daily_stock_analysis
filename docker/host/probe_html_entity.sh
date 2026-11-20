#!/usr/bin/env bash
# 复核：线上数据里到底有没有把 HTML 实体（&#x6570; 之类）当正文存/传（用户贴图里出现过）。
set -uo pipefail
cd /root/daily_stock_analysis

echo "=== 池内 payload ==="
.venv/bin/python - <<'PY'
import sqlite3

con = sqlite3.connect("data/weather_pool.db")
for key, payload in con.execute("SELECT key, payload_json FROM weather_snapshots").fetchall():
    hits = payload.count("&#x") + payload.count("&amp;")
    print(f"  {key}: entity_hits={hits}")
PY

echo "=== 各库文件里实体出现次数（grep 计数，二进制也按文本算）==="
for db in data/stock_analysis.db data/market_forecast_ledger.db data/kronos_next_day_ledger.db; do
    [ -f "$db" ] || continue
    printf "  %s: %s\n" "$db" "$(grep -ac '&#x' "$db" 2>/dev/null || echo 0)"
done

echo "=== 天气/预报接口返回（直连函数，绕过鉴权）里搜实体 ==="
PYTHONPATH=/root/daily_stock_analysis .venv/bin/python - <<'PY'
import json

from api.v1.endpoints import weather as ep
from src.services import weather_pool

current, _ = weather_pool.get_snapshot(weather_pool.KEY_CURRENT, ep._compute_market_weather)
forecast, _ = weather_pool.get_snapshot(weather_pool.KEY_FORECAST, ep._compute_forecast)
for name, payload in (("current", current), ("forecast", forecast)):
    text = json.dumps(payload, ensure_ascii=False)
    print(f"  {name}: entity_hits={text.count('&#x')} ｜ 样例={text[:120]}")
PY
echo "=== done ==="
