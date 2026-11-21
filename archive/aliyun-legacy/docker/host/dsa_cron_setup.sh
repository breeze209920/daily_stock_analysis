set -e
crontab -l 2>/dev/null > /tmp/dsa_ct || true
if grep -q 'daily_forecast_review.py' /tmp/dsa_ct; then
  echo '已存在，跳过'
else
  echo '0 19 * * 1-5 cd /root/daily_stock_analysis && /root/daily_stock_analysis/.venv/bin/python scripts/daily_forecast_review.py --days 30 >> /var/log/dsa_forecast_review.log 2>&1' >> /tmp/dsa_ct
  crontab /tmp/dsa_ct
  echo '已追加'
fi
crontab -l | grep -n 'daily_forecast_review' || true
