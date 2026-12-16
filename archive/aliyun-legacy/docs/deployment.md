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
python scripts/deploy_frontend.py                    # 构建 + 部署
python scripts/deploy_frontend.py --skip-build       # 复用现有 static-stage/ 直接部署
python scripts/deploy_frontend.py --check-only       # 只做保新核对，不连服务器、不改动
python scripts/deploy_frontend.py --force            # 确认覆盖服务器侧更新检查
python scripts/deploy_frontend.py --rollback         # 回滚到最近一次备份
```

部署前会先做「保新核对」：`static-stage/index.html` 的构建时间必须不早于 `apps/dsa-web` 源码最新 mtime（`__tests__`、`node_modules`、`dist` 不计入），并校验首页入口 chunk 存在。构建过期会直接拒绝——2026-10-26 就是 `--skip-build` 复用旧 `static-stage/` 把旧包推上了线。确认要发布旧构建时才加 `--force`。

服务器侧刻意做成「先校验、后替换」：包先解到 `.static_new`，确认 `index.html`、`stocks.index.json` 与首页引用的 `assets/*` 齐备，才把 `static/` 整体换掉。替换前备份到 `/root/dsa_static_backup/`（`DSA_KEEP_BACKUPS` 默认 0，即不留历史备份；`--rollback` 需要先把它调到 ≥1）。

构建产物目录由 `apps/dsa-web/vite.config.ts` 的 `outDir` 决定（仓库根 `static-stage/`），`public/` 下的 `stocks.index.json`、`vite.svg` 会在构建时自动带上。

## 部署快照刷新（防回退）

`data/deploy_snapshot/` 是 `scripts/check_pool_ledgers.py --auto-heal`（cron 每 30 分钟）的恢复源。它一旦落后，自愈就等于把线上代码整块回退到快照那天，而且回退后功能标记齐全、巡检显示 `missing=0`，问题完全隐形（2026-10-26 已确认 `src/services/pool_analysis_cache.py` 因此回退到 10-17 版本）。

```bash
python scripts/check_pool_ledgers.py --refresh-snapshot   # 把当前线上文件刷成快照并重算 MANIFEST
```

`scripts/deploy_workspace.py` 在部署成功并通过公网校验后会自动执行一次；刷新失败只告警，不阻断已经完成的部署，但需要人工补跑，否则下一次 auto-heal 仍可能回退。

## 服务器侧关键路径

| 路径 | 作用 |
| --- | --- |
| `/root/daily_stock_analysis` | 应用目录（git 检出目标），服务的工作目录 |
| `/root/daily_stock_analysis.git` | 裸库，`origin` 的真实位置；钩子在这里 |
| `/root/daily_stock_analysis/.venv` | 运行时虚拟环境（不入库，检出不动） |
| `/root/daily_stock_analysis/static` | 前端构建产物（不入库，由前端脚本更新） |
| `/root/dsa_static_backup/` | 前端回滚点（默认 `DSA_KEEP_BACKUPS=0` 不保留；调大后才会生成） |
| `/var/log/dsa-deploy.log` | 部署日志 |
| `dsa-api.service` | 服务单元；`WorkingDirectory` 即应用目录，`EnvironmentFile=.env` |

### 换服务器时的主机侧资产

代码与 systemd 单元都在仓库里，直接检出 + `cp docker/systemd/*` 即可；但主机上还有一批**不在应用目录**的资产，已按类型收进仓库，迁移时一并带过去：

| 仓库路径 | 线上来源 | 用途 |
| --- | --- | --- |
| `docker/nginx/nginx.conf`、`docker/nginx/conf.d/{jiayiai,stock}.conf` | `/etc/nginx/` | 实际生效的反代与站点配置（`docker/nginx-reverse-proxy.conf` 只是通用模板，不是线上配置） |
| `docker/cron/dsa.crontab` | `crontab -l` | 全部 DSA 定时任务（重活、盘中监控、台账、静态守护） |
| `docker/host/cron.d/stock-log-clean`、`docker/host/logrotate/dsa-stock` | `/etc/cron.d/`、`/etc/logrotate.d/` | 日志保留与轮转 |
| `docker/host/*.sh`、`docker/host/*.py` | `/root/*.sh`、`/root/*.py` | 主机侧运维脚本（`quote_api.py`、`youzi_scraper.py`、静态发布/守护、低优先级守护、救援脚本等），安装时 `cp` 回 `/root/` 并恢复可执行位 |
| `local/server-secrets/`（gitignore，不入库） | `.env`、`/etc/letsencrypt/` | 真实密钥与 TLS 证书，仅用于本地留存/迁移，禁止提交 |

`.env` 实际值不在仓库中，迁移前需单独备份；`local/` 已被 `.gitignore` 覆盖。

## 重活走独立进程（cron），不留在 API 进程内

线上机器是 **2 核 / 3.5G**，任何「全市场」级别的批次放进 API 进程都会把整机拖死（事件循环被饿死 → 全站超时）。因此重活一律交 `crontab` 里的独立进程执行，API 只读结果缓存：

| 任务 | 入口 | 说明 |
| --- | --- | --- |
| 大盘复盘（开盘前综合研判） | `python -m src.services.market_review_service --session pre_open` | 交易日 08:05-09:30 窗口；脚本内 `should_run_now()` 负责交易日判断、窗口判断与同时点去重，`--check` 打印判定/session/timing |
| 大盘复盘（收盘后升级覆盖） | `python -m src.services.market_review_service --session post_close` | 交易日 15:05-16:30 窗口（或窗口后补跑）；用完整收盘数据升级覆盖同日盘前记录，同优先级幂等去重 |
| jiayi 综合评分快照 | `refresh_composite_snapshot(force=True)` | 工作日 15:10 / 15:35 / 16:35 / 19:35（**无盘中重算**：收盘前不产出下一交易日预测） |
| 全市场四价 | `python -m src.services.quant.next_day_four_price_all` | 工作日 23:30（`dsa-fourprice-build.timer`，80% 配额，约 05:00 收尾） |
| 全市场台账留存 | `python -m src.services.kronos.next_day_ledger market` | 工作日 21:30（`dsa-ledger-market.timer`，5397 只逐只跑，40% 配额约 80 分钟） |

**夜间重活为什么要错峰**：四价全量构建是 5380 只 Kronos 推理，实测约 4.5 核·小时——40% 配额下要跑 **11.2 小时**（20:30 起，次日 07:41 才产出）。2026-11-12 实测它整夜和 21:30 台账留存、21:51 验收、中控台首屏抢同一颗核，晚间 `engine-signals` / `pool/analysis/list` 被拖到 7~35s。现改为 `23:30` 起跑 + `CPUQuota=80%`（夜间无人在线），约 05:00 收尾，仍早于 07:30 池增量与开盘；内存同时从 `MemoryHigh=1500M/MemoryMax=2000M` 收到 `1000M/1400M`，不再把 API 挤进 swap。

**台账留存为什么不能再靠超时收尾**：`dsa-ledger-market` 原 `TimeoutStartSec=3600`，而 5397 只逐只跑一轮约 80 分钟，于是每天 21:30 起跑、22:30 被 SIGTERM 干掉（`Result=timeout`）。2026-11-12 目标日只写进 3448 行，前一日是 4709 行，池验收样本因此长期贴着 3000 下限。现已放宽到 `TimeoutStartSec=7200`，并补 `MemoryHigh=1200M/MemoryMax=1600M`；该任务可重入（已存在的 `(code, target)` 直接跳过），重跑不会写重复行。

**为什么大盘复盘要单拎出来**：它会经 `get_market_stats()` 在东财 spot 受限时回退到新浪全市场分页抓取（约 70 页 / 单次约 1 分钟）。2026-10-14 事故即为该回退在 API 进程内并发执行。现在回退本身还有两道保护（见下），且不再在 API 进程里跑。

### systemd 单元与线上 drop-in

`docker/systemd/` 现在覆盖线上全部单元：**15 个 service**（`dsa-api`、`dsa-acceptance`、`dsa-agent-data-sync`、`dsa-fourprice-build`、`dsa-ledger-backtest`、`dsa-ledger-market`、`dsa-pool-backfill`、`dsa-pool-day`、`dsa-pool-full-cycle`、`dsa-pool-incremental`、`dsa-pool-night`、`dsa-pool-report`、`dsa-pool-warm`、`dsa-sim-prewarm`、`dsa-warehouse-refresh`）与 **12 个 timer**（`dsa-api`、`dsa-pool-backfill`、`dsa-agent-data-sync` 无 timer，分别由部署脚本、人工触发、API 进程内调度驱动）。安装时把需要的文件 `cp` 到 `/etc/systemd/system/` 后执行 `systemctl daemon-reload`。

**线上 drop-in 已合并进正文，仓库 unit 即单一真源**（2026-11-17）：此前 `/etc/systemd/system/dsa-*.d/*.conf` 会静默覆盖正文，`dsa-pool-report` 一度叠加 25% / 75% / 8% 三档配额、只有最后一档生效；此外 `/etc/systemd/system.control/<unit>.d/*.conf` 还留着 `systemctl set-property` 写入的覆盖层（优先级低于 `/etc/*.d`、高于 unit 正文，移除 `/etc` drop-in 后会重新生效）。现 15 份 `/etc` drop-in 与 6 份 `system.control` 覆盖已分别备份到 `/root/systemd-backup/dropins-20261117/`、`/root/systemd-backup/system.control-20261117/` 后移除，生效值直接写在 unit 正文里（例如 `dsa-pool-report` 为每段 300s 预算、单 worker、每轮 4 只、`CPUQuota=8%`）。按仓库 `cp` 到 `/etc/systemd/system/` + `daemon-reload` 即等价线上现状，不再需要额外 drop-in；核对实际行为可用 `systemctl cat <unit>`（确认无附加片段）与 `systemctl show -p ExecStart,CPUQuotaPerSecUSec,MemoryMax,DropInPaths <unit>`。

**注意落库目标**：cron 用的 `market_review_service` 写 `MarketReviewAnalysis` 表，也就是 `GET /api/v1/market-review/latest`（开盘前综合研判面板）读的那张表；`main.py --market-review` 走 core `run_market_review()`，只写 `analysis_history`。两者**不可互换**。

### Agent 节点也可以移出 API 进程

API 进程默认会在 lifespan 后台启动 5 个 Agent 节点（`ListenerNode` / `DataSyncNode` / `InferenceNode` / `BacktestNode` / `MCPNode`）。其中 DataSync 的 `EventClusteringTask`（cron `*/30`）会随新闻采集跑 LLM 批量聚类——**LLM 欠费时一轮 100 条 × 4 模型 × 3 重试全部走失败路径，失败日志的脱敏正则与 traceback 同步跑在事件循环线程上，实测把 `/health` 冻结 13~24s**。

把这类节点挪出 API 进程：

```bash
# 1) API 侧不再启动 DataSync（可写多类名，逗号分隔；留空=全部在 API 进程内）
echo 'DSA_DISABLED_AGENT_NODES=DataSyncNode' >> /root/daily_stock_analysis/.env

# 2) 独立常驻 DataSync 服务（等价 RPC 端口 50054，两边不能同时监听）
cp /root/daily_stock_analysis/docker/systemd/dsa-agent-data-sync.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now dsa-agent-data-sync
systemctl restart dsa-api.service
```

独立进程靠 Redis 心跳被 `broadcast_by_type` 发现，RPC 调用方无需改配置。事件聚类自身还有一道熔断：连续 `EVENT_CLUSTERING_FAIL_MAX_CONSECUTIVE`（默认 5）条失败即中止本轮，并进入 `EVENT_CLUSTERING_FAIL_COOLDOWN_S`（默认 1800s）冷却期。

### 验收闭环与跟随预热也走独立 unit

这两类任务都会在 API 进程内触发批量重活，2 核机器上会直接和接口抢 CPU：

- **模块自动验收闭环**（`src/services/acceptance`）：`market_ledger` 的「回填实际四价」是 DuckDB 全市场扫描。进程内调度默认每 10 分钟一轮，实测从服务启动起就持续占满一个核，`/api/v1/acceptance/status` 被拖到 1.2~2.1s。
- **跟随候选预热**（`sim-follow-candidate-prewarm` 线程）：批量 Kronos 推理，单轮约 24~46s，交易时段每 10 分钟一次。

```bash
# 1) API 侧关掉进程内调度（审计查询不受影响；总开关也会禁用 API 手动触发，独立脚本仍可执行）
echo 'ACCEPTANCE_ENABLED=false' >> /root/daily_stock_analysis/.env
echo 'SIM_FOLLOW_PREWARM_ENABLED=false' >> /root/daily_stock_analysis/.env

# 2) 安装独立 unit（验收每天 21:50；跟随预热交易日 09-15 点每 15 分钟）
cp /root/daily_stock_analysis/docker/systemd/dsa-acceptance.{service,timer} /etc/systemd/system/
cp /root/daily_stock_analysis/docker/systemd/dsa-sim-prewarm.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now dsa-acceptance.timer dsa-sim-prewarm.timer
systemctl restart dsa-api.service
```

两个 unit 都是 `oneshot`，带 `Nice` 与 `CPUQuota` 限制，产物日志在 `logs/acceptance*.log` 与 `logs/sim_prewarm*.log`。验收 unit 的退出码只在 `after.status == "fail"` 时为 1，便于用 `systemctl --failed` 发现问题。

### 数据源回退的熔断与单飞

新浪全市场回退（`ak.stock_zh_a_spot`）失败一次即熔断（`AKSHARE_SINA_SPOT_COOLDOWN_SECONDS`，默认 1800s），且同一时刻只允许一次分页抓取（进程内单飞）。熔断状态落盘到 `data/sina_spot_circuit_breaker.json`，重启后仍记得该源不可用。

实时行情（`data_provider/akshare_fetcher.py`）另有两条约束，改降级链前先看一眼：

- 默认降级链 `em → sina → tencent` 的**每一跳都要过** `get_realtime_circuit_breaker().is_available()`。新浪实时接口被风控时是 403 且要 ~5s 才失败，不过熔断会让每只票都白等一遍（2026-10-25 批量行情 17~22s 的放大器之一）。
- 东财 `ak.stock_zh_a_spot_em()` 是**全市场**抓取（2 次尝试，可达分钟级），走单飞锁 `_realtime_em_refresh_lock`：抢不到锁的请求立即放弃该源、交给 sina/tencent 的单只接口，不排队等全量结果。空结果只做 30s 负缓存，成功才用 1200s 长缓存。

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
- **CRLF/LF 会造成假差异**：从 Windows 上传的文件是 CRLF，仓库里是 LF，`git status` 会报一堆「已修改」。判断真实差异要先归一化行尾再比（`git diff --ignore-cr-at-eol`）。现在 `scripts/deploy_workspace.py` 打包时已按后缀白名单把文本统一转成 LF、把 `.sh` / `.bash` 固化为 `0755`，`.gitattributes` 再用 `* text=auto` 兜住入库内容，两条链路都不该再产生行尾噪音。
- **不要用 `git filter-branch` 在 Windows 上重写历史**：历史里若有名为 `c:` 的路径（Wine `dosdevices` 符号链接），Windows 无法把它写进索引，只能在 Linux 上做。
- **应用目录是检出目标，不是手工上传目录**：改动请走 git，不要再 `scp` 覆盖文件，否则下次检出会把你的手改抹掉。
