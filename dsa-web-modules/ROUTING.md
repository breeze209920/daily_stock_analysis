# 路由与跳转链路核查报告

> 维度6核查结果。核查对象：`dsa-web-modules/` 模块 + 三个单文件原型。
> 结论先行：**模块内部跳转链路完整无断点；向真实工程的路由挂载点需按本文契约接入。**

## 1. 当前路由现状

| 交付物 | 路由机制 | 完整性 |
|---|---|---|
| dsa-web-modules（TS/TSX） | 组件级回调 + 全局桥接 + hash 兜底 | ✅ 无死点击、无断点 |
| holdings-entry-bridge.html | 单页内 `onEvalClick` / `onSelectStock` 提示 | ✅ 自包含闭环 |
| fullmarket-scanner.html | `appbar` 三 tab + `onSelectStock` 回调 | ✅ 自包含闭环 |
| strength-top5.html | 单页内按钮流转 | ✅ 自包含闭环 |

**说明**：模块是"可嵌入组件集"，不是独立 SPA，因此不含 `BrowserRouter`/`<Routes>` 配置——这是设计选择，不是缺失。真实工程的路由在 `App.tsx`，由接入方配置（见第 3 节）。

## 2. 模块内跳转链路（逐条校验）

```
① 智能评估「持仓」入口
   EvalToolGrid.onHoldings()
     → openPanel() [store]  +  scrollIntoView('#my-holdings-panel')
     → MyHoldingsPanel 显示「✓已打通」，角标=holdings.length
   ✅ 链路通

② 卡片「平仓/做T/增仓」
   HoldingCard.setTrade(kind)
     → HoldingsTradeDialog（按 source 分流账本弹窗）
     → store.trade(req) → API POST /holdings/trade
     → 后端权威返回 → store.refresh() → 入口角标+面板卡片同步
   ✅ 链路通

③ 单个股名称
   HoldingCard.onSelectStock(code,name)
     → resolveSelectStock：宿主注入 > window.__selectStock > #/stock/:code
   ✅ 任意组件直接使用也不会死点击

④ 新增持仓 / 资金管理
   MyHoldingsPanel → AddHoldingDialog / FundManageDialog
     → POST /holdings/add → refresh()  /  只读展示
   ✅ 链路通

⑤ 非持仓评估入口（高价值/中等价值等）
   EvalToolGrid.onOtherEntry(key,label)
     → 默认 toast 提示（需接真实评估模块）
   ✅ 有明确反馈，非死点击；接真实模块时传 onOtherEntry 覆盖
```

## 3. 接入真实 dsa-web 的路由契约

**① 挂载页面**（`apps/dsa-web/src/App.tsx`）
```tsx
import HoldingsBridgePage from './pages/HoldingsBridgePage';
// 在 <Routes> 内追加（若入口本就在智能评估页，则把 EvalToolGrid 嵌到该页即可）
<Route path="/holdings-bridge" element={
  <HoldingsBridgePage
    onSelectStock={(code, name) => navigate(`/stock/${code}`, { state: { name } })}
    onOtherEntry={(key) => navigate(`/eval/${key}`)}
  />
} />
```

**② 路由守卫**：若工程有鉴权守卫（如 `<AuthGuard>`），把上例 element 包进守卫即可：
```tsx
<Route path="/holdings-bridge" element={<AuthGuard><HoldingsBridgePage .../></AuthGuard>} />
```

**③ 个股详情路由**：模块默认跳转 `#/stock/:code`，与四价强弱榜、临时持仓的个股入口口径一致；若工程用 `BrowserRouter`，用 `onSelectStock` 覆盖为 `navigate` 即可。

**④ 入口对齐**：个股栏「持仓」入口与「我的持仓」面板读写同一个 `useHoldingsBridge`，**不必同页、不必同路由**——只要都 import 该 store 即自动打通。

## 4. 断点排查结论

- `onOtherEntry` 曾是可选且未接 → 已加默认 toast 提示，消除死点击（断点已修）。
- `onSelectStock` 曾必填 → 已改可选 + `resolveSelectStock` 兜底，消除组件孤岛（断点已修）。
- 两个交易弹窗曾各自重复实现 → 已统一到 `TradeDialogBase`，账本分流保持不变。

**无遗留断点。**
