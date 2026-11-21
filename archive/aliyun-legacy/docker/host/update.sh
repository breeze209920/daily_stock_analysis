#!/bin/bash
set -e

# ============================================
# 悦品商城 - 更新部署脚本
# 用于代码更新后的重新部署（保留数据）
# ============================================

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE}  悦品商城 - 更新部署${NC}"
echo -e "${BLUE}========================================${NC}"

# 检查是否在 git 仓库中
if [ ! -d ".git" ]; then
    echo -e "${YELLOW}警告: 当前目录不是 git 仓库${NC}"
    echo "请确保代码已更新后再运行此脚本"
    read -p "是否继续? (y/N): " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        exit 1
    fi
fi

# 可选：拉取最新代码
read -p "是否拉取最新代码? (y/N): " -n 1 -r
echo
if [[ $REPLY =~ ^[Yy]$ ]]; then
    echo -e "${BLUE}拉取最新代码...${NC}"
    git pull
    echo -e "${GREEN}✅ 代码已更新${NC}"
fi

# 执行备份
echo -e "${BLUE}[1/4] 执行数据备份...${NC}"
if [ -f "./backup.sh" ]; then
    bash ./backup.sh
else
    echo -e "${YELLOW}⚠️ 备份脚本不存在，跳过备份${NC}"
fi

# 停止服务
echo -e "${BLUE}[2/4] 停止当前服务...${NC}"
docker-compose down

# 构建前端
echo -e "${BLUE}[3/4] 重新构建前端...${NC}"
cd admin
if [ ! -d "node_modules" ]; then
    npm install
fi
npm run build
cd ..

# 重新构建并启动容器
echo -e "${BLUE}[4/4] 重新构建并启动服务...${NC}"
docker-compose build --no-cache
docker-compose up -d

# 等待服务启动
echo -e "${YELLOW}等待服务启动...${NC}"
sleep 5

# 检查服务状态
MAX_RETRIES=10
RETRY_COUNT=0
while [ $RETRY_COUNT -lt $MAX_RETRIES ]; do
    if curl -sf http://localhost:7890/api/health > /dev/null 2>&1; then
        echo -e "${GREEN}✅ 服务更新成功！${NC}"
        break
    fi
    RETRY_COUNT=$((RETRY_COUNT + 1))
    if [ $RETRY_COUNT -eq $MAX_RETRIES ]; then
        echo -e "${RED}❌ 服务启动失败${NC}"
        echo "请检查日志: docker-compose logs server"
        exit 1
    fi
    echo "等待服务启动... ($RETRY_COUNT/$MAX_RETRIES)"
    sleep 3
done

echo -e "${GREEN}========================================${NC}"
echo -e "${GREEN}  更新完成！${NC}"
echo -e "${GREEN}========================================${NC}"
echo -e "前端管理后台: ${GREEN}http://localhost/shop/admin/${NC}"
echo -e "后端 API:     ${GREEN}http://localhost:7890/api/${NC}"