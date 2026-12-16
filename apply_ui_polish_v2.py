#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
深层 UI 打磨 v2 —— 在上一轮(布局/间距/token 统一)基础上精修"深层视觉细节"。

约束：
  - 仅向 <style> 块"追加"CSS，绝不改动 HTML 结构与 JS。
  - 因此 ui_audit.py 的非样式哈希保持不变 => 功能入口零删减。
  - 二进制读写保持 LF 换行（Windows 下避免 CRLF 破坏交互测试注入）。
  - 幂等：检测到标记则跳过，可安全重复执行。
"""
from pathlib import Path

MARK = "/* UI-POLISH-V2 */"

# 四页共用的深层视觉增强
COMMON = """  /* ===== UI-POLISH-V2 · 深层视觉精修（仅样式，不动功能） ===== */
  /* 1) 键盘焦点可见：统一描边，提升可访问性与一致性 */
  :where(button,input,select,summary,a,[tabindex],.mcard,.scard,.hcard,.eval-item,.name,.apptab,.tab,.vt):focus-visible{outline:2px solid var(--cyan);outline-offset:2px}
  /* 2) 暗色细滚动条：消除亮色滚动条在深色主题下的突兀 */
  *{scrollbar-width:thin;scrollbar-color:rgba(140,160,190,.35) transparent}
  ::-webkit-scrollbar{width:9px;height:9px}
  ::-webkit-scrollbar-track{background:transparent}
  ::-webkit-scrollbar-thumb{background:rgba(140,160,190,.28);border-radius:9px;border:2px solid transparent;background-clip:padding-box}
  ::-webkit-scrollbar-thumb:hover{background:rgba(140,160,190,.5);background-clip:padding-box}
  /* 3) 文本选中色跟随主题 */
  ::selection{background:rgba(49,208,244,.3);color:var(--fg)}
  /* 4) 数字等宽：实时刷新时宽度不跳动 */
  .mono,.v,.chg,.score,.fv,.rank,.stat .v,.btstat .v,.tile .v{font-variant-numeric:tabular-nums}
  /* 5) 表单控件继承字体 + 去掉移动端点击蓝色高亮 */
  input,button,select,textarea{font-family:inherit;-webkit-tap-highlight-color:transparent}
  /* 6) 尊重"减少动画"系统偏好 */
  @media(prefers-reduced-motion:reduce){*,*::before,*::after{animation-duration:.01ms!important;animation-iteration-count:1!important;transition-duration:.01ms!important;scroll-behavior:auto!important}}
"""

SPECIFIC = {
    "hub.html": """  /* 组合决策 10 列表格：窄屏收紧字号/内边距，超窄屏面板可横滚兜底 */
  #pfTable{font-variant-numeric:tabular-nums}
  @media(max-width:760px){#pfTable{font-size:11px}#pfTable th,#pfTable td{padding:6px 5px}#v-portfolio .panel{overflow-x:auto}}
""",
    "fullmarket-scanner.html": """  /* 热力图圆角：separate 边框模型下 border-radius 才生效 */
  table.heat{border-collapse:separate;border-spacing:2px}
  table.heat td{border:0}
  /* 回测表头滚动时不透底 */
  #btTable thead th{background:#0d1420}
  .scard .tile .v{font-variant-numeric:tabular-nums}
""",
    "strength-top5-temp-holdings.html": """  /* 窄屏两列流程：隐藏箭头，避免换行后指向错行 */
  @media(max-width:860px){.step:not(:last-child):after{display:none}}
  .stat .v,.tile .v{font-variant-numeric:tabular-nums}
""",
    "holdings-entry-bridge.html": """  /* 区间游标层叠：现价在上、成本在下，重叠时仍可辨 */
  .range .pt.cost{z-index:1}
  .range .pt.now{z-index:2}
  /* "已打通"浮标字号匀整 */
  .eval-item.holdings-entry.linked:after{font-size:9px;bottom:2px}
  .summary .v{font-variant-numeric:tabular-nums}
""",
}


def main():
    for name, extra in SPECIFIC.items():
        p = Path(name)
        s = p.read_bytes().decode("utf-8")
        if MARK in s:
            print("SKIP (already applied):", name)
            continue
        idx = s.rfind("</style>")
        assert idx > 0, f"{name}: 未找到 </style>"
        block = "\n" + MARK + "\n" + COMMON + extra
        s2 = s[:idx] + block + s[idx:]
        p.write_bytes(s2.encode("utf-8"))  # 二进制写入，保持 LF
        print("APPLIED:", name, "(+%d bytes)" % (len(s2) - len(s)))


if __name__ == "__main__":
    main()
