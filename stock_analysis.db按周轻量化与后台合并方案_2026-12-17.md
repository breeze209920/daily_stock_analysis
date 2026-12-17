# stock_analysis.db 按周轻量化与后台合并方案（2026-12-17）

## 一、诊断结论（只读实测）

### 1.1 复盘：此前没有针对主库的轻量化方案
历史 changelog / 记忆里只有日志轮转、静态资源清理、duckdb 备份归档；`data/archive-20261123/` 里 11-05 的库仅 70M，一个月涨到 3.2G。**主库轻量化是空白**。

### 1.2 体积归因（SQLite dbstat 实测）
| 对象 | 体积 | 性质 |
|---|---|---|
| `stock_daily` 表 | 1.09G | 589 万行 / 5 年日线 / 无重复 / **核心业务数据，不可裁** |
| `stock_daily` 索引 ×4 | 540M | `ix_code_date` 与 `sqlite_autoindex_stock_daily_1` 完全重复（各 162M），`ix_stock_daily_code` 被前缀覆盖（94M）→ **约 420M 可无损回收** |
| `analysis_history.context_snapshot` | 498M | 平均 72KB/行，内含 `kronos_prediction.historical_data` 40KB（重复存了 stock_daily 已有的历史 K 线）+ 重复 news 字段 |
| `pool_analysis.payload` | 472M | 平均 91KB/行，`details.context_snapshot` 内嵌 ~71KB 快照副本（缓存表，可从 analysis_history 重建） |
| `fundamental_snapshot.payload` | 35M | 保留 |
| 重复字段 | ~16M | `news_content` 与 `news_retrieval_content` 在 7025/7213 行完全相同 |

### 1.3 设计修正（演练中发现）
最初设计把裁剪后的完整 payload 写进周文件，演练时 D 盘被"3.13G 副本 + 3.2G 备份 + 241M 周文件"撑满（`No space left on device`）。修正为：**周文件只存轻量审计清单**（主键 + 校验和 + 前后字节，通常几十 KB），payload 由主库现读现裁、直接事务写回；`merge` 子命令也从主库现读现裁并用清单里的 checksum 校验，不重复落盘大字段。这样既保留"按周切片 + 校验 + 断点"语义，又避免双份占用。

### 1.4 关键约束
- `stock_daily.code+date` 有 UNIQUE 约束（`uix_code_date`），其自带的 `sqlite_autoindex_stock_daily_1` 与显式 `ix_code_date` **列完全相同（code,date）**——删显式 `ix_code_date` 无损（约束索引仍在）；`ix_stock_daily_code` 在 `ix_code_date` 存在时被前缀覆盖，但若删了 `ix_code_date` 它就不再冗余，故保守保留。可回收的是 `ix_code_date` ≈ 162M 无损空间，VACUUM 后再释放物理空间。
- 注意：删除索引需要确认无业务查询强依赖 `ix_code_date` 的特定名称（SQLite 优化器会自动选用等价索引，正常情况下无感）；本方案把删索引列为**独立可选项**，默认不执行，需单独授权。
- `context_snapshot` / `kronos_prediction` 被 API 大量读取（`sanitize_context_snapshot_for_api`、history 详情、pool 详情），只能裁"可重建/已有独立接口"的衍生明细，保留判定与展示字段。
- `pool_analysis` 是**每股票一份最新报告的缓存表**（`stock_code` 唯一），可由用户分析/预热重建——其 `details.context_snapshot` 副本属缓存冗余。

## 二、裁剪契约（核心字段白名单）

原则：只裁"可由其他数据源重建或已有独立接口提供"的衍生明细；保留所有业务判定、展示、审计所需字段；**裁剪前后语义等价**（对消费方透明）。

### 2.1 `analysis_history.context_snapshot`
- `enhanced_context.kronos_prediction.historical_data`（~40KB/行）：**删除**。该字段是模型输入的历史 K 线，已完整存于 `stock_daily`，可随时重建。从 `kronos_prediction` 移除该键，其余（`summary`/`quality`/`scenario`/`engine_signal`/`predicted_data`/`data_freshness`/`inference_params` 等）全部保留。
- `news_retrieval_content`：**当且仅当**与 `news_content` 完全相等时删除（重复存储），否则保留。
- 其余所有键（enhanced_context 的 today/yesterday/realtime/chip/trend_analysis/technical/fundamental_context/comprehensive_analysis、market_gate_*、diagnostics 等）：**全部保留**。

### 2.2 `pool_analysis.payload`
- `details.context_snapshot`：对其中 `enhanced_context.kronos_prediction.historical_data` 按 2.1 同样裁剪（保留其余字段与判定）。**不删整个 context_snapshot**——前端实例详情依赖其展示字段。
- `meta`/`summary`/`strategy`/`comprehensive_analysis`/`details` 其余键：全部保留。
- 内嵌快照与主表快照内容不同（不同时刻），不做跨表去重。

### 2.3 `stock_daily` 索引（无损）
- 删除 `ix_code_date`（与 UNIQUE 约束自带索引完全重复）、`ix_stock_daily_code`（被 `ix_code_date` 前缀覆盖——注意：删 `ix_code_date` 后 `ix_stock_daily_code` 不再是前缀覆盖，需二选一。保守起见**只删 `ix_code_date`**，保留 `ix_stock_daily_code` 与 `ix_stock_daily_date`）。

## 三、按周粒度拆分与轻量文件

- 自然周口径：ISO week（`strftime('%G-W%V')`），周一为起点。
- 每个周文件 `weekly_slim/<table>__<YYYY-Www>.jsonl`：每行一条轻量审计 `{table, pk, before_bytes, after_bytes, checksum}`（**不含 payload**）；头部一行 manifest 记录周、行数、校验和、生成时间、slim_version。payload 由主库现读现裁。
- 体积阈值：单周轻量化后相对原始 **≥ 30% 压缩率**为达标线（可配置 `--min-ratio`），不达标不写回、告警。
- 幂等：已裁剪行标记 `slim_version=1`（payload 内加 `_slim` 元信息），重复运行跳过。

## 四、后台自动合并机制

- **不阻塞业务**：按周分批小事务（默认 500 行/事务）UPDATE，WAL 模式下读写并发；每批 commit 后写 checkpoint。
- **断点续传**：`weekly_slim/<week>.state.json` 记录 `processed_pk`、`status`；中断后重跑从 checkpoint 继续。
- **异常回滚**：写回前用 SQLite online backup API 生成全库备份（`F:/dsa-db-backup/`）；任一事务失败回滚该批并保留备份，提供 `--rollback` 从备份恢复。
- **完整性校验**：写回前逐行校验 `slim_payload` 可 JSON 解析、白名单字段齐全、关键判定字段未丢失；不通过的行跳过并记录。
- **去重**：按主键 UPDATE（非 INSERT），不存在重复写入风险。
- **可观测**：每批输出进度、压缩率、校验结果；结束输出汇总报告。

## 五、红线
- 不改 `stock_daily` 的任何业务行（日线是核心数据，只动索引）。
- 不删 `analysis_history` / `pool_analysis` 行，只裁剪大字段内的衍生明细。
- 不 import save_weights、不碰智能系统权重、不加 API 路由。
- 所有写操作默认 dry-run，需 `--apply` 显式授权；写前必备份。

## 六、验证计划
1. 单测：裁剪契约（历史K线删除/保留字段/news去重/幂等标记）、周切片、checkpoint 续传、异常回滚。
2. 变异测试：让裁剪器误删判定字段 → 校验用例必须失败。
3. 隔离副本演练：copy 真实库子集 → 全流程跑通 → 对比查询语义等价。
4. 真实演练（授权后）：先 `--plan` 预估压缩率 → 备份 → 全量瘦身 → 一致性核验 → VACUUM → 报告体积。

---

## 七、实现与全流程验证结果（2026-12-17）

### 7.1 实现文件（3 个）
1. `src/db_slim.py`：纯函数裁剪契约。`slim_context_snapshot()` 删除 `kronos_prediction.historical_data`（40KB/行、可由 stock_daily 重建）与完全重复的 `news_retrieval_content`；`slim_pool_payload()` 只裁 details 内嵌快照的同类字段；`verify_no_core_loss()` 白名单校验判定/展示字段未丢失；幂等标记 `_slim.v1`。
2. `scripts/weekly_db_slim.py`：四个子命令 `plan`（只读预估）/ `slim`（按 ISO 周切片+事务回写）/ `merge`（后台合并、断点续传）/ `rollback`（在线备份恢复）。小事务分批（500 行/批）、WAL 并发、checkpoint 续传、checksum 完整性校验、**延迟备份**（仅确有写入才备份，避免幂等重跑浪费磁盘）。
3. `tests/test_db_slim.py`：10 例（裁剪契约、核心字段保全、幂等、坏账本降级、变异防护、plan/dry-run/apply/续传/rollback、备份命名不碰撞、幂等不备份）。

### 7.2 单测与门禁
- 10 passed；变异测试（故意漏掉 summary 核心字段校验 → 用例失败，恢复 → 通过）证明护栏真实有效。
- ruff / compileall 全绿，OpenAPI 394 路径零变更。

### 7.3 隔离副本全量演练（F 盘 3.13G 真实库副本，非生产）
- **plan 耗时** 2m22s（12538 行大 JSON 解析）；**slim --apply 耗时** 5m37s；**VACUUM 耗时** 160s。
- **按周结果**：16 个周文件（analysis 8 周 + pool 8 周），压缩率 analysis 56.9~59.3%、pool 44.7~48.4%，**全部 ≥30% 阈值达标**。
- **写回**：analysis 7109 行 + pool 5429 行 = **12538 行全部成功，0 错误**；周文件总计仅 **1.49MB**（修正前设计 241MB）。
- **数据一致性**： stock_daily/analysis_history/pool_analysis/decision_signals/decision_signal_outcomes 行数全部不变；抽样 100+100 行核心字段零丢失；`historical_data` 残留 0；`integrity_check=ok`。
- **物理体积**：VACUUM 前 3.127GB（UPDATE 只标记空闲页）→ VACUUM 后 **2.247GB，节省 0.88GB（28.1%）**，其中 freelist 825MB 被回收。
- **幂等**：merge 幂等重跑 16 周文件全部 `validated=0`、`applied=0`，不产生新备份。
- **回滚**：从首份 pre-slim 备份恢复后 analysis 残留恢复为 7109、pool 5429——可完整回滚。

### 7.4 演练中发现并修复的 3 个真实问题
1. **周文件重复落盘撑爆磁盘**：原设计把裁剪后 payload 完整写进周文件（241MB），叠加副本+备份撑满 D 盘（`No space left on device`）。改为周文件只存轻量审计清单（pk+checksum+前后字节，1.49MB），payload 从主库现读现裁。
2. **备份文件名秒级碰撞**：连续 `--apply` 在同一秒生成同名备份、互相覆盖，导致 rollback 源错误。改为毫秒级后缀，加回归测试。
3. **幂等重跑产生无用备份**：merge 幂等重跑（0 写入）仍生成 2.25GB 备份。改为延迟备份（仅确有写入才备份）。

### 7.5 生产执行的前提与红线（待用户确认时机）
- 隔离演练全绿，但**生产库执行尚未进行**——涉及两项需单独确认：
  1. **VACUUM 独占锁**：会阻塞业务读写（后端 8011 正在运行），需停机窗口；D 盘仅 1.8G 可用，VACUUM 临时空间需指向 F 盘或先腾挪。
  2. **写生产库不可逆**：虽有在线备份可回滚，仍需明确执行授权与时机。
- 红线遵守：全过程未改 stock_daily 业务行、未改生产权重、未 import save_weights、未加 API 路由；所有写操作需 `--apply`，默认 dry-run；写前必备份。
