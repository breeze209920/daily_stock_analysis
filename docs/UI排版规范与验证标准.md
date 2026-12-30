# UI 排版规范与界面效果验证标准

> 适用范围：`apps/dsa-web`（React 19 + TypeScript + Vite + Tailwind CSS v4）
> 唯一真源：`apps/dsa-web/src/index.css` 的 **DESIGN TOKEN FOUNDATION** 段 + `apps/dsa-web/tailwind.config.js` 的 `extend` 映射 + `apps/dsa-web/src/ui-unified.css` 的**排版规范体系 / 简洁度收敛**执行层。
> 本文件是上述代码规范的人类可读说明与后续界面迭代的统一依据；代码令牌变更时须同步更新本文档。

---

## 1. 规范总原则

1. **单一真源**：所有视觉决策（颜色 / 字体 / 间距 / 圆角 / 阴影 / 动效 / 层级）从 `DESIGN TOKEN FOUNDATION` 取值，禁止在业务代码中写零散 `px`、`#hex`、`z-[9999]`、`text-[10px]` 等任意值。
2. **4px 基线**：所有间距与尺寸以 4px 为最小步进单位；字号收敛到 9 档固定值。
3. **语义优先**：优先用语义类（`text-caption`、`tracking-label`、`rounded-3xl`、`z-toast`、`.ui-type-*`、`.ui-stack-*`），而非数值类。
4. **简洁克制**：单色描边 + 实色底 + 轻投影构成卡片层级；禁止渐变描边、发光、重阴影、无信息量的毛玻璃与高频闪烁。
5. **层级可预期**：交互浮层按固定 z-index 阶梯叠放，杜绝互相覆盖；页面右侧不设常驻悬浮球（入口统一在左侧导航栏）。
6. **棘轮只降不升**：`tests/ui_governance.test.ts` 锁定任意值类 ≤415、视觉令牌类 ≤42、硬编码 hex ≤73，任何改动只允许下降。

---

## 2. 设计令牌标准数值

### 2.1 字体层级（字号 / 行高 / 字重 / 字距）

字号阶梯 **9 档**：`12 / 13 / 14 / 15 / 16 / 17 / 18 / 20 / 22px`（最小可读档 12px，无 8/9/10/11px 碎档）。

| 排版角色 | 组合类 | 字号 | 行高 | 字重 | 字距 | 典型用途 |
|---|---|---|---|---|---|---|
| Display | `.ui-type-display` | 22px (`--font-size-4xl`) | 1.2 tight | 700 | -0.01em | 页面主标题、统计卡大数字 |
| H2 | `.ui-type-h2` | 20px (`--font-size-3xl`) | 1.2 tight | 600 | -0.01em | 区块标题、页眉 H1 |
| H3 | `.ui-type-h3` | 18px (`--font-size-2xl`) | 1.35 snug | 600 | 0 | 面板 / 卡片标题 |
| Title | `.ui-type-title` | 17px (`--font-size-lg`) | 1.35 snug | 600 | 0 | 卡片副标题、强调正文 |
| Body | `.ui-type-body` | 16px (`--font-size-base`) | 1.5 base | 400 | 0 | 正文默认 |
| Sub | `.ui-type-sub` | 15px (`--font-size-sm`) | 1.5 base | 400 | 0 | 卡片副文、按钮文字 |
| Label | `.ui-type-label` | 14px (`--font-size-label`) | 1.5 base | 500 | 0 | 表单标签、表头、默认小字 |
| Caption | `.ui-type-caption` | 13px (`--font-size-caption`) | 1.5 base | 400 | 0 | 密排数字、表格、徽章（`tabular-nums`） |
| Overline | `.ui-type-overline` | 12px (`--font-size-nano`) | 1.2 tight | 600 | 0.16em | 大写分组标签、栏目标题 |

- **行高 4 档**：`--line-height-tight:1.2`（标题/大数字）、`snug:1.35`（卡片标题）、`base:1.5`（正文）、`relaxed:1.65`（长文/Markdown）。
- **字距 5 档**：`--tracking-tight:-0.01em`、`normal:0`、`wide:0.02em`、`label:0.16em`（`tracking-label`，大写分组标签）、`display:0.24em`（`tracking-display`，品牌/装饰副标题）。
- **字重 4 档**：`400 / 500 / 600 / 700`。
- **数字对齐**：所有表格单元格、指标数值、OHLC 读数统一 `font-variant-numeric: tabular-nums lining-nums`（见 `ui-unified.css`）。
- **等宽字体栈**：`--font-mono`（SFMono / Cascadia Code / Roboto Mono / Consolas）。

### 2.2 间距与留白（4px 基线，9 档）

| 令牌 | 数值 | 用途 |
|---|---|---|
| `--space-1` | 4px | 图标-文字、紧贴内边距 |
| `--space-2` | 8px | 标签-标签、行内 gap |
| `--space-3` | 12px | 紧凑卡片内边距 |
| `--space-4` | 16px | 默认卡片内边距、列表行间距 |
| `--space-5` | 20px | 区块垂直间距 |
| `--space-6` | 24px | 区块垂直间距（大） |
| `--space-8` | 32px | 页面段落间距 |
| `--space-12` | 48px | 页面主段落间距 |
| `--space-16` | 64px | Hero / 顶部留白 |

**间距节奏组合类**（`ui-unified.css`）：
- 纵向堆叠：`.ui-stack-xs`（4px）/ `sm`（8px）/ `md`（12px）/ `lg`（16px）
- 行内簇：`.ui-cluster-xs` / `sm` / `md`
- 卡片内边距：`.ui-card-pad`（16px）/ `.ui-card-pad-sm`（12px）
- 区块间距：`.ui-section-gap`（24px）

### 2.3 圆角（8 档）

`--radius-xs:2px`（角标）、`sm:4px`（输入框/小按钮）、`md:6px`（按钮/Tag）、`lg:8px`（卡片/列表项）、`xl:12px`（统一卡片 `--ui-card-radius`）、`2xl:16px`（大卡片）、`3xl:20px`（强调容器上限）、`full:9999px`（圆形/Pill）。
> 已收敛历史碎档 `1.1rem / 1.15rem / 1.35rem / 1.5rem` → `rounded-2xl / rounded-3xl`。

### 2.4 层级（z-index 阶梯，唯一真源）

```
base(0) < dock(40, 移动底栏) < floating(60, 浮动组件)
  < dropdown(1000) < sticky(1100) < drawer(1200, 抽屉/全屏层)
  < modal(1300) < confirm(1350) < popover(1400) < tooltip(1450) < toast(1500)
```
Tailwind 语义类：`z-base / z-dock / z-floating / z-dropdown / z-sticky / z-drawer / z-modal / z-confirm / z-popover / z-tooltip / z-toast`。禁止 `z-[9999]` 等魔法数字。

### 2.5 动效与状态

- 时长：`fast:120ms`（hover/tap）、`base:200ms`（颜色/透明度）、`slow:300ms`（位移）、`slower:450ms`（Drawer/Sheet 入场）。
- 缓动：`standard / decelerated / accelerated / spring`。
- `animate-pulse` 仅用于**加载骨架与实时告警**，不得用于纯装饰；`prefers-reduced-motion: reduce` 下关闭动画与过渡。

### 2.6 表面与信息密度

- 卡片统一：`.terminal-card` / `.dashboard-card` / `.glass-card` / `.ui-metric` = `border-radius:12px` + `1px solid var(--border-default)` + `background: hsl(var(--card))` + `box-shadow: var(--ui-card-shadow)`（`0 1px 2px hsl(220 20% 20% / 0.06)`）；`backdrop-filter:none`，渐变描边伪元素 `::before` 与顶部高光 `::after` 均 `display:none`。
- 信息密度三级：密集数据表用 `caption(13px)` + `space-2` 行距；常规卡片用 `label(14px)/sub(15px)` + `space-4` 内边距；页面区块用 `space-6` 间隔。
- 主内容区桌面端无右侧常驻浮球预留（已移除 `lg:pr-14`），三个浮窗入口集成在左侧导航栏 `.ui-shell-rail` 中。

---

## 3. 对齐与响应式规则

1. **栅格与对齐**：页眉采用「左标题区 + 右操作区」两端对齐（`flex justify-between`），操作区 `flex-wrap` 不被挤压；表格数值右对齐或等宽对齐；卡片内所有元素沿 4px 基线左缘对齐。
2. **断点**：`sm:640px` / `md:768px` / `lg:1024px`；桌面侧栏 ≥`lg` 显示（宽 64px rail），`<lg` 走移动底栏 + 抽屉菜单。
3. **滚动根**：仅 `data-scroll-root` 标记的元素（`main`、首页 dashboard section、聊天消息 viewport）参与全局滚动与滚动锁；「回到顶部」滚动全部滚动根。
4. **安全区**：贴底元素统一 `.dock-safe-bottom`（避让 4rem 底栏 + `env(safe-area-inset-bottom)`，`lg:` 回落 1.25rem）；浮窗面板 `.widget-panel-left` 桌面锚定左栏右缘 `left:76px`，移动端贴底。
5. **横向滚动**：宽表外层 `overflow-x-auto` + `.table-min-w-sm/md/lg`（320/640/720px）；聊天正文表格 `.chat-prose table` 允许横向滚动；**任何尺寸下 `documentElement.scrollWidth === innerWidth`**。
6. **热区**：移动端交互控件 ≥44px 热区，密集导航/分组 tab 用 `data-compact` 豁免。

---

## 4. 简洁度红线（禁止项）

| 禁止 | 替代 |
|---|---|
| 渐变描边、顶部高光伪元素 | 单色 1px 描边 |
| 发光阴影（`glow-*`）、重阴影（`shadow-soft-card-strong`） | `--ui-card-shadow` / `shadow-soft-card` |
| 高不透明卡片上的 `backdrop-blur-sm` | 实色 `bg-card` |
| 装饰性 `animate-pulse` | 静态样式（仅加载态/告警保留 pulse） |
| 零散 `rounded-[1.1~1.5rem]` | `rounded-2xl` / `rounded-3xl` |
| 零散 `tracking-[0.16~0.3em]` | `tracking-label` / `tracking-display` |
| 零散 `leading-[1.15/1.35rem]` | `leading-snug` / `leading-relaxed` |
| `text-[10px]` 等任意字号 | `--font-size-*` 9 档语义类 |
| `z-[9999]` / `z-[10000]` | `z-*` 语义类 |
| 页面右侧常驻悬浮球 | 左侧导航栏 `.ui-shell-nav-item` 入口 |

---

## 5. 界面效果验证标准

### 5.1 自动化门禁（每次改动必过）

| 检查 | 命令 | 通过标准 |
|---|---|---|
| TypeScript | `npx tsc -p tsconfig.app.json --noEmit` | 0 错误 |
| ESLint | `npx eslint <改动文件>` | 0 error |
| UI 治理门禁 | `npx vitest run tests/ui_governance.test.ts` | 5 passed（任意值类 ≤415、视觉令牌类 ≤42、hex ≤73，只降不升） |
| 全量单测 | `npx vitest run` | 0 failed |
| 生产构建 | `npm run build` | 成功，新增语义类在产物 CSS 中生成 |
| 部署同步 | `bash scripts/sync_static.sh` | 闭包校验 OK（`static-stage/` → 8000 端口读取的 `static/`） |
| 令牌漂移审计 | `python scripts/audit_ui_tokens.py` | 观测趋势不上升 |

### 5.2 人工 / 浏览器多尺寸验收清单

在 `desktop 1440×900`、`tablet 1024×768`、`mobile 390×844` 三档分别检查：

- [ ] **无横向溢出**：`document.documentElement.scrollWidth === window.innerWidth`（含首页、工具页、设置页、聊天页、宽表）。
- [ ] **字体层级**：同屏不超过 3 级字号；标题/正文/辅助文字层次分明；无 12px 以下文字。
- [ ] **间距一致**：同组卡片 `padding`/`gap` 一致，垂直节奏来自 4px 基线；相邻区块留白均匀，无拥挤或松散。
- [ ] **表面简洁**：卡片为实色单描边 + 轻投影；无渐变描边、高光线、发光、无效毛玻璃。
- [ ] **对齐规整**：页眉操作区两端对齐不折行挤压；表格数字等宽对齐；卡片内容左缘对齐。
- [ ] **层级正确**：抽屉 > 浮标 > 底栏；Tooltip > Popover > Modal > 确认框 > 抽屉；无浮层互相遮挡。
- [ ] **入口收敛**：页面右侧无常驻悬浮球；今日优选 / 权重趋势 / 智能助手入口在左侧导航栏；展开面板桌面锚定左栏右缘 `left:76px`、移动端贴底。
- [ ] **安全区与热区**：贴底元素避让移动底栏与系统安全区；移动端按钮热区达标。
- [ ] **动态与无障碍**：键盘焦点可见（`:focus-visible`）；`prefers-reduced-motion` 下无动画；`aria-label` / `role` 完整。

### 5.3 视觉验收基线数值（本轮优化后实测）

| 指标 | 优化前 | 优化后 |
|---|---|---|
| 任意值 Tailwind 类（审计口径） | 418 处 / 126 文件 | **388 处 / 116 文件** |
| 视觉令牌任意值类（审计口径） | 44 处 / 25 文件 | **14 处 / 9 文件** |
| `.dashboard-card` 渐变描边 / 高光 / 毛玻璃 | 启用 | 全部关闭（实色单描边 + 12px 圆角） |
| 三尺寸横向溢出 | 0 | 0 |
| 全量单测 | 287 文件 / 2795 passed | 287 文件 / 2795 passed |

> 截图证据：本环境无浏览器自动化持续集成，建议后续 PR 附首页、工具页、设置页、移动端抽屉的前后对比截图（`desktop/tablet/mobile` 三档）。

---

## 6. 迭代落地指引

新增或修改界面时：
1. 先从 `DESIGN TOKEN FOUNDATION` 选字号/行高/间距/圆角/层级令牌；
2. 文本用 `.ui-type-*` 排版角色，容器用 `.ui-stack-*` / `.ui-cluster-*` 间距节奏；
3. 卡片用 `.terminal-card` / `.dashboard-card` / `.ui-metric`，不要自造渐变/阴影/毛玻璃；
4. 浮层用 `AnchoredPortal` + `z-*` 语义类 + `useFocusTrap`；
5. 提交前跑 §5.1 全部门禁；若门禁因新增任意值类失败，优先把它上升为 CSS 语义类而非调高基线。
