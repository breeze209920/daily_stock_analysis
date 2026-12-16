# 全系统 UI 界面全面打磨报告

日期：2026-12-16
范围：4 个可运行界面原型 + 1 套 TSX 生产组件
核心约束：**保持紧凑简洁、干净规整，不删除或移除任何现有功能模块与操作入口**

---

## 一、统一设计 Token（四页共用一套规范）

打磨前四个页面各自为政：字体栈不一致、字号层级混乱（h1 19/20/21/22px）、圆角 9~15px 混用、间距 7~15px 随意。本次统一为一套 token：

| 类别 | 统一规范 |
|---|---|
| 字体栈 | `--font`（系统字体栈）、`--mono`（等宽数字）全系统统一 |
| 圆角刻度 | `--r-xs:5px / --r-sm:7px / --r-md:10px / --r-lg:13px / --r-xl:15px` |
| 间距刻度 | `--sp-1:4px / --sp-2:8px / --sp-3:12px / --sp-4:16px` |
| 字号层级 | h1=20px, 标题=15px, 名称=16px, 正文=14px, 说明=13px, 标签=11~12px |
| 涨跌色 | `--up:#f0524d`（红涨）/ `--down:#2fbf7a`（绿跌），全页一致，未改 A 股口径 |
| 组件规范 | 按钮/徽标/卡片/表格/输入/空态统一 padding、圆角、边框、hover 态 |

TSX 生产组件使用 Tailwind 语义 token（`gap-2/3/4`=8/12/16px、`rounded-lg/xl`、`text-xs/sm/base/lg`），与上述刻度天然对齐，样式体系保持一致。

---

## 二、逐页排版与问题修复

### 1. hub.html（统一入口）
- 顶栏、hero、模块卡片网格、运行说明区重新对齐；四张模块卡等高、底部「进入→」操作行齐平。
- 模块说明 `min-height` 收敛，消除高度参差造成的错位留白。
- 组合决策页表单行、统计条、表格统一间距。

### 2. fullmarket-scanner.html（全量扫描）
- 6 步流程条、5 项统计卡、筛选器、信号卡片网格全部统一圆角与间距。
- 卡片内「预测高/低/收/现价/置信度」五列严格对齐；价位条、指标行、触发分右对齐。
- 修复：**媒体查询层叠顺序问题**——原 `.appbar` 主定义写在 media query 之后，导致移动端 tab 的紧凑样式被覆盖失效；本次将主定义前置、media query 置底，响应式恢复正常。

### 3. strength-top5-temp-holdings.html（强度前5临时持仓）
- 修复：**流程箭头被裁剪**——原 `.step` 设 `overflow:hidden` 且箭头伪元素定位在框外 `right:-9px`，箭头被裁掉看不见；移除裁剪并调整定位，STEP 流程箭头正常显示。
- 四列统计卡、临时持仓卡四列指标、金额/数量输入区、确认按钮整齐对齐；状态徽标统一靠右。

### 4. holdings-entry-bridge.html（我的持仓）
- 修复：**`.empty` 空态样式未定义**——原代码使用 `.empty` 类但样式表里没有定义，空持仓提示会失去样式；已补齐。
- 修复：「✓ 已打通」浮标原定位在卡片外下方（`bottom:-7px`）易与下一行重叠，改为卡片内右下角锚定，消除重叠。
- 智能评估 5×2 入口网格、角标、持仓卡四列数据、四价预测区间游标、持仓判断区统一对齐。
- 弹窗、tooltip、说明区间距规范化。

### 5. TSX 生产组件
- `common.tsx` 的 `Button`：原 `size` 参数定义后从未使用（无效参数）；本次让 `sm/md` 真正生效（`sm`=紧凑内边距+小字），消除冗余，编译 0 error。

---

## 三、功能完整性验证（零删减证明）

采用「功能层哈希锁定」策略：打磨**只改 `<style>` 块**，所有 HTML 结构与 JS 逻辑（含内联功能性样式 display/visibility）逐字节不变。用 `ui_audit.py` 计算「剥离样式后的非样式部分 SHA256」，改前改后完全一致即证明功能零改动。

| 页面 | 非样式哈希（改前=改后） | 功能入口清单 | 结论 |
|---|---|---|---|
| hub.html | `42d29d96e66fefb1` | 一致 | ✅ 零改动 |
| fullmarket-scanner.html | `16f35664f6e9dc047e` | 一致 | ✅ 零改动 |
| strength-top5-temp-holdings.html | `0569fccd3321801c` | 一致 | ✅ 零改动 |
| holdings-entry-bridge.html | `ff7d236aef3e34ec` | 一致 | ✅ 零改动 |

受保护的功能入口合计 **103 个 id + 25 个 onclick + 9 个 data-act + 11 个 tab 标记**，全部保留。

**全量回归（--with-ts）：**
```
[PASS] TS 严格编译              0 error
[PASS] scanner 单元测试          32 项 OK
[PASS] 持仓打通交互测试          8/8 PASS
[PASS] 4 页面标签配对            PASS
[PASS] 4 页面 JS 语法            PASS
=== ALL PASS ===
```

**视觉实测：** 用 Edge headless 对四页 1440px 宽首屏截图逐一检查，确认无元素重叠、无冗余控件、排版疏密合理、红涨绿跌正确。

---

## 四、交付清单

**改动文件：**
- `hub.html`、`fullmarket-scanner.html`（实际为 fullmarket-scanner.html）、`strength-top5-temp-holdings.html`、`holdings-entry-bridge.html` — 仅 `<style>` 块重写
- `dsa-web-modules/src/components/common.tsx` — Button `size` 参数生效

> 注：四页文件名以实际为准（全量扫描页为 `fullmarket-scanner.html`）。

**新增工具（可复现验证）：**
- `ui_audit.py` — UI 打磨审计工具（`save` 存基线 / `check` 校验功能零改动）
  - 基线存于 `.workbuddy/ui_baseline.json`
- `apply_ui_polish.py` — 样式统一打磨脚本（含四页完整 token 化样式，可重复执行且保持 LF 换行）

**验证命令：**
```bash
python ui_audit.py check          # 功能入口零改动校验
python regression_check.py --with-ts   # 全量回归（含 TS 编译）
```

---

## 五、结论

在**不删除任何功能模块与操作入口**的前提下，完成全系统 UI 的统一打磨：设计 token 一套、间距/字体/组件规范统一、逐页排版对齐、修复 4 处真实视觉问题（媒体查询层叠、流程箭头裁剪、空态未定义、浮标重叠）。功能层哈希与全量回归双重证明零功能删减，视觉实测无重叠无冗余，交付标准达成。

---

## 六、第二轮：深层视觉细节精修（v2）

在第一轮布局/间距/token 统一基础上，继续打磨此前未覆盖的深层角落。仍**只向 `<style>` 追加 CSS，不改任何 HTML 结构与 JS**，故功能层哈希继续与基线一致。

**四页共用增强：**
| 项 | 内容 |
|---|---|
| 键盘焦点态 | `:focus-visible` 统一青色 2px 描边 + offset，覆盖按钮/输入/tab/卡片/列表项，可访问性与一致性提升 |
| 暗色滚动条 | `scrollbar-width:thin` + `::-webkit-scrollbar` 主题化，消除深色主题下亮色滚动条的突兀 |
| 数字等宽 | `font-variant-numeric:tabular-nums` 施加到所有数值类，实时刷新（扫描页每 3 秒）宽度不再跳动 |
| 选中色 | `::selection` 跟随主题青色 |
| 控件字体 | `input/button/select` 继承字体、去移动端点击蓝闪 |
| 减弱动画 | `prefers-reduced-motion` 偏好下收敛所有过渡/动画 |

**各页特定修复：**
- `hub.html`：组合决策 10 列表格窄屏收紧字号/内边距，超窄屏面板横滚兜底，避免列挤压换行。
- `fullmarket-scanner.html`：热力图 `border-collapse:separate` 修复圆角失效；回测表头滚动不透底。
- `strength-top5-temp-holdings.html`：窄屏两列流程隐藏箭头，避免换行后指向错行（已用 390px 截图验证）。
- `holdings-entry-bridge.html`：区间游标 `z-index` 分层（现价在上/成本在下），重叠时可辨；「✓已打通」浮标字号匀整。

**可复现工具：** `apply_ui_polish_v2.py`（幂等，检测标记跳过；二进制写入保持 LF）。

**验证结果（v2 后）：**
```
ui_audit.py check        4 页非样式哈希与基线完全一致 / ALL PASS
regression_check.py --with-ts   TS 0 error · scanner 32/32 · 交互 8/8 · 标签/语法全 PASS
Edge headless 截图        4 页宽屏 + 1 页窄屏目检：无重叠、数字对齐、响应式正常
```

---

## 七、操作按钮归位：消除顶部留白 + 底部独占行（用户截图指示）

**问题**（用户标注截图）：`holdings-entry-bridge.html` 的「我的持仓」面板，标题栏右侧只有 `? ⟳` 两个图标、中间一大片空白；而「＋新增持仓 / 资金管理」两个操作按钮被 `margin-left:auto` 推到 summary 行末端，在宽屏下挤成几乎独占的一行，左侧全空——顶部有空位、底部却多占一行，空间浪费。

**统一优化**（全系统排查后仅此页存在该模式，其余三页工具栏按钮本就在标题栏同一行）：
- 把两个操作按钮上移到标题栏 `.phead .right`，与 `? ⟳` 同组，中间加 `.vsep` 分隔线；顶部空白被利用。
- summary 区只保留统计项一行，省掉按钮独占行；垂直空间更紧凑。
- 事件绑定（`addBtn`/`fundBtn` → `openAdd`/`openFund`）从 `renderSummary()` 移到初始化区，随静态按钮只绑定一次。

**零删减证明（结构级调整）**：本次移动了按钮 DOM 位置，非样式哈希预期变化（`ff7d236a…` → `3f8c2da5…`）；但用改动前备份基线逐项对比，**功能入口清单完全一致**（id / onclick / data-act / 按钮文本全保留）。重新保存基线后 `ui_audit.py check` 恢复 ALL PASS。

**验证**：`regression_check.py --with-ts` ALL PASS（TS 0 error / scanner 32 / 交互 8/8 / 标签语法全 PASS）；Edge 同宽截图确认顶部空白填满、summary 单行、无重叠。
