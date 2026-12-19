#!/usr/bin/env python3
"""全链路回归检查：TS 编译 / Python 测试 / 原型 JS 语法 + 结构。

用法：python regression_check.py [--with-ts]
  --with-ts 时才跑 tsc（需要 dsa-web-modules/node_modules 已安装）。
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
HTMLS = ["hub.html", "fullmarket-scanner.html", "holdings-entry-bridge.html", "strength-top5-temp-holdings.html"]
TS = os.path.join(ROOT, "dsa-web-modules")
PY = os.path.join(ROOT, "scanner")
fails = []


def check(name, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))
    if not ok:
        fails.append(name)


def run(cmd, cwd):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=180)
        return r.returncode, (r.stdout + r.stderr).strip()
    except Exception as e:  # noqa: BLE001 - 回归脚本兜底：任意子进程失败都记为 -1 并返回错误信息
        return -1, str(e)


# 1) TS 严格编译
if "--with-ts" in sys.argv:
    tsc_js = os.path.join(TS, "node_modules", "typescript", "bin", "tsc")
    if os.path.exists(tsc_js):
        code, out = run(["node", tsc_js, "--noEmit"], TS)
        check("TS 严格编译", code == 0, out[:500])
    else:
        print("[SKIP] TS 严格编译  (tsc 未安装；在 dsa-web-modules 下 npm install typescript react @types/react zustand lucide-react 后加 --with-ts)")

# 2) Python unittest
code, out = run([sys.executable, "-m", "unittest", "-q", "test_scanner"], PY)
check("scanner 单元测试 (32项)", code == 0, out.splitlines()[-1] if out else "")

# 2.5) 持仓打通交互测试（模拟 DOM）
interaction = os.path.join(ROOT, "tests", "holdings_bridge_interaction.test.js")
if os.path.exists(interaction):
    code, out = run(["node", interaction], ROOT)
    check("持仓打通交互测试 (8项)", code == 0, out.splitlines()[-1] if out else "")

# 3) 三个原型：JS 语法 + 标签配对 + script 可被 new Function 解析
for h in HTMLS:
    path = os.path.join(ROOT, h)
    html = open(path, encoding="utf-8").read()
    # 标签配对
    pair_ok = True
    for tag in ("div", "section", "span"):
        o = len(re.findall(r"<" + tag + r"[\s>]", html))
        c = len(re.findall(r"</" + tag + r">", html))
        if o != c:
            pair_ok = False
    check(f"{h} 标签配对", pair_ok)
    # JS 语法
    m = re.search(r"<script>(.*)</script>", html, re.S)
    if m:
        tmp = os.path.join(ROOT, "_syntax_check.js")
        open(tmp, "w", encoding="utf-8").write(m.group(1))
        code, out = run(["node", "--check", tmp], ROOT)
        os.remove(tmp)
        check(f"{h} JS 语法", code == 0, out[:300])

print("\n=== 回归结论 ===")
if fails:
    print("FAIL:", ", ".join(fails))
    sys.exit(1)
print("ALL PASS")
