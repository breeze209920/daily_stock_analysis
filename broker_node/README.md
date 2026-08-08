# THS Broker Node（同花顺交易节点）

Windows 节点服务，基于 `easytrader` 对同花顺桌面客户端做 UI 自动化，向主系统提供**真实账户数据**与**真实买卖委托**能力。

## 架构

```
Mac 主系统 (ThsBrokerService)
   │  HTTP + Basic/Token 鉴权
   ▼
Windows 节点 (ths_node_server.py, FastAPI :8001)
   │  pywinauto UI 自动化
   ▼
同花顺交易中心 / 网上交易系统（已手动登录，保持在线）
```

## 部署步骤（Windows）

1. 安装同花顺交易客户端并**手动登录一次**，保持客户端在线。
2. 安装依赖：`pip install fastapi uvicorn easytrader pydantic`
3. 确认客户端 exe 路径：启动服务后访问 `GET /api/node/detect` 自动扫描常见安装目录（如 `C:\ths\xiadan.exe`）。
4. 启动（务必修改默认密码/Token）：

   ```bat
   set THS_CLIENT_TYPE=universal
   set THS_CLIENT_EXE=C:\同花顺\xiadan.exe
   set THS_NODE_USER=broker
   set THS_NODE_PASS=change-me
   set THS_NODE_TOKEN=change-me-token
   uvicorn ths_node_server:app --host 0.0.0.0 --port 8001
   ```

5. 主系统侧配置 `.env`：

   ```
   THS_BROKER_NODE_URL=http://<Windows机器IP>:8001
   THS_BROKER_NODE_USER=broker
   THS_BROKER_NODE_PASS=change-me
   THS_BROKER_NODE_TOKEN=change-me-token
   ```

## 关键说明

- easytrader 按**进程路径**连接客户端（`connect(exe_path=...)`），窗口标题字符串无法直接连接；用 `/api/node/detect` 确认真实路径。
- `THS_CLIENT_TYPE`：`ths`（券商定制网上交易系统）或 `universal`（通用同花顺交易中心，对应 `xiadan.exe`）。
- `/api/node/status` 会做一次真实资金读取，节点不可用时主系统 `login/sync` 直接失败，**不再返回 mock 数据**。
- 交易接口全部是真实委托，请先在小额账户验证；券商可能检测 UI 自动化，存在账号风控风险。

## 节点接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/node/ping` | 存活检查 |
| GET | `/api/node/status` | 连接状态 + 真实资金读取校验 |
| GET | `/api/node/detect` | 扫描客户端 exe 候选路径 |
| GET | `/api/node/account` | 资金状况 |
| GET | `/api/node/positions` | 持仓 |
| GET | `/api/node/entrusts` | 当日委托 |
| GET | `/api/node/trades` | 当日成交 |
| POST | `/api/node/buy` | 限价买入 `{security, price, amount}` |
| POST | `/api/node/sell` | 限价卖出 |
| POST | `/api/node/cancel` | 按委托编号撤单 `{entrust_no}` |
| POST | `/api/node/cancel_all` | 全部撤单 |

## 主系统 API（挂载于 `/api/v1/broker/ths`）

`POST /login`、`GET /account`、`GET /positions`、`GET /orders`、`GET /trades`、`POST /buy`、`POST /sell`、`POST /cancel`、`POST /cancel-all`、`POST /sync`
