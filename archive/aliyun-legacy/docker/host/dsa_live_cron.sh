set -e
crontab -l 2>/dev/null > /tmp/dsa_ct2 || true
if grep -q 'audit_next_day_live.py --watch --minutes 116' /tmp/dsa_ct2 && grep -q '32 9' /tmp/dsa_ct2; then echo '已存在，跳过'; else echo '32 9 * * 1-5 cd /root/daily_stock_analysis && /root/daily_stock_analysis/.venv/bin/python scripts/audit_next_day_live.py --watch --minutes 116 --interval 60 >> /var/log/dsa_live_monitor.log 2>&1' >> /tmp/dsa_ct2; crontab /tmp/dsa_ct2; echo '已追加：32 9 * * 1-5 cd /root/'; fi
if grep -q 'audit_next_day_live.py --watch --minutes 116' /tmp/dsa_ct2 && grep -q '2 13' /tmp/dsa_ct2; then echo '已存在，跳过'; else echo '2 13 * * 1-5 cd /root/daily_stock_analysis && /root/daily_stock_analysis/.venv/bin/python scripts/audit_next_day_live.py --watch --minutes 116 --interval 60 >> /var/log/dsa_live_monitor.log 2>&1' >> /tmp/dsa_ct2; crontab /tmp/dsa_ct2; echo '已追加：2 13 * * 1-5 cd /root/'; fi
crontab -l | grep -c audit_next_day_live
