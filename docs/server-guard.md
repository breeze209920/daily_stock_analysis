# API 服务进程守护

`scripts/run_server_guard.py` 用于长期运行本地/内网 API 服务：`server.py` 异常退出、僵死或健康检查连续失败时自动拉起，避免服务静默消失。

## 启动

```bash
python scripts/run_server_guard.py
```

典型部署（把守护本身放到后台/计划任务里）：

```bash
# Linux / macOS
nohup python scripts/run_server_guard.py >> logs/server_guard.log 2>&1 &
```

```powershell
# Windows（后台）
Start-Process -WindowStyle Hidden .venv\Scripts\python.exe -ArgumentList "scripts\run_server_guard.py" -RedirectStandardOutput logs\server_guard.log -RedirectStandardError logs\server_guard.err.log
```

守护进程会以仓库根目录为工作目录、用当前解释器启动 `server.py`，并继承环境变量（`API_HOST` / `API_PORT`、`DSA_*` 等）与标准输出，因此原有日志重定向继续有效。

## 开机自启（Windows）

守护脚本自带安装器，三种方式按环境选择：

```powershell
# 1) 计划任务：当前用户登录后自启（普通用户即可，推荐）
python scripts/install_server_guard_task.py

# 2) 计划任务：开机自启（SYSTEM 账户，需管理员 PowerShell）
python scripts/install_server_guard_task.py --onstart

# 3) 「启动」文件夹：无法创建计划任务（Access denied）时的兜底，登录后自启
python scripts/install_server_guard_task.py --startup-folder

# 卸载（与安装方式对应）
python scripts/install_server_guard_task.py --uninstall
python scripts/install_server_guard_task.py --startup-folder --uninstall

# 只预览将执行的 PowerShell / 写入内容
python scripts/install_server_guard_task.py --dry-run
```

- 任务名默认 `DSA-Server-Guard`，可用 `--task-name` 或 `DSA_GUARD_TASK_NAME` 覆盖；
- 安装器用**当前解释器**执行守护，避免写死虚拟环境路径；
- 计划任务动作：`<python> scripts/run_server_guard.py`，工作目录为仓库根目录；
- 守护与子进程日志统一写入 `logs/server_guard.log`（`SERVER_GUARD_LOG_FILE` 可改）；
- 已注册任务可用 `schtasks /Query /TN DSA-Server-Guard /V /FO LIST` 查看，`schtasks /Run /TN DSA-Server-Guard` 立即触发一次。

## 行为

| 场景 | 处理 |
| --- | --- |
| 启动前端口已被占用 | 直接退出（code 3）并提示先停止旧实例，避免子进程反复崩溃 |
| 子进程非 0 / 0 退出 | 按指数退避重启（默认 3s 起，上限 60s） |
| 稳定运行 ≥ `STABLE_RESET_S` | 退避时间重置回初始值 |
| 启动宽限期内 | 不探测健康（默认 120s，覆盖初始化与分析流水线启动） |
| `/api/v1/health` 连续失败 | 判定僵死，终止子进程后重启（默认连续 3 次，间隔 30s） |
| 窗口期内重启过多 | 默认 600s 内超过 20 次直接退出并打印原因，避免崩溃循环 |
| `Ctrl+C` / `SIGTERM` | 转发给子进程，等待优雅退出后再结束守护 |

健康检查地址可用 `SERVER_GUARD_HEALTH_PATH` 调整；探测主机取 `API_HOST`（`0.0.0.0` / `::` 时自动改用 `127.0.0.1`），端口取 `API_PORT`（默认 8000）。

## 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `SERVER_GUARD_ENTRY` | `server.py` | 被守护的入口（相对仓库根目录或绝对路径） |
| `SERVER_GUARD_RESTART_DELAY` | `3` | 首次重启等待秒数 |
| `SERVER_GUARD_MAX_DELAY` | `60` | 退避上限秒数 |
| `SERVER_GUARD_MAX_RESTARTS` | `20` | 窗口期内最大重启次数 |
| `SERVER_GUARD_WINDOW_S` | `600` | 重启计数窗口 |
| `SERVER_GUARD_STABLE_RESET_S` | `180` | 运行多久视为稳定并重置退避 |
| `SERVER_GUARD_STARTUP_GRACE` | `120` | 启动后多久开始健康探测 |
| `SERVER_GUARD_HEALTH_INTERVAL` | `30` | 健康探测间隔 |
| `SERVER_GUARD_HEALTH_TIMEOUT` | `5` | 单次探测超时 |
| `SERVER_GUARD_HEALTH_FAILS` | `3` | 连续失败多少次判定僵死 |
| `SERVER_GUARD_HEALTH_PATH` | `/api/v1/health` | 健康检查路径 |
| `SERVER_GUARD_LOG_FILE` | `logs/server_guard.log` | 守护与子进程日志（置空关闭文件日志） |
| `SERVER_GUARD_LOG_MAX_BYTES` | `20971520`（20MB） | 日志单文件上限，超过后轮转（置 0 关闭轮转） |
| `SERVER_GUARD_LOG_BACKUPS` | `3` | 轮转保留的历史备份个数（`server_guard.log.1..N`） |

## 日志轮转

`logs/server_guard.log` 同时承接守护自身日志与子进程 stdout/stderr（子进程以追加模式
持有同一文件句柄，Windows 下无法 rename），因此轮转采用 **复制备份 + 原地截断**
（与 logrotate `copytruncate` 同思路）：

1. 守护主循环每 30s 检查一次文件大小，启动时也会立即检查一次；
2. 超过 `SERVER_GUARD_LOG_MAX_BYTES` 时，把历史备份顺次后移（`.1 → .2 → …`，最旧丢弃），
   复制当前文件为 `.1`，再把当前文件截断为 0；
3. 守护与子进程都以 `O_APPEND` 写入，截断后的下一次写入自动落到新文件开头，**无需重启子进程**。

轮转瞬间（复制与截断之间）的极少量日志行可能重复或丢失，属该方案固有代价；
需要完整逐行日志时请使用应用自身的按日轮转文件 `logs/api_server_YYYYMMDD.log`。

## 注意

- 守护只负责「进程活着」，不替代业务级监控；接口 5xx 但进程正常时不会重启。
- 若需要热重载，仍需自行设置 `SERVER_RELOAD=1`；守护与 reload 同时开启会造成双层重启，不建议。
- 同一端口只能有一个实例；切换守护方式前先停掉旧进程，否则子进程会因端口占用反复退出并触发退避/上限保护。
