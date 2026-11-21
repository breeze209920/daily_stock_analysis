#!/bin/bash
set -e
echo "[1/5] 解压发布包..."
rm -rf /root/webapi-new && mkdir -p /root/webapi-new
cd /root && unzip -q webapi-overlap-patch.zip -d webapi-new
echo "  解压完成，文件数:" $(ls /root/webapi-new | wc -l)
echo "[2/5] 备份 + 清Data + 拷贝..."
docker exec macau-lottery-webapi bash -c "rm -rf /app/Data 2>/dev/null; true"
docker cp /root/webapi-new/. macau-lottery-webapi:/app/
docker exec macau-lottery-webapi bash -c "rm -rf /app/Data 2>/dev/null; true"
echo "  拷贝完成"
echo "[3/5] 重启容器..."
docker restart macau-lottery-webapi
sleep 12
echo "[4/5] 状态:"
docker ps --filter name=macau-lottery-webapi --format "table {{.Names}}\t{{.Status}}"
echo "[5/5] 日志(最近50行):"
docker logs --tail 50 macau-lottery-webapi 2>&1
echo "=====DONE====="
