# 短线量化工作台 · 阶段版本 v1

> 一个从「全市场扫描 → 临时持仓 → 真实持仓管理 → 组合仓位决策」闭环的可运行原型 + 可落地代码库。
> 本目录全部为本地可运行成果，不依赖真实前端工程即可演示；真实工程接入见文末。

---

## 一、从这里开始

| 你想做什么 | 打开 / 运行 |
|---|---|
| **总入口**：一页看全部模块并跳转 | 双击 `hub.html`（纯静态，无需后端） |
| 全市场低位强买扫描 / 回测 / 寻优 | 双击 `fullmarket-scanner.html`（或经 hub 进入） |
| 每日强度前5 · 临时持仓跨日流转 | 双击 `strength-top5-temp-holdings.html` |
| 我的持仓 · 个股栏入口打通 | 双击 `holdings-entry-bridge.html` |
| 组合仓位决策（风险平价买多少） | hub.html →「组合决策」tab（**需先启动后端**） |
| 跑一遍全量回归验证 | `python regression_check.py --with-ts` |

**后端（仅组合决策需要）**：
```bash
cd scanner && python service.py --port 8765
# 健康检查：curl http://127.0.0.1:8765/api/v1/health
```

---

## 二、目录地图

```
.
├── hub.html                        统一入口总控台（4 原型整合 + 组合决策面板）
├── fullmarket-scanner.html         全量扫描原型（OHLC预测/评分/回测/寻优）
├── strength-top5-temp-holdings.html 强度前5临时持仓原型（跨日流转）
├── holdings-entry-bridge.html       持仓打通原型（入口与面板共用账本）
│
├── scanner/                         零依赖 Python 后端（算法 + HTTP + SQLite）
│   ├── engine.py                    纯函数算法：预测/评分/扫描/回测/寻优/组合决策
│   ├── service.py                   ThreadingHTTPServer + SQLite 落库 + 6+1 个 API
│   ├── test_scanner.py              32 项单元/端到端测试
│   └── scan_results.db             运行时落库（.gitignore 已忽略）
│
├── dsa-web-modules/src/             可落地 TS/TSX 生产代码（约 1000 行）
│   ├── store/useHoldingsBridge.ts   Zustand 唯一数据源（竞态防护/本地标记保留）
│   ├── components/holdings/         持仓卡片与 4 类交易弹窗
│   ├── api/  utils/  types/         接口层 / 数学纯函数 / 类型定义
│   └── README.md · ROUTING.md       接入说明与路由契约
│
├── tests/holdings_bridge_interaction.test.js   持仓交互测试（Node 模拟 DOM，8 项）
├── regression_check.py              全链路回归入口（TS + Python + 交互 + 原型语法）
│
└── 文档（按主题）
    ├── 短线交易智能化全链路方案.md / _v2.md     总体设计与迭代方案
    ├── 阶段一_数据评分层_落地说明.md
    ├── 全市场低位强买扫描_落地说明.md
    ├── 每日强度前5临时持仓_落地说明.md
    ├── 我的持仓_个股栏入口打通_接入说明.md
    └── 核查报告×4：系统核查整改 / 深度复查 / 第三轮深层逻辑 / 第四轮业务时序
```

---

## 三、API 一览（后端 8765）

| 方法 | 端点 | 说明 |
|---|---|---|
| GET | `/api/v1/health` | 健康检查 + 最近统计 |
| POST | `/api/v1/scan/run` | 全量扫描并落库 `{"pool":300,"params":{...}}` |
| GET | `/api/v1/signals?limit=20&grade=strong` | 查询落库信号 |
| POST | `/api/v1/backtest` | T+2 挂单回测 |
| POST | `/api/v1/optimize` | 4×4 网格寻优 |
| POST | `/api/v1/portfolio` | **组合决策**：`{"pool":300,"capital":100000,"max_positions":5,"max_weight":0.2,"risk_budget":0.02,"cash_reserve":0.1}` |
| GET | `/api/v1/stats` | 最近一次扫描统计 |

**组合决策口径**：单票风险 =（入场−止损）×股数 ≤ 总资金×风险预算÷持仓数；
单票市值 ≤ min(可用资金/持仓数, 总资金×权重上限)；A 股 100 股取整；止损/目标复用评分层。

---

## 四、质量状态（阶段验收）

| 项目 | 状态 |
|---|---|
| TypeScript 严格编译 | 0 error |
| Python 单元测试 | 32/32 PASS |
| 持仓交互测试 | 8/8 PASS |
| 4 个原型标签配对 + JS 语法 | 全 PASS |
| 跨语言口径对拍（JS 原型 ↔ Python） | 分级漂移 0，top 信号一致 |
| 回归入口 | `python regression_check.py --with-ts` → ALL PASS |

四轮核查累计整改 **35 项**问题（19+6+8+2），均附证据与回归测试，详见各核查报告。

---

## 五、设计红线（勿踩）

1. **红涨绿跌**：涨=`text-danger`/`--danger`（红），跌=`text-success`/`--success`（绿），无 `text-up/text-down/bg-panel` token。
2. **成本口径**：`price = amount / quantity`；前端新增传 `estAmount = price*qty`；浮盈 `=(price-avgCost)*qty`。
3. **单一账本**：个股栏「持仓」入口与「我的持仓」面板读写同一 Zustand store，任何成交后自动同步角标与卡片。
4. **算法单一真源**：实时扫描 / 回测 / 寻优 / 组合决策共用 `engine.py` 同一套纯函数，快慢路径由一致性测试守护。
5. **signal 模式**：默认仅提示不下单；所有收益数字为回测统计，非收益承诺。

---

## 六、真实工程接入

本目录代码为**可迁移原型**。真实 `dsa-web` 前端与 FastAPI 后端工程不在本机，接入路径见：
- `dsa-web-modules/ROUTING.md` —— 5 条路由链路与 `App.tsx` 挂载契约
- `dsa-web-modules/README.md` —— TS 模块逐一映射
- 各「落地说明」文档 —— 后端换成 FastAPI / DataFeed 换真实行情源的步骤

当前 **未部署公网**，也未 push 到远程仓库（缺目标仓库地址与认证）。

---

*最后更新：2026-12-16 · git HEAD 见 `git log --oneline -1`*
