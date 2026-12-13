# Agent Skills 实时推理中枢 · 动画模块接入说明

本文说明首页「AGENT SKILLS · 实时推理中枢」大屏的架构、总动画、路由接口打通方式与验证要求。
适用于需要复用该大屏、新增系统路由或修改其行为的前端开发者。

## 0. 文件结构

| 文件 | 职责 |
| --- | --- |
| `components/home/AgentTradingScene.tsx` | React 外壳：DOM 叠层、工作台、Agent 单元页、单 rAF 生命周期 |
| `components/home/agentSceneRenderer.ts` | 纯 canvas 渲染层：语义色板、渐变、几何、命中测试、全部绘制 |
| `components/home/hubRoutes.ts` | **路由中枢注册表**：前端路由 ↔ 主接口端点 ↔ 业务域（纯数据 + 纯函数） |
| `components/home/useHubRouteStatus.ts` | 批量轻量 GET 探测，聚合每个路由接口的连通状态 |
| `contexts/ReasoningHubContext.tsx` | 全局单条 WebSocket / 能力清单 / 天气（未改动） |
| `api/kline.ts` · `hooks/useMonitorAgents.ts` | 上证指数日线 / 多因子 Agent 链路 |
| `hooks/useInViewport.ts` | 视口判定 |
| `pages/HomePage.tsx` | 当前挂载点（仅 `/` 路由） |

---

## 1. 模块定位

`AgentTradingScene` 是首页顶部常驻的「一人一桌一电脑」大屏。画面主体是一张 `<canvas>`，
桌子、人物、一台显示器常驻；账号铭牌、中枢/天气状态为 DOM 叠层。

**重构前**：27s 循环在「全屏交易大屏 A」与「一人一桌一电脑 B」之间来回推拉镜头，
中枢环上只有 9 个写死的 Agent 演示节点，与系统真实路由 / 接口没有联动。

**重构后**：
- **「一人一桌一电脑」是唯一原型**，不再有场景切换、镜头拉远 / 推回、过渡段叠影。
- **显示器本身就是中枢**：左侧是系统全部真实路由接口矩阵，右侧是系统核心
  （在线率 / 中枢 WS / Agent / 行情 / 共识分数）+ 迷你 K 线；顶部 tab 可切到
  9 个 Agent 推理单元环。
- **总动画**是一条连续、低频、语义化的巡检动画（见 §2），由真实数据驱动。
- **路由接口打通**：每个节点对应一个真实前端路由 + 一个真实后端端点；
  颜色来自轻量 GET 探测；点击节点或工作台条目直接打开对应路由（见 §5）。

模块不产生业务数据，只消费上游状态；行情 / 链路 / 探测失败时静默降级，不阻塞页面其它模块。

---

## 2. 总动画（单一场景，无时间线切换）

| 动画 | 驱动 | 说明 |
| --- | --- | --- |
| 镜头微推 | `t` | 幅度 0.4%，只消除完全静止的贴图感，**不是场景切换** |
| 人物呼吸 / 铭牌浮动 | `t` | 亚像素级正弦位移 |
| 屏幕扫描光带 | `t` | 低频横移，表达「系统在持续巡检」 |
| 路由节点巡检高亮 | `focus = floor(t / 1.8) % N` | 高亮框逐个走过真实路由；只有探测在线的节点才用绿色点亮 |
| 状态脉冲 | 真实状态 | 异常 / 离线节点低频呼吸；未探测保持静态 |
| 数据粒子 | 在线率 | 从屏幕流向人物，在线率越高越密，表达「系统把结论交给人」 |
| 数据变化闪入 | 数据签名 | 行情 / 预测 / 探测结果变化时才闪一次，演示循环不误闪 |

时钟 `clock` **自累加可见帧间隔**，不使用 rAF 绝对时间戳：

```ts
const elapsed = lastFrameTs ? (timestamp - lastFrameTs) / 1000 : 0.016;
lastFrameTs = timestamp;
const dt = Math.min(0.06, Math.max(0, elapsed));
clock += dt;
```

因此切走标签页再回来不会跳相位。旧版 `LOOP_SECONDS / PULL_START / PUSH_START` 已全部移除。

---

## 3. 播放调度与状态机

动画只有一个 `requestAnimationFrame` 循环，是否播放由 `syncPlayback()` 单点裁决：

1. 未处于静态降级（`staticMode === false`）
2. 系统未开启「减少动态效果」（`prefers-reduced-motion` 不为 `reduce`）
3. 画布已进入视口（`useInViewport` 的 `inView === true`）
4. 标签页可见（`document.visibilityState !== 'hidden'`）

| 状态 | 行为 |
| --- | --- |
| 连续播放 | 四项全满足 → 每帧 `render()`，推进时钟与巡检相位 |
| 暂停 | 标签页隐藏 → 取消 rAF；时钟停止累加 |
| 静态帧 | 未进视口 / 减少动态 → 只画一帧 |
| 恢复 | 重置帧间隔计时后重新起播，从原相位继续 |

生命周期：挂载 → `applySceneTheme` → `buildGradients`（一次）→ `resize` → 补静态帧 →
注册 `visibilitychange` / `matchMedia('change')` → `syncPlayback()`；卸载移除全部监听并停帧。
主题切换（`isLight` 变化）重建调色板与渐变，循环按新主题重启。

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

- 组件内部使用 `useNavigate()`，因此外层必须处于 Router 上下文（首页即如此）。
- `workbench` 常驻挂载，收起时用 CSS 隐藏，不卸载内部数据面板。
- 环境信息由 `useOptionalReasoningHub()` 提供；无 Provider 时安全降级，不抛错。

### DOM 契约（测试与验收依赖）

`role="img"` canvas、`scene-workbench-open` / `scene-workbench-panel` / `scene-workbench-close`、
`scene-hub-route-matrix` / `scene-hub-route-<key>` / `scene-hub-route-refresh`、
`scene-agent-page` / `scene-agent-back` / `scene-agent-run`、右下角「推理中枢 · 状态」胶囊。

---

## 5. 路由接口打通（`hubRoutes.ts` + `useHubRouteStatus.ts`）

### 5.1 单一真源

`HUB_ROUTES` 登记了系统 **18 条真实业务路由**（`app/navigation.ts` 的 8 条 +
`pages/tools/toolRegistry.tsx` 的 10 条；不含开发预览页、重定向别名、404）。每条包含：

| 字段 | 含义 |
| --- | --- |
| `key` / `label` / `group` | 稳定键 / 画布短名 / 5 个业务域之一 |
| `path` | 前端路由；点击节点 `navigate(path)` |
| `endpoint` | 该路由的主接口，工作台展示用 |
| `probe` | 轻量 GET 探测路径；主接口是 POST / 需参数 / 较重时换同模块只读 GET |
| `hint` | 一句话职责 |

`probe === null` 表示该路由没有合适的轻量 GET（如回测、服务器目录）：
状态显示「已登记」，**不假装在线**，也不进在线率分母。
`__tests__/hubRoutes.test.ts` 会拦截「有路由但没登记」的孤儿页，以及编造的端点。

### 5.2 状态探测

`useHubRouteStatus()` 一批 `Promise.allSettled` 打完所有 `probe`：

| 项目 | 策略 |
| --- | --- |
| 请求 | `apiClient.get(probe, { silent: true, timeout: 3500 })`，不弹全局断网提示 |
| 触发 | 挂载即跑；可见时每 90s；后台停留超一个周期切回时补探；工作台「重新探测」手动触发 |
| 状态 | 2xx → `ok`；401/403 → `auth`；其它 4xx/5xx → `degraded`；网络/超时 → `offline` |
| 汇总 | `summarizeHubRoutes()` 给出 `online / probed / ratio`，驱动核心圆与 HUD 文案 |
| 降级 | `VITE_STATIC_DATA=1` 静态部署禁用探测；`runningRef` 防重入；卸载后不 setState |
| 事件 | 手动刷新 `pushEvent('路由中枢 · 重新探测', …)` 登记到中枢流水 |

### 5.3 双端呈现（同一份数据）

- **画布**：显示器左侧 3×6 路由矩阵，节点颜色 = 真实状态；巡检高亮逐个走过；点击跳路由。
- **DOM 工作台**：`HubRouteMatrix` 按业务域分组列出路由名、真实端点、状态、耗时；
  名称是按钮，键盘可达，点击同样跳路由。画布不可用时功能不丢失。

### 5.4 新增系统路由怎么做

1. 在 `app/navigation.ts` 或 `pages/tools/toolRegistry.tsx` 登记入口（照既有流程）。
2. 在 `HUB_ROUTES` 补一条，填真实 `endpoint` 与 `probe`；没有轻量 GET 就填 `null`。
3. 跑 `hubRoutes.test.ts` —— 覆盖校验会强制两端对齐。
4. 画布矩阵自动按 3 列重排，工作台自动按域分组，无需改绘制代码。

---

## 6. 其余数据来源与降级

| 数据 | 来源 | 刷新策略 | 失败降级 |
| --- | --- | --- | --- |
| K 线 | `klineApi.getMultiPeriodKLine('SH000001', { periods:['day'], fast:true, fullHistory:true })` | 挂载即取，可见时 60s | 内置确定性演示序列，页脚如实标注 |
| Agent 链路 | `useMonitorAgents(INDEX_CODE)` | hook 自身调度 | 回落演示状态 / 共识显示「—」 |
| 中枢连接 | `ReasoningHubContext`（单条 WS） | 服务端推送 | 显示「离线 / 握手中」 |
| 天气 | 同上 / `getCurrentWeather` 兜底 | 推送 + 5min HTTP | 「天气 · 待接入」 |
| 次日预测 | Agent 链路输出 | 随链路更新 | 四价不全不画预测 |

所有上游写入 `ref`，逐帧读取；数据变化不重建 rAF 循环。

---

## 7. 性能与兼容约束

- **单循环**：全画面一个 rAF，不产生 React 每帧 `setState`。
- **渐变只建一次**：按 1280×560 虚拟坐标一次性创建，每帧只做 `transform + draw`。
- **DPR 上限 2**：`Math.min(2, window.devicePixelRatio)`。
- **显式停帧**：隐藏标签页取消 rAF；未进视口 / 减少动态只画静态帧。
- **主题安全**：亮色用独立 `LIGHT_SURFACE` 面板色，不做 HSL 反相。
- **无 2D 上下文**：`getContext('2d')` 返回 `null` 时直接返回（jsdom / 低端环境不白屏）。
- **颜色统一走语义色板**：`applySceneTheme` 整体替换，面板色走 `sf()`，叠加走 `tint()` / `glowBlend()`。

---

## 8. 接入方式

### 8.1 直接使用（推荐）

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

要求外层容器有确定宽高；组件需处于 Router 上下文（用到 `useNavigate`）。

### 8.2 在其它路由复用

1. 确保应用已包裹 `ReasoningHubProvider`（当前在 `App.tsx` 的 `AppContent` 内）与 Router。
2. 组件进入视口才开始连续播放，离开视口 / 路由卸载自动停帧，无需手动清理。
3. 多实例各自拥有 canvas 与 rAF，共用同一条 WebSocket；路由探测同样是每个实例一批，
   同页多实例时建议只在一个实例上挂工作台。

### 8.3 新增视觉元素

- 新增逐帧动画只在 `render()` / `drawScene()` 内追加纯绘制逻辑，不引入 React 状态。
- 尺寸 / 位置常量放在 `agentSceneRenderer.ts` 顶部虚拟坐标常量区，避免散落魔法数。
- 命中区若可点击，同步导出几何常量供集成测试按真实坐标点击。

---

## 9. 测试与验证

```bash
cd apps/dsa-web

npx tsc --noEmit -p tsconfig.app.json
npx eslint src/components/home/AgentTradingScene.tsx src/components/home/agentSceneRenderer.ts \
  src/components/home/hubRoutes.ts src/components/home/useHubRouteStatus.ts

npx vitest run src/components/home/__tests__/hubRoutes.test.ts \
  src/components/home/__tests__/AgentTradingScene.test.tsx \
  src/pages/__tests__/HomePage.test.tsx

npx playwright test e2e/agent-scene-acceptance.spec.ts
npm run build
```

测试约束：
- jsdom 没有真实 2D 上下文，`getContext` 返回 `null`，用例只验证 DOM 契约与降级不抛错。
- **任何渲染本组件的测试都必须 mock `useHubRouteStatus`**，否则 jsdom 里 axios 会发
  16 个真实请求把 vitest 拖挂（`AgentTradingScene.test.tsx`、`HomePage.test.tsx` 均已处理）。
- `IntersectionObserver` / `requestAnimationFrame` 在 `setupTests.ts` 中有确定性替身。

---

## 10. 排障

| 现象 | 排查方向 |
| --- | --- |
| 画面停在静态帧 | 检查 `prefers-reduced-motion`、标签页是否可见、画布是否在视口内 |
| 亮色主题发白 | 面板色是否误用暗色值；必须走 `LIGHT_SURFACE` |
| 画布 1px 高 | 外层容器没有确定高度 |
| 路由节点全灰 | `useHubRouteStatus` 是否被 mock / 静态模式 / 首次探测未完成 |
| 新增路由没出现在中枢 | `HUB_ROUTES` 未登记；跑 `hubRoutes.test.ts` 覆盖校验 |
| 点击节点没跳转 | 是否处于 Router 上下文；tab 是否切到了「Agent 链路」视图 |
| 出现多条 rAF 链 | 确认只有 `syncPlayback()` 一个入口调用 `startLoop()` |
| 单测挂起 | 是否忘了 mock `useHubRouteStatus` |

---

## 11. 回滚

本模块由 4 个文件组成；回滚需同时恢复：
`AgentTradingScene.tsx`、`agentSceneRenderer.ts`（新增，删除）、
`hubRoutes.ts`（新增，删除）、`useHubRouteStatus.ts`（新增，删除），
以及测试 / e2e / 文档中的对应断言。不涉及后端、API Schema 或数据库变更。
