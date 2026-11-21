# 部署说明（本地运行 + GitHub 托管）

阿里云 ECS 部署链路已停用。当前支持两种运行方式：

- **本地运行**：本机执行分析并启动 API 服务。
- **GitHub 托管**：由 GitHub Actions 托管 runner 执行每日分析，产物作为 workflow artifact 上传。

服务器专用的部署脚本、systemd、nginx、cron 与主机运维资产已归档到 `archive/aliyun-legacy/`，仅作历史参考，不再参与默认流程。

## 1. 本地运行

### 1.1 后端

```bash
pip install -r requirements.txt
cp .env.example .env   # Windows: Copy-Item .env.example .env
python main.py
```

常用参数：

```bash
python main.py --dry-run
python main.py --stocks 600519,hk00700,AAPL
python main.py --market-review
python main.py --schedule
```

启动 API 服务：

```bash
uvicorn server:app --host 127.0.0.1 --port 8000
```

### 1.2 Web 前端（已移除）

`apps/dsa-web` 源码已删除，不再提供前端构建流程。访问 API 根路径会返回 API 引导页，交互式接口文档见 `/docs`。

如需继续使用 Web UI，可将预先构建好的静态产物放入 `static/`，API 会按现有静态托管逻辑提供服务。

### 1.3 本地配置

- LLM 使用 `.env` 的 `LLM_CHANNELS` 配置，推荐 DeepSeek 等非阿里云通道。DashScope 已不再作为默认 provider，不配置对应 key 时不会发起调用。
- `REDIS_HOST` / `MONGO_HOST` 默认指向 `localhost`。本机未启动 Redis/Mongo 时，API 会以降级模式启动；依赖 MongoDB 的自动选股已通过 `SPARROW_AUTO_SCREEN_ENABLED=false`、`MARKET_REVIEW_AUTO_SCREENING_ENABLED=false` 关闭。
- 本地数据默认写入 `data/`，报告默认写入 `reports/`。

## 2. GitHub 托管

每日分析 workflow：`.github/workflows/00-daily-analysis.yml`

- 运行环境：GitHub 托管 runner（`ubuntu-latest`），不依赖任何自有服务器。
- 触发方式：定时任务或手动 `workflow_dispatch`。
- 配置：在仓库 Secrets/Variables 中提供所需的 LLM 与通知配置。
- 产物：分析结果与报告通过 `actions/upload-artifact` 上传，默认保留期由仓库设置决定；GitHub runner 不持久化本地数据库。

## 3. 仓库与远端

- 规范远端：`github`。
- 阿里云 `origin` remote 已移除，避免误推送到已停用的服务器。
- 历史部署资产：`archive/aliyun-legacy/`。
