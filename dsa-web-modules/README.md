# 持仓打通模块 · dsa-web 真实代码

> 把「我的持仓」打通到个股栏「持仓」入口的可落地 TS/TSX 代码。
> 风格对齐真实工程：lucide-react 图标、`components/common` 组件、`utils/cn`、`apiClient`。
> 生成日期：2026-12-16。

## 1. 目录 → 目标路径映射

把本目录 `src/` 下的文件按下列路径拷入 `apps/dsa-web/src/`：

| 本地文件 | 目标路径 | 性质 |
|---|---|---|
| `types/holdings.ts` | `src/types/holdings.ts` | 新增 |
| `utils/holdingsMath.ts` | `src/utils/holdingsMath.ts` | 新增（纯函数，可单测） |
| `utils/navigation.ts` | `src/utils/navigation.ts` | 新增（个股详情跳转统一入口，防死点击） |
| `utils/cn.ts` | `src/utils/cn.ts` | **桩**：工程已有则删除本文件 |
| `api/holdingsBridge.ts` | `src/api/holdingsBridge.ts` | 新增 |
| `api/index.ts` | `src/api/index.ts` | **桩**：工程已有 apiClient 则删除 |
| `store/useHoldingsBridge.ts` | `src/store/useHoldingsBridge.ts` | 新增（唯一数据源） |
| `components/common.tsx` | `src/components/common*` | **桩**：工程已有则删除并改用既有导入 |
| `components/holdings/HoldingsTradeDialog.tsx` | 同名路径 | 新增（账本分流宿主） |
| `components/holdings/TradeDialogBase.tsx` | 同名路径 | 新增（两账本弹窗的通用底座，消除重复） |
| `components/holdings/HoldingCard.tsx` | 同名路径 | 新增/替换 |
| `components/holdings/MyHoldingsPanel.tsx` | 同名路径 | 新增/替换 |
| `components/holdings/AddHoldingDialog.tsx` | 同名路径 | 新增 |
| `components/holdings/FundManageDialog.tsx` | 同名路径 | 新增 |
| `components/holdings/LockedHoldingTradeDialog.tsx` | 同名路径 | **可替换**：工程已有则用既有版本 |
| `components/holdings/RealHoldingTradeDialog.tsx` | 同名路径 | **可替换**：工程已有则用既有版本 |
| `components/eval/EvalToolGrid.tsx` | 同名路径 | 新增/改造（持仓入口） |
| `pages/HoldingsBridgePage.tsx` | 同名路径 | 新增/改造（智能评估页） |

**桩文件**（`utils/cn.ts`、`api/index.ts`、`components/common.tsx`）只为让本模块独立自洽；接进真实工程后删除它们，import 路径不用改（工程里都有同名模块）。

路由挂载与跳转链路见 `ROUTING.md`；本模块的整体核查整改见工作区根目录 `系统核查整改与验证报告.md`。

## 2. 打通机制

```
个股栏 EvalToolGrid ──角标── holdings.length ──┐
                      └──点击── openPanel()     ├── 同一个 useHoldingsBridge store
我的持仓 MyHoldingsPanel ──读── holdings/fund ──┘
交易 trade() ──后端返回── refresh() ──> 入口角标与面板卡片同步刷新
```

- 入口角标绑定 `holdings.length`，不再写死数字；
- 任何成交（平仓/做T/增仓/新增）后统一 `refresh()`，两端天然一致；
- 点股票名走 `onSelectStock(code, name)`，与四价榜、临时持仓入口行为一致。

## 3. 后端 API 契约（需在 FastAPI 侧实现）

```
GET  /api/v1/holdings/list
  → { items: RealHolding[], fund: { totalFund, cash, realized } }

POST /api/v1/holdings/trade
  ← { code, kind: 'close'|'t'|'add', source, price, qty, buyBackPrice?, realTradeId?, lockedCode? }
  → { items, fund }   // 返回刷新后的完整账本

POST /api/v1/holdings/add
  ← { name, code, estAmount, quantity }   // estAmount = 买入价 × 数量
  → { items, fund }
```

账本分流（后端务必遵守）：

| source | 平仓 | 增仓 | 做T |
|---|---|---|---|
| `pendingImport` | `unlockStock` | `addTransaction(buy)` | `addTransaction(sell)+addTransaction(buy)` |
| `portfolioBacked` | portfolio 平仓 **+ 联动 `unlockStock` 清理关联 lockedStock** | portfolio 买入 | portfolio sell+buy |

## 4. 红线（既有踩坑复盘）

1. **成本口径**：表单是「买入价（元/股）」，传后端的是 `estAmount = price × qty`，不是单价（曾出「成本变 0.56」BUG）；`isCostAbnormal()` 兜底，异常显示 `⚠ 修正成本`。
2. **三按钮全覆盖**：所有账本来源的卡片都显示平仓/做T/增仓，杜绝「只增不减、卡片消不掉」。
3. **红涨绿跌**：`text-danger`（涨/正）、`text-success`（跌/负），不要用 `text-up/text-down`。
4. **静态发布**：`npm run build` 后执行 `scripts/sync_static.sh` 同步到 `static/`。

## 5. 验证清单

- [ ] 点「持仓」入口 → 面板定位/展开、入口出现「✓已打通」、角标=持仓只数
- [ ] 平仓 → 卡片消失、角标 −1、已实现/现金刷新
- [ ] 做T → 成本下降、数量不变、已实现增加
- [ ] 增仓 → 数量增加、成本加权重算、现金扣减
- [ ] 三种入口（临时确认/新增/锁定导入）的卡都能三操作
- [ ] 点股票名进入个股详情，入口一致
- [ ] 红涨绿跌正确
- [ ] 构建 + `sync_static.sh` 后 `static/` 含新入口

## 6. 免责声明

演示数值仅供参考，不构成投资建议。市场有风险，投资需谨慎。
