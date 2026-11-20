#!/bin/bash
cd /root/daily_stock_analysis || exit 1
.venv/bin/python scripts/pool_report_warmup.py --gaps-only --limit 0 --workers 5 --sleep 0
rc=$?
logger -t dsa-pool-backfill "backfill finished rc=$rc"
systemctl start dsa-pool-report.timer
exit $rc
