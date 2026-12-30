# 性能基线与不变量清单（2026-12-28）

本文件记录 A（性能基线）→ B（不变量清单与属性测试）→ C（死代码/重复量化）第一轮的真实执行结果。所有数字来自本机 `.venv`（Python 3.11.16，Windows）实测命令输出；未执行的项在「未测量项」中明确列出。

## A. 性能基线

### A1. 事件循环阻塞基准

命令：`.venv/Scripts/python.exe scripts/bench_event_loop_blocking.py --json`

| 模式 | 并发 | 慢请求 | slow_wall_s | probes_during_slow | probe_gap_max_ms | probe_gap_p95_ms |
| --- | --- | --- | --- | --- | --- | --- |
| blocked | 5 | 0.3s | 1.505 | 1 | 1504.77 | 1504.77 |
| offloaded | 5 | 0.3s | 0.406 | 12 | 104.97 | 33.16 |

对照 `docs/architecture/perf-baseline.json`（2026-12-24）：offloaded 参考值 probe_gap_max=35.5ms、p95=31.7ms。本次 max 104.97ms 高于参考值，仍低于硬阈值 150ms，p95 33.16ms 与参考值接近；单次运行存在机器噪声，不能据此判定劣化。

### A2. SQLite 连接池基准

命令：`.venv/Scripts/python.exe scripts/bench_sqlite_pool.py --json`

| 指标 | 实测 |
| --- | --- |
| NullPool 单 session | 2.433 ms |
| QueuePool 单 session | 0.205 ms |
| speedup | 11.85x |

### A3. 本地引擎基准

命令：`.venv/Scripts/python.exe scripts/benchmark_local_engine.py`（5/5 SLO 通过）

| 指标 | 实测 | SLO |
| --- | --- | --- |
| 单标的端到端中位数 | 2.87 ms | ≤10ms |
| 单标的端到端 P99 | 4.46 ms | ≤30ms |
| 因子缓存耗时下降 | 82.3% | ≥70% |
| 50 股并发总耗时 | 0.255 s | ≤1.2s |
| 100 股并发总耗时 | 0.418 s | ≤2.0s |

### A4. OHLC walk-forward 精度基准

命令：`.venv/Scripts/python.exe scripts/bench_ohlc_walkforward.py --max-steps 30`（8 个标的，240 步）

聚合结果：close MAPE 1.3882%、open MAPE 0.5541%、high 0.9581%、low 0.9376%、方向命中率 53.8%。

### A5. 本地 API 基线（轻量：并发 1/4，repeat=1）

命令：`.venv/Scripts/python.exe scripts/benchmark_api_baseline.py --concurrency 1,4 --repeat 1 --timeout 8 --out docs/quality/api-baseline-2026-12-28.json`

- 并发 1 下 15 个端点全部 200，无错误、无悬挂。
- 最慢端点为 `/api/v1/dashboard/ohlc-accuracy?days=7`：并发 1 时 3859ms，并发 4 时 32ms（存在缓存/预热差异）；其余端点并发 1 时 0–188ms。
- 与 2026-12-24 的 `docs/architecture/api-baseline.json` 参数不同（该基线为并发 1/4/8、repeat=2），本次仅作趋势参考，不能直接判回归。

## B. 不变量清单与属性测试

### B1. 属性测试示范切片

- 环境：`.venv` 安装 hypothesis 6.179.0（此前未安装，全仓 593 个测试文件 0 个使用）。
- 新增 `tests/test_anchor_guard_properties.py`，7 个属性测试。
- 运行：`.venv/Scripts/python.exe -m pytest tests/test_anchor_guard_properties.py tests/test_kronos_anchor_guard.py -q` → 16 passed。
- 已固定两条隐含不变量：有效容差为 `max(0.5%, 0.02 元 / 真实收盘)`（真实收盘 0.50 元时 4% 偏离仍放行）；判定对调参数不对称（`check_anchor(1000, 995)` 判 stale，`check_anchor(995, 1000)` 判 ok）。

### B2. 修复条目全量清单

- 脚本：`scripts/build_invariant_inventory.py`（可复跑）。
- 数据源：`docs/CHANGELOG.md` 全部 `- [修复]` 条目，共 371 条。
- 产物：`docs/quality/invariant-inventory-2026-12-28.md` 与 `.json`。

| 类别 | 条数 | 对应验证手段 |
| --- | --- | --- |
| UI/示例回归 | 137 | 组件测试 / 截图回归 |
| 并发/状态不变量 | 63 | 并发交错测试 + 状态机属性 |
| 契约/配置守卫 | 58 | AST/静态守卫 + 契约测试 |
| 数据源/容错不变量 | 51 | fail-open/降级属性测试 |
| 纯函数/属性测试候选 | 28 | Hypothesis 属性测试 / 有限域穷举 |
| 待人工判定 | 27 | 人工阅读后归类 |
| 工程/CI 守卫 | 7 | 静态脚本守卫 |

分类为关键词启发式初稿，不替代逐条判定；当前只有 1 条（锚点校验）完成了属性测试落地。

## C. 死代码与重复量化

### C1. vulture（`src`、`api`、`data_provider`、`bot`）

| 置信度 | 条目数 |
| --- | --- |
| ≥100% | 17 |
| ≥80% | 19 |

包含：未使用变量/导入、`raise`/`return` 之后的不可达代码等。静态扫描看不到动态分发、路由注册与入口脚本，因此该数字是死代码的下界，不是全部。

### C2. 重复函数体（AST 归一化，≥15 行）

| 指标 | 数值 |
| --- | --- |
| 重复函数组 | 2 |
| 冗余行数 | 36 |

两组分别为 `_enforce_rate_limit`（20 行 ×2）与 `_num`（15/16 行）。

结论：以当前工具口径，静态可证的死代码与重复代码合计不足后端代码的 1%，「删掉一半代码」无法从死代码清理达成，只能来自架构收敛（合并重复实现、下线遗留开关与旧接口）并伴随行为等价性验证。

## 未测量项

- 全量离线测试套件（耗时约 34 分钟，见 2026-12-24 报告）未在本轮重跑。
- 未对热点路径做 cProfile/py-spy 采样，因此「100x 是否可达」仍无数据支撑。
- 前端 `npm run lint/build/vitest` 未在本轮执行。
- `hypothesis` 尚未写入 `requirements*.txt` 或开发依赖清单，需在下一轮补依赖与文档同步。

## 复跑命令

```bash
.venv/Scripts/python.exe scripts/bench_event_loop_blocking.py --json
.venv/Scripts/python.exe scripts/bench_sqlite_pool.py --json
.venv/Scripts/python.exe scripts/benchmark_local_engine.py
.venv/Scripts/python.exe scripts/bench_ohlc_walkforward.py --max-steps 30
.venv/Scripts/python.exe scripts/benchmark_api_baseline.py --concurrency 1,4 --repeat 1 --out docs/quality/api-baseline-2026-12-28.json
.venv/Scripts/python.exe scripts/build_invariant_inventory.py
.venv/Scripts/python.exe -m pytest tests/test_anchor_guard_properties.py tests/test_kronos_anchor_guard.py -q
```

## D. 第二轮推进（2026-12-28 深夜）

### D1. 最慢接口 profile 采样

端点 `/api/v1/dashboard/ohlc-accuracy` 直接调用 `next_day_ledger.stats(days, code)`（`api/v1/endpoints/dashboard.py` 237-277）。

分段计时（`.venv`，`stats(days=7)`，冷进程）：

| 步骤 | 耗时 | 说明 |
| --- | --- | --- |
| 遍历并补全台账行 | 2.543s | 32,417 行（已核对 26,950 行），约 86% |
| `_field_stats` | 0.387s | 4 字段 × 多轮扫描 |
| `_unavailable_count` | 0.120s | 39 行 |
| `_display_by_target_map` | 0.010s | 预热后；冷进程首次含约 0.95s 模块导入 |
| `stats` 合计 | 2.942s | 冷进程；cProfile 口径 5.56s（8,457,083 次调用） |

cProfile 热点：`_iter_ledger_rows` 生成器被恢复 32,418 次；SQL 取数+dict 转换 0.717s；`_enrich_row` 0.903s。单行微基准：`_apply_baseline` 0.005ms、`grade_row` 0.002ms、`validation_status_for_row` 0.002ms、`_max_dev_field` 0.001ms。

结论：该接口每次缓存未命中的成本来自「全窗口约 3.2 万行扫描 + Python 逐行补全」。即使把 Python 补全全部消除（改为 SQL/numpy 聚合），也只能省约 2 秒，乐观估计 2–5x；SQL 取数本身约 0.7s。**没有 100x 空间**。端点已有 TTL 缓存与 BatchSingleFlight，重复请求不会重复计算。本轮不做重构，建议后续用「物化精度快照表 / SQL 侧聚合」方案，并用同一基准验收。

### D2. 价格限制与 tick 吸附属性测试

新增 `tests/test_price_limit_properties.py`（9 个属性测试），覆盖：

- `_snap_to_tick`：网格对齐、幂等、误差 ≤ 半 tick、半值向上、非有限/tick≤0 原样返回；
- `effective_prediction_limit_rate`：None/非正返回 None、结果 ≥0.001、上界与单调方向；
- `clip_interval_to_price_limits`：有序、幂等、端点顺序无关、包络包含、无上限时原样返回；
- `price_limit_for_new_listing`：创业板/科创板前 5 日与北交所首日豁免、窗口外回退板块上限。

**Hypothesis 找到的反例**：初版断言「波动率越高，有效上限只会收紧」，实测 `rate=0.5、vol=0.125` 时结果为 0.375，`vol=1.0` 时回到 0.5。函数是「波动率缩放上限」：低波动收紧、高波动放宽到板块上限，因此真实不变量是随波动率非递减。测试已按真实方向修正并记录该反例。

回归结果：`tests/test_price_limit_properties.py`、`tests/test_jiayi_price_limit_clip.py`、`tests/test_price_limit_consistency.py`、`tests/test_anchor_guard_properties.py` 合计 **76 passed**。

## E. 第三轮推进（2026-12-28 深夜）

### E1. 代码口径与枚举归一属性测试

新增 `tests/test_normalization_properties.py`（5 个属性测试），覆盖：

- `next_day_ledger._canonical_code`：任意输入幂等且输出大写；6 位数字代码带 `.SH/.SZ/.BJ/.SS`（含小写）必须剥成裸代码；非 6 位基座（含 `SH000001` 指数前缀式）原样保留。
- `ledger_four_price_rank._normalize_tier / _normalize_basis / _normalize_accuracy`：结果落在合法集合内、幂等、大小写与空白无关、未知值回落到默认口径。

回归结果：`tests/test_normalization_properties.py`、`tests/test_next_day_ledger_code_normalization.py`、`tests/test_ledger_four_price_rank.py` 合计 **45 passed**。

### E2. 依赖与文档同步

- `.github/requirements-ci.txt` 增加 `hypothesis`，使 CI 的 backend-gate 能运行属性测试。
- `docs/CONTRIBUTING.md` 本地安装命令补 `hypothesis`。
- `docs/CHANGELOG.md` `[Unreleased]` 增加 `[测试]` 条目（扁平格式），记录三组属性测试、不变量清单脚本与性能基线文档。

### E3. 当前进度盘点

| 项 | 状态 |
| --- | --- |
| 属性测试文件 | 3 个，共 21 个属性测试，全部通过 |
| 修复条目清单 | 371 条已归类，其中 28 条纯函数候选已有 3 个模块落地属性测试 |
| 性能基线 | 5 个离线基准 + API 轻量基线已固化 |
| profile | 最慢端点已定位，结论为无 100x 空间 |
| 死代码/重复 | vulture 19 条（≥80%）、重复函数 2 组 36 行 |
| 未做 | 其余 25 条纯函数候选、51 条数据源/容错不变量、前端属性测试、全量回归 |

## F. 第四轮推进（2026-12-28 深夜）

### F1. 模拟盘日线归一属性测试（找到真实缺陷）

新增 `tests/test_sim_daily_frame_properties.py`（4 个测试，其中 3 个为 Hypothesis 属性），约束 `src/sim_trading/pricing.py::normalize_daily_frame`：

- 输出行价格有限且为正、`high ≥ max(open, close)`、`low ≤ min(open, close)`、`high ≥ low`；
- 不静默修补：输出每一行的价格元组必须原样来自输入；
- 日期严格升序唯一、重复归一化幂等、空/非法输入返回固定列空表。

**Hypothesis 找到的真实缺陷**：`normalize_daily_frame` 此前只用 `dropna` 与 `(prices > 0).all(axis=1)` 过滤，`inf > 0` 为真，导致 `high=inf` 的行原样进入结果。最小反例：`open=1.0, high=inf, low=1.0, close=1.0` 归一化后仍保留。已修复为 `np.isfinite(prices).all(axis=1) & (prices > 0).all(axis=1)`，并新增回归用例 `test_infinite_price_rows_are_dropped`。

另记录一条非缺陷边界：空结果二次归一化走早退分支，`date` 列为 object dtype，与首次的 datetime64 不一致；测试改为只校验值与列集合幂等。

### F2. 静态检查与回归

- `py_compile`、`flake8 --select=E9,F63,F7,F82`、`ruff check` 对全部新增/改动文件通过。
- 定向回归：`test_sim_daily_frame_properties.py`、`test_sim_trading_smoke.py`、`test_follow_ohlc_quality.py`、`test_anchor_guard_properties.py`、`test_price_limit_properties.py`、`test_normalization_properties.py` 合计 **34 passed**。

### F3. 进度更新

| 项 | 状态 |
| --- | --- |
| 属性测试文件 | 4 个，25 个测试（22 个属性测试 + 3 个示例/回归） |
| 找到的反例/缺陷 | 3 条：锚点容差非 0.5%、锚点判定不对称、模拟盘 `inf` 价格泄漏（已修复） |
| 静态门禁 | 新增/改动文件 py_compile、flake8 critical、ruff 全通过 |
| 未做 | 全量离线回归（约 34 分钟）、其余纯函数候选、数据源 fail-open 属性测试、前端测试 |

## G. 第五轮推进（2026-12-28 深夜）

### G1. 数值解析助手属性测试

新增 `tests/test_numeric_helpers_properties.py`（4 个属性测试），约束 `src/utils/data_processing.py`：

- `safe_float`：任意文本/数值/None/nan/inf 输入不抛异常；可解析且有限时返回该值，否则回退默认值；默认值有限时结果必为有限数。
- `env_float` / `env_int`：环境变量文本可解析时取值，非法或非有限时回退默认值。

测试自身踩过两个坑并已修正：Hypothesis 不允许函数级 `monkeypatch` fixture，改为测试内直接设置/还原 `os.environ`；`os.environ` 不接受内嵌 NUL 字符，策略已过滤 `\x00`。

### G2. 全量离线回归（并行）

- 环境准备：`.venv` 安装 `pytest-xdist`、`pytest-timeout`（CI 依赖清单已有）。
- 命令：`.venv/Scripts/python.exe -m pytest -m "not network" -n auto --timeout=120 --timeout-method=thread -q`
- 结果：**7998 passed / 8 failed / 7 skipped**，耗时 6m07s。
- 8 个失败拆解：
  - 2 个来自本轮新增的 `test_numeric_helpers_properties.py`（测试代码问题，已修复，单独运行 4 passed）；
  - 6 个为既有并行/时序敏感用例：`test_config_env_compat::test_runtime_mutable_keys_prefer_process_env_when_values_differ`、`test_akshare_history_timeout::test_akshare_call_with_timeout_returns_promptly`、`test_market_sentiment_cache::test_stale_read_returns_old_value_without_blocking`、`test_platform_sync_performance::test_favorites_crud_throughput`、`test_realtime_types::CircuitBreakerConcurrencyTestCase::test_half_open_allows_only_one_concurrent_probe`、`test_weather_forecast_api::test_forecast_endpoint_contract`。这 6 个用例串行隔离复跑 **6 passed**，与 2026-12-24 报告记录的「顺序敏感偶发用例」一致。
- 另：CI 门禁 `syntax`、`flake8`、`blind-except` 三个阶段均通过。

### G3. 进度更新

| 项 | 状态 |
| --- | --- |
| 属性测试文件 | 5 个，29 个测试（26 个属性测试 + 3 个示例/回归） |
| 全量离线回归 | 7998 passed；8 failed 中 2 个已修复、6 个为并行时序敏感且隔离通过 |
| CI 门禁 | syntax / flake8 / blind-except 通过；`deterministic` 与 `offline-tests` 未按脚本整段执行 |
| 未做 | 前端 lint/build/vitest、其余纯函数候选、数据源 fail-open 属性测试、deterministic 阶段 |

## H. 第六轮推进（2026-12-29 凌晨）

### H1. 数据源层归一与容错判定属性测试

新增 `tests/test_data_provider_helpers_properties.py`（7 个测试，6 个为 Hypothesis 属性），覆盖：

- `base_helpers.normalize_stock_code`：任意字符串不抛异常且幂等（2,000 例预探 + 600 例属性测试未发现反例）；6 位 A 股代码带 SH/SZ/SS/BJ 前后缀（含小写、点号前缀）剥成裸代码；港股 1~5 位统一为 `HK` + 5 位补零；日/韩/台 Yahoo 后缀 `.T/.KS/.KQ/.TW/.TWO` 保留并统一大写。
- `base._disabled_fetcher_names`：逗号名单解析结果等于去空白后的非空词集合，不含空串或带空白项。
- `base._is_waf_throttled`：仅 `HTTPError` 且原因命中 `_WAF_THROTTLE_MARKERS` 时为真，任意输入不抛异常。

回归：`test_data_provider_helpers_properties.py` 与既有 `test_stock_code_normalization_compare.py` 合计 **19 passed**；`ruff`、`flake8 --select=E9,F63,F7,F82`、`py_compile` 通过。

### H2. 进度更新

| 项 | 状态 |
| --- | --- |
| 属性测试文件 | 6 个，36 个测试（32 个属性测试 + 4 个示例/回归） |
| 覆盖层 | 锚点校验、涨跌停/tick、代码与枚举归一、模拟盘日线、数值解析、数据源代码与容错判定 |
| 未做 | 前端 lint/build/vitest、剩余纯函数候选、其余数据源适配器 fail-open 属性、`ci_gate.sh deterministic` 阶段 |

## I. 第七轮推进（2026-12-29 凌晨）

### I1. 腾讯字段解析与 Baostock 错误判定属性测试

新增 `tests/test_tencent_baostock_properties.py`（7 个测试），覆盖：

- `baostock_fetcher._is_blacklist_error`：错误码 `10001011` 或消息含「黑名单」为真，任意输入返回布尔且不抛异常。
- `baostock_fetcher._is_session_lost_error`：消息含「登录」或忽略大小写的 `login` 为真。
- `akshare_fetcher._parse_tencent_amount`：任意字符串列表不抛异常，结果为 None 或有限浮点数；字段 35 三元组优先，缺失时回退字段 37（万元×10000），都缺返回 None。
- `akshare_fetcher._normalize_tencent_volume`：任意输入返回 None 或非负整数；字段不足 7 列或第 6 列不可解析返回 None；无交叉校验字段时回退「手转股」×100；交叉校验可用时只在原值与 ×100 中择一。

回归：`tests/test_tencent_baostock_properties.py` 7 passed；`ruff`、`flake8 --select=E9,F63,F7,F82`、`py_compile` 通过。

### I2. 进度更新

| 项 | 状态 |
| --- | --- |
| 属性测试文件 | 7 个，43 个测试 |
| 覆盖层 | 锚点校验、涨跌停/tick、代码与枚举归一、模拟盘日线、数值解析、数据源代码/名单/WAF、腾讯字段解析与 Baostock 判定 |
| 未做 | 前端 lint/build/vitest、其余纯函数候选、`ci_gate.sh deterministic` 阶段、全量回归复跑 |

## J. 第八轮推进（2026-12-29 凌晨）

### J1. 通用数据结构小工具属性测试

新增 `tests/test_data_processing_helpers_properties.py`（5 个属性测试），覆盖 `src/utils/data_processing.py`：

- `split_csv`：结果不含空串或带首尾空白的项；用逗号重新拼接后再拆分结果不变；空串与 None 返回空列表。
- `first_non_empty`：返回第一个去空白后非空的字符串，全部为空返回 None。
- `as_mapping` / `as_list`：映射输入返回等值新 dict，列表输入返回原对象，其余回退空容器。
- `parse_json_mapping`：任意文本不抛异常；仅合法 JSON 对象返回 dict，其余 None；对象字符串往返一致。

回归：5 passed；`ruff`、`flake8 --select=E9,F63,F7,F82`、`py_compile` 通过。

### J2. 前端 lint

- 命令：`cd apps/dsa-web && npm run lint`
- 结果：**0 errors / 173 warnings**，与 2026-12-24 报告记录的基线一致，无新增错误。
- 未执行：前端 `npm run build` 与 `vitest`（本轮未改前端代码）。

### J3. 进度更新

| 项 | 状态 |
| --- | --- |
| 属性测试文件 | 8 个，48 个测试 |
| 前端 lint | 0 errors / 173 warnings（与基线一致） |
| 未做 | 前端 build/vitest、其余纯函数候选、`ci_gate.sh deterministic` 阶段、全量回归复跑 |

## K. 第九轮推进（2026-12-29 凌晨）

### K1. 前端全量 vitest 与发现的问题

- 首次运行 `cd apps/dsa-web && npm test`：**1 failed / 2812 passed / 2 skipped**（286 文件，388s）。
- 失败项：`tests/ui_governance.test.ts > does not reintroduce native title attributes on common interactive elements`，命中文件 `src/components/dashboard/DashboardOhlcForecastPanel.tsx`。
- 根因：该组件（工作区中已存在未提交改动）在涨跌停标签 `<span>` 上使用原生 `title={view.limitAsOf ? ... : undefined}`，违反仓库 UI 治理守卫；同时 `AgentDashboardInsights.test.tsx` 依赖 `getByTitle('适用交易日 2026-10-27')` 断言该原生属性。

### K2. 修复

- `DashboardOhlcForecastPanel.tsx`：涨跌停标签改用公共 `Tooltip` 组件包裹，内容仍为「适用交易日 YYYY-MM-DD」；无 `limitAsOf` 时 `content` 为空串，Tooltip 直接透传子节点，不产生额外包裹。
- `AgentDashboardInsights.test.tsx`：改为先断言标签文本为「不适用」，再对标签触发 `mouseEnter` 并断言 `role="tooltip"` 内容为「适用交易日 2026-10-27」。
- 验证：定向 vitest（`ui_governance` + `AgentDashboardInsights`）13 passed；改动文件 eslint 0 error（保留 1 条既有 warning）；`npx tsc -p tsconfig.app.json --noEmit` 通过；全量 vitest 复跑 **286 文件、2813 passed / 2 skipped（345.70s）**。

### K3. 进度更新

| 项 | 状态 |
| --- | --- |
| 后端属性测试 | 8 个文件，48 个测试 |
| 后端全量离线回归 | 7998 passed / 8 failed（2 已修复、6 个并行时序敏感隔离通过） |
| 前端 lint | 0 errors / 173 warnings（与 12-24 基线一致） |
| 前端 vitest | 286 文件全过，2813 passed / 2 skipped |
| 前端 build | 本轮未执行 `npm run build` |

## L. 第十轮推进（2026-12-29 凌晨）

### L1. 前端生产构建

- 命令：`cd apps/dsa-web && npm run build`（输出目录 `../../static-stage`）
- 结果：**构建成功，耗时 56.27s**；仅有一条既有的 chunk 体积提示（`index-Dtv0ddfe.js` 524.95 kB，超过 500 kB 警告阈值，非错误）。
- 构建仅改写受版本控制的 `static-stage/index.html`（4 行资源引用变化）；按仓库既有惯例，验证后已用 `git checkout -- static-stage/index.html` 还原，`static-stage` 工作区恢复干净。
- 未执行：Playwright 冒烟（`npm run test:smoke`）与部署。
