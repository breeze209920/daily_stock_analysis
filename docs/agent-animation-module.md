# Agent Skills 实时推理中枢 · 动画模块接入说明

本文说明首页「AGENT SKILLS · 实时推理中枢」动画模块的架构、播放调度、接入方式与验证要求。
适用于需要复用该大屏、或修改其动画行为的前端开发者。

- 模块文件：`apps/dsa-web/src/components/home/AgentTradingScene.tsx`
- 数据来源：`apps/dsa-web/src/contexts/ReasoningHubContext.tsx`（未改动）、`apps/dsa-web/src/api/kline.ts`、`apps/dsa-web/src/hooks/useMonitorAgents.ts`
- 视口判定：`apps/dsa-web/src/hooks/useInViewport.ts`
- 当前挂载点：`apps/dsa-web/src/pages/HomePage.tsx`（仅 `/` 路由）

---

## 1. 模块定位

`AgentTradingScene` 是首页顶部常驻的「智能体盯盘大屏」。画面主体为一张 `<canvas>`，账号铭牌、中枢/天气/爬虫状态为 DOM 叠层。
它同时承载两类信息：

1. **视觉叙事**：一条 27 秒循环的镜头时间线，在「全屏交易大屏」与「一人一桌一电脑」两个场景间平滑推拉。
2. **真实业务状态**：10 个 Agent 单元的链路结果、上证指数日线、推理中枢长连接、天气与爬虫状态。

模块不产生业务数据，只消费上游状态；行情或链路失败时保留演示序列，不阻塞页面其它模块。

---

## 2. 时间线结构

| 时间区间 | 画面 | 说明 |
| --- | --- | --- |
| 0–12s | 场景 A：全屏交易大屏 | 实时 K 线 + Agent 节点 + 粒子/脉冲联动 |
| 12–15.5s | 镜头拉远 | 大屏内容收进显示器，房间/桌面/人物淡入 |
| 15.5–24s | 场景 B：一人一桌一电脑 | 屏幕内呈现完整 K 线界面，数据粒子从屏幕流向人物 |
| 24–27s | 推回全屏 | 无缝接回场景 A |

时间线由 `LOOP_SECONDS` / `PULL_START` / `PULL_END` / `PUSH_START` / `PUSH_END` 常量控制。
场景切换比例通过 `easeInOut` 缓动计算，过渡段由 `drawTransition` 统一绘制，避免两个场景各自淡入淡出造成叠影。

---

## 3. 播放调度与状态机

动画只有一个 `requestAnimationFrame` 循环。是否播放由 `syncPlayback()` 单点裁决，满足全部条件才运行：

1. 未处于静态降级（`staticMode === false`）
2. 系统未开启「减少动态效果」（`prefers-reduced-motion` 不为 `reduce`）
3. 画布已进入视口（`useInViewport` 的 `inView === true`）
4. 标签页可见（`document.visibilityState !== 'hidden'`）

### 3.1 状态与触发条件

| 状态 | 进入条件 | 行为 |
| --- | --- | --- |
| 连续播放 | 以上四项全部满足 | 每帧 `render(timestamp)`，推进时钟与粒子 |
| 暂停 | 标签页隐藏 | `stopLoop()` 取消 rAF；时钟停止累加 |
| 静态帧 | 首次未进视口 / 系统减少动态 | 只调用一次 `drawStaticFrame()`，画 6.2s 处场景 A |
| 恢复 | 标签页可见 / 关闭减少动态且已在视口 | 重置帧间隔计时后重新起播，从原相位继续 |

### 3.2 动画时钟

时钟 `clock` **只累加可见帧的间隔**，不使用 rAF 的绝对时间戳：

```ts
const elapsed = lastFrameTs ? (timestamp - lastFrameTs) / 1000 : 0.016;
lastFrameTs = timestamp;
const dt = Math.min(0.06, Math.max(0, elapsed));
clock = (clock + dt) % LOOP_SECONDS;
```

因此切走标签页再回来时，页面不会突然跳到场景 B 或过渡段中间；`startLoop()` 会把 `lastFrameTs` 归零，恢复首帧只推进 16ms。

### 3.3 生命周期

- 挂载：`resize()` → 构建渐变（一次）→ 若静态则补一帧 → 注册 `visibilitychange` 与 `matchMedia('change')` 监听 → `syncPlayback()`。
- 卸载（含路由切换）：`stopLoop()` → `disconnect()` ResizeObserver → 移除全部监听。
- 主题切换（`isLight` 变化）：重建调色板与渐变，循环按新主题重启。

---

## 4. Props 契约

```ts
export interface AgentTradingSceneProps {
  className?: string;
  operatorName?: string;     // 账号名，缺省「访客」
  operatorTier?: string;     // 权益等级，缺省「本地账户」
  operatorBinding?: string;  // 设备绑定状态，缺省「未绑定设备」
  workbench?: ReactNode;     // 折叠工作台内容（中枢/天气/系统控制）
  workbenchOpen?: boolean;   // 工作台展开态；缺省由组件内部管理
  onToggleWorkbench?: () => void;
}
```

- `operatorName` / `operatorTier` / `operatorBinding` 只用于 canvas 内的操作员铭牌，不额外渲染 DOM 卡片（避免与页面其它位置重复）。
- `workbench` 常驻挂载，收起时用 CSS 隐藏，不卸载内部数据面板。
- 环境信息（中枢状态、天气、爬虫阶段）由 `useOptionalReasoningHub()` 提供；无 Provider 时安全降级，不抛错。

---

## 5. 数据来源与降级

| 数据 | 来源 | 刷新策略 | 失败降级 |
| --- | --- | --- | --- |
| K 线 | `klineApi.getMultiPeriodKLine('SH000001', { periods:['day'], fast:true, fullHistory:true })` | 挂载即取，页面可见时每 60s | 保留内置确定性演示序列，底部如实标注数据来源 |
| Agent 单元 | `useMonitorAgents(INDEX_CODE)` | 由 hook 自身调度 | `agents.run` 为空时回落演示状态 |
| 中枢连接 | `ReasoningHubContext`（单条 WebSocket） | 服务端推送 / 60s 天气兜底 | 天气失败静默，连接状态显示「离线/握手中」 |
| 次日预测 | Agent 链路输出 | 随链路结果更新 | 四价不全时不画预测蜡烛 |

所有上游数据写入 `ref`，逐帧读取；数据变化不会重建 rAF 循环。

---

## 6. 性能与兼容约束

- **单循环**：全画面一个 rAF，不产生 React 每帧 `setState`。
- **渐变只建一次**：按 1280×560 虚拟坐标一次性创建，每帧只做 `transform + draw`。
- **DPR 上限 2**：`Math.min(2, window.devicePixelRatio)`，兼顾清晰度与显存。
- **显式停帧**：隐藏标签页取消 rAF；未进视口 / 减少动态只画静态帧。
- **主题安全**：亮色主题使用独立面板色值，不做 HSL 反相，避免白底泛白。
- **无 2D 上下文**：`getContext('2d')` 返回 `null` 时直接返回，不抛错（保证 jsdom 与低端环境不白屏）。

---

## 7. 接入方式

### 7.1 直接使用（推荐）

```tsx
import { AgentTradingScene } from '../components/home/AgentTradingScene';

<AgentTradingScene
  operatorName={operatorName}
  operatorTier={operatorTier}
  operatorBinding={operatorBinding}
  workbench={<ReasoningHubPanel />}
  workbenchOpen={workbenchOpen}
  onToggleWorkbench={toggleWorkbench}
/>
```

要求外层容器有确定的宽高（canvas 通过 `getBoundingClientRect()` 计算缩放）；容器无高度时画布会退化为 1px。

### 7.2 在其它路由复用

1. 确保应用已包裹 `ReasoningHubProvider`（当前在 `App.tsx` 的 `AppContent` 内）。
2. 组件进入视口才开始连续播放，离开视口/路由卸载自动停帧，无需手动清理。
3. 若同一页面需要多个实例，请各自独立挂载；每个实例拥有自己的 canvas 与 rAF，但共用同一条 WebSocket。

### 7.3 新增视觉元素

- 颜色统一走语义色板（`DARK_PALETTE` / `LIGHT_PALETTE`），面板色走 `sf()`，半透明叠加走 `tint()` 与 `glowBlend()`。
- 新增逐帧动画时只在 `render()` 内追加纯绘制逻辑，不要引入 React 状态。
- 新增尺寸/位置常量放在文件顶部的虚拟坐标常量区，避免散落魔法数。

---

## 8. 测试与验证

```bash
cd apps/dsa-web

# 类型检查
npx tsc --noEmit -p tsconfig.json

# 改动文件 lint
npx eslint src/components/home/AgentTradingScene.tsx

# 动画模块单测
npx vitest run src/components/home/__tests__/AgentTradingScene.test.tsx

# 首页集成测试
npx vitest run src/pages/__tests__/HomePage.test.tsx

# 生产构建
npm run build
```

测试约束：

- jsdom 没有真实 2D 上下文，`getContext` 返回 `null`，用例只验证 DOM 契约与降级不抛错。
- `requestAnimationFrame` 在 `setupTests.ts` 中被替换为 `setTimeout` 版替身，避免假时钟跨用例残留。
- `IntersectionObserver` 同样被替换为「observe 即命中」的替身，保证动画模块在测试里能进入播放分支的前置条件。

---

## 9. 排障

| 现象 | 排查方向 |
| --- | --- |
| 画面停在静态帧 | 检查 `prefers-reduced-motion`、标签页是否可见、画布是否在视口内 |
| 切回标签页后场景跳变 | 确认 `clock` 使用的是自累加而非绝对时间戳，且 `startLoop` 重置了 `lastFrameTs` |
| 亮色主题发白 | 检查是否误用了暗色面板色；面板色必须走 `LIGHT_SURFACE` |
| 画布 1px 高 | 外层容器没有确定高度 |
| 数据结构异常导致不绘制 | 确认写入了 `sceneDataRef`，且 `barsToScene` 返回非空 |
| 出现多条 rAF 链 | 确认只有 `syncPlayback()` 一个入口调用 `startLoop()` |

---

## 10. 回滚

本模块为单文件实现，回滚只需恢复 `AgentTradingScene.tsx` 上一版本，并同步回滚其单测断言。
不涉及后端、API、Schema 或数据库变更。
