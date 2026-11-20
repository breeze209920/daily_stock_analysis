cd /root/daily_stock_analysis/logs
echo '== 最近的慢请求（>5s，按耗时倒序 Top 15）=='
grep -a 'api.access' stock_analysis_20261024.log | tail -4000 | sed -E 's/.*path=([^ ]+) status=([0-9]+) duration_ms=([0-9.]+).*/\3 \2 \1/' | awk '$1 > 5000' | sort -rn | head -15
echo
echo '== 按路径统计（tail 4000 条）=='
grep -a 'api.access' stock_analysis_20261024.log | tail -4000 | sed -E 's/.*path=([^ ]+) status=([0-9]+) duration_ms=([0-9.]+).*/\3 \1/' | awk '{n[$2]++; s[$2]+=$1; if($1>m[$2]) m[$2]=$1} END {for (p in n) printf "%6d次 avg=%6.0fms max=%7.0fms  %s\n", n[p], s[p]/n[p], m[p], p}' | sort -k3 -rn | head -20
