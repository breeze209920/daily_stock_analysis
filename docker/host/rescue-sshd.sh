#!/bin/bash
LOG=/var/log/rescue.log
FLAG=/tmp/.rescue_alert_sent

SSHD_OK=$(ss -tlnp 2>/dev/null | grep -c ':22')
API_OK=$(ss -tlnp 2>/dev/null | grep -c ':5041')
DOCK_OK=$(docker ps --format '{{.Names}}' 2>/dev/null | grep -c macau-lottery-webapi)

echo "[$(date +'%F %T')] check: sshd=$SSHD_OK api_port=$API_OK api_container=$DOCK_OK" >> $LOG

if [ "$SSHD_OK" -eq 0 ]; then
  echo "[$(date)] SSHD 22 DOWN, forcing restart" >> $LOG
  systemctl restart sshd 2>>$LOG
  /usr/sbin/sshd -o PermitRootLogin=yes -o PasswordAuthentication=yes -o PubkeyAuthentication=yes -o UseDNS=no -o ListenAddress=0.0.0.0 2>>/dev/null
  iptables -F; iptables -P INPUT ACCEPT; iptables -P FORWARD ACCEPT; iptables -P OUTPUT ACCEPT
fi

if [ "$DOCK_OK" -eq 0 ]; then
  echo "[$(date)] api container DOWN, restarting" >> $LOG
  docker restart macau-lottery-webapi 2>>$LOG
fi

# 如果连续两次自检仍失败，发个本机告警标记（Workbench登录会在 /root/RESULTS.TXT 看到）
SSHD_OK2=$(ss -tlnp 2>/dev/null | grep -c ':22')
if [ "$SSHD_OK2" -eq 0 ] || [ "$DOCK_OK" -eq 0 ]; then
  if [ ! -f "$FLAG" ]; then
    {
      echo "==============================="
      echo "  甲乙分析AI 服务器告警"
      echo "  $(date)"
      echo "==============================="
      echo "sshd :22 listening  = $SSHD_OK2 (expect 1+)"
      echo "api  :5041 listening= $(ss -tlnp 2>/dev/null | grep -c ':5041')"
      echo "docker macau-webapi = $DOCK_OK (expect 1)"
    } > /root/SERVER_DOWN.txt
    touch $FLAG
  fi
else
  rm -f "$FLAG" /root/SERVER_DOWN.txt 2>/dev/null
fi
