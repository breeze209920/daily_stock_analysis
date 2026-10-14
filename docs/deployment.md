# 部署链路（stock.jiayiai.vip）

本文只讲**怎么把代码送上线**，不讲业务。整套链路的目标是：改完代码一条命令，后端自动上线、前端按需重建，出问题能自动或一键回滚。

## 一条命令

```bash
export DSA_DEPLOY_PW='<服务器口令>'

python scripts/deploy.py                  # 推后端 +（前端有改动时才）部署前端
python scripts/deploy.py --frontend       # 强制连前端一起部署
python scripts/deploy.py --no-frontend    # 只推后端
python scripts/deploy.py --dry-run        # 只看会做什么，不动任何东西
```

部署前端额外需要 `pip install paramiko`；纯后端推送只用到 git。

## 链路全貌

```
本机仓库  ──git push origin main──▶  服务器裸库 /root/daily_stock_analysis.git
                                        │
                                        │ post-receive 钩子
                                        ▼
                       检出到 /root/daily_stock_analysis
                                        │
                       涉及运行时代码？ ──否──▶ 完成（服务不受影响）
                                        │是
                                        ▼
                       systemctl restart dsa-api.service
                                        │
                       轮询 /api/v1/health ──失败──▶ 回滚上一提交并重启
                                        │通过
                                        ▼
                                    部署完成
```

前端不走 git（构建产物约 18MB，不入库）：

```
apps/dsa-web ──npm run build──▶ 仓库根 static/
                                    │
                                    ▼
                        打包上传 ──▶ 服务器解到 .static_new 并校验
                                    │
                        备份旧 static/ ──▶ 原子替换 ──▶ 域名校验
```

## 后端：push 即上线

`origin` 指向服务器上的裸库 `/root/daily_stock_analysis.git`，它的 `hooks/post-receive` 是版本化的 [`scripts/deploy_hook_post_receive.sh`](../scripts/deploy_hook_post_receive.sh)：

1. `git checkout -f main` 检出到 `/root/daily_stock_analysis`。`data/`、`static/`、`logs/`、`.venv/`、`.env*` 都在 `.gitignore` 里，**不会被碰**。
2. 比对 `old..new` 的变更文件：命中 `main.py`、`api/`、`src/`、`data_provider/`、`bot/`、`agent_config/`、`requirements*.txt` 才重启服务。改 `docs/`、`tests/`、`scripts/`、`apps/` 这类只检出。
3. 重启后轮询 `/api/v1/health`（15 次 × 3 秒）；失败则 `checkout -f <old>` + 再重启，把回滚动作写进日志。

日志：`/var/log/dsa-deploy.log`

```bash
tail -f /var/log/dsa-deploy.log     # 在服务器上
```

> 重启一轮约 1 分钟：其中约 30 秒是旧进程优雅退出，约 24 秒是新进程启动到就绪。

## 前端：构建后上传

```bash
python scripts/deploy_frontend.py                # 构建 + 部署
python scripts/deploy_frontend.py --skip-build   # 用现有 static/ 直接部署
python scripts/deploy_frontend.py --rollback     # 回滚到最近一次备份
```

服务器侧刻意做成「先校验、后替换」：包先解到 `.static_new`，确认 `index.html`、`stocks.index.json` 与首页引用的 `assets/*` 齐备，才把 `static/` 整体换掉。替换前备份到 `/root/dsa_static_backup/`（保留最近 5 份，`--rollback` 取最新一份）。

`static/` 的地址由 `apps/dsa-web/vite.config.ts` 的 `outDir` 决定（仓库根 `static/`），`public/` 下的 `stocks.index.json`、`vite.svg` 会在构建时自动带上。

## 服务器侧关键路径

| 路径 | 作用 |
| --- | --- |
| `/root/daily_stock_analysis` | 应用目录（git 检出目标），服务的工作目录 |
| `/root/daily_stock_analysis.git` | 裸库，`origin` 的真实位置；钩子在这里 |
| `/root/daily_stock_analysis/.venv` | 运行时虚拟环境（不入库，检出不动） |
| `/root/daily_stock_analysis/static` | 前端构建产物（不入库，由前端脚本更新） |
| `/root/dsa_static_backup/` | 前端回滚点 |
| `/var/log/dsa-deploy.log` | 部署日志 |
| `dsa-api.service` | 服务单元；`WorkingDirectory` 即应用目录，`EnvironmentFile=.env` |

## 重活走独立进程（cron），不留在 API 进程内

线上机器是 **2 核 / 3.5G**，任何「全市场」级别的批次放进 API 进程都会把整机拖死（事件循环被饿死 → 全站超时）。因此重活一律交 `crontab` 里的独立进程执行，API 只读结果缓存：

| 任务 | 入口 | 说明 |
| --- | --- | --- |
| 大盘复盘（开盘前综合研判） | `python -m src.services.market_review_service` | 交易日 08:05-09:30 窗口；脚本内 `should_run_now()` 负责交易日判断、窗口判断与当日去重，`--check` 只打印判定 |
| jiayi 综合评分快照 | `refresh_composite_snapshot(force=True)` | 工作日 15:10 / 15:35 / 16:35 / 19:35（**无盘中重算**：收盘前不产出下一交易日预测） |
| 全市场四价 | `python -m src.services.quant.next_day_four_price_all` | 工作日 20:30 |

**为什么大盘复盘要单拎出来**：它会经 `get_market_stats()` 在东财 spot 受限时回退到新浪全市场分页抓取（约 70 页 / 单次约 1 分钟）。2026-10-14 事故即为该回退在 API 进程内并发执行。现在回退本身还有两道保护（见下），且不再在 API 进程里跑。

**注意落库目标**：cron 用的 `market_review_service` 写 `MarketReviewAnalysis` 表，也就是 `GET /api/v1/market-review/latest`（开盘前综合研判面板）读的那张表；`main.py --market-review` 走 core `run_market_review()`，只写 `analysis_history`。两者**不可互换**。

### 数据源回退的熔断与单飞

新浪全市场回退（`ak.stock_zh_a_spot`）失败一次即熔断（`AKSHARE_SINA_SPOT_COOLDOWN_SECONDS`，默认 1800s），且同一时刻只允许一次分页抓取（进程内单飞）。熔断状态落盘到 `data/sina_spot_circuit_breaker.json`，重启后仍记得该源不可用。

### API 服务的内存上限

`dsa-api.service` 设了 `MemoryHigh=2300M` / `MemoryMax=2800M` / `MemorySwapMax=512M`。超限时内核只在本单元的 cgroup 内 OOM-kill，由 `Restart=on-failure` 拉起，**不再把整机拖入换页抖动**。调整前先看：

```bash
systemctl show dsa-api.service -p MemoryCurrent -p MemoryHigh -p MemoryMax -p MemorySwapMax
```

## 排障

**服务起不来**：`systemctl status dsa-api` + `journalctl -u dsa-api -n 100`，再看 `/var/log/dsa-deploy.log` 是否触发了回滚。

**push 卡住或报错**：钩子是在 `receive-pack` 里同步跑的，所以 push 会一直等到部署结束（约 1 分钟）才返回。如果超时，去服务器看日志判断是检出失败还是健康检查超时。

**工作区是否与仓库一致**：

```bash
cd /root/daily_stock_analysis.git
GIT_WORK_TREE=/root/daily_stock_analysis git status --short
```

**手动部署一次**（本地脚本不方便时，在服务器上）：

```bash
cd /root/daily_stock_analysis.git && GIT_WORK_TREE=/root/daily_stock_analysis git checkout -f main
systemctl restart dsa-api.service
```

## 这套链路为什么长这样

几个绕不开的现实约束，改动前先看一眼：

- **本机连不上 `github.com:443`**（确定性阻断），也**没有 SSH 私钥、sshpass、plink**。所以：
  - 本机到服务器靠自写的 paramiko 垫片（`git_shim.py`），通过 `ext::` 协议作为 `origin` 使用；
  - GitHub 只作为第二 remote，且**只能由服务器代推**。
- **git 协议必须裸读**：垫片转发时不能用 `read(n)`（管道上会等读满或 EOF），否则 git 只写几百字节就等回应，直接死锁。垫片里用的是 `os.read` + `Channel.recv` 轮询。
- **服务器私有令牌要有 `workflow` 权限**：仓库含 `.github/workflows/`，用只有 `repo` 权限的 PAT 推送会在**收完整个包之后**才被拒绝（白传一遍）。
- **CRLF/LF 会造成假差异**：从 Windows 上传的文件是 CRLF，仓库里是 LF，`git status` 会报一堆「已修改」。判断真实差异要先归一化行尾再比。
- **不要用 `git filter-branch` 在 Windows 上重写历史**：历史里若有名为 `c:` 的路径（Wine `dosdevices` 符号链接），Windows 无法把它写进索引，只能在 Linux 上做。
- **应用目录是检出目标，不是手工上传目录**：改动请走 git，不要再 `scp` 覆盖文件，否则下次检出会把你的手改抹掉。
