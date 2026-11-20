#!/bin/bash
# ============================================================
#  JiaYi / MacauLottery Server Rescue Daemon v2
#  ???Docker ?? + 9 ????? + dsa-api???+???
#  ???cron ??? + @reboot????? bash /root/rescue.sh
# ============================================================
set -u
umask 027
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:$PATH
TZ=Asia/Shanghai; export TZ

LOG=/var/log/rescue.log
mkdir -p /var/log
touch "$LOG" 2>/dev/null || LOG=/tmp/rescue.log

log(){ printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOG"; }

# ---- 1. Docker daemon ?? ----
if ! systemctl is-active --quiet docker; then
  log "[docker] not active -> start"
  systemctl start docker 2>/dev/null
  sleep 6
  if systemctl is-active --quiet docker; then log "[docker] started OK"; else log "[docker] start FAIL"; fi
fi

# ---- 2. ????????????????----
CONTAINERS=(
  macau-lottery-webapi
  macau-lottery-redis
  stock-redis
  dsa-mongo
  aliyun-gateway-gateway-1
  aliyun-gateway-super-portal-1
  aliyun-gateway-jiayi-official-1
  aliyun-gateway-hub-admin-ui-1
  aliyun-gateway-hub-controller-1
)
for c in "${CONTAINERS[@]}"; do
  st=$(docker inspect -f '{{.State.Status}}' "$c" 2>/dev/null || echo missing)
  if [ "$st" != "running" ]; then
    log "[container] $c status=$st -> restart"
    docker restart "$c" >/dev/null 2>&1 || docker start "$c" >/dev/null 2>&1 || log "[container] $c restart FAIL"
  fi
done

# ---- 3. dsa-api ????????+?? ----
DSA_OK=0
HEALTH_HTTP=$(curl -sS -m 6 -o /dev/null -w "%{http_code}" http://127.0.0.1:8000/health 2>/dev/null || echo 000)
if [ "$HEALTH_HTTP" = "200" ]; then
  DSA_OK=1
else
  # health ???????? dsa ???????
  pids=$(ps -eo pid=,args= | awk '/daily_stock_analysis\/.venv\/bin\/python.*main.py --serve/ {print $1}')
  if [ -n "$pids" ]; then
    log "[dsa-api] health=$HEALTH_HTTP, ????=$pids -> kill -9"
    for p in $pids; do kill -9 $p 2>/dev/null; done
    for port in 8000 50052 50053 50054 50056; do
      ps=$(ss -tlnp sport = :$port 2>/dev/null | grep -oE "pid=[0-9]+" | grep -oE "[0-9]+" | sort -u)
      for p in $ps; do kill -9 $p 2>/dev/null; done
    done
    sleep 2
  fi
  # ?? systemd dsa-api
  systemctl reset-failed dsa-api 2>/dev/null
  systemctl start dsa-api 2>/dev/null
  # ?? 30s ????
  for i in 1 2 3 4 5 6 7 8; do
    sleep 4
    h=$(curl -sS -m 3 -o /dev/null -w "%{http_code}" http://127.0.0.1:8000/health 2>/dev/null || echo 000)
    if [ "$h" = "200" ]; then DSA_OK=1; break; fi
  done
  if [ $DSA_OK -eq 1 ]; then
    log "[dsa-api] restart OK (health=200 after ${i}x4s)"
  else
    log "[dsa-api] restart FAIL after 32s, health=$h"
  fi
fi

# ---- 4. CCGoin /api/vote/proxy/recent ???????????????----
REC=$(curl -sS -m 15 "http://127.0.0.1:5041/api/vote/proxy/recent?limit=3&_t=$(date +%s)" 2>/dev/null | wc -c)
if [ "${REC:-0}" -lt 50 ]; then
  log "[ccgoin] /api/vote/proxy/recent size=${REC}B < 50; retry warm-up"
  for i in 1 2; do
    curl -sS -m 20 "http://127.0.0.1:5041/api/vote/proxy/recent?limit=20&_t=$(date +%s)$RANDOM" >/dev/null 2>&1
    sleep 3
  done
fi

log "[tick] dsa=$DSA_OK health=$HEALTH_HTTP recentB=${REC:-0}"
exit 0