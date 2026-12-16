#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
UI 打磨审计工具：
1) 提取每个 HTML 的“非样式部分(HTML+JS)”SHA256 —— 用于证明功能入口/交互零改动。
2) 提取 CSS 类名定义集合 与 HTML/JS 中使用到的类名集合 —— 用于检测样式遗漏。
3) 提取功能入口清单(id/data-* /button 文本/事件) —— 人类可读证据。

用法：
  python ui_audit.py save   # 保存基线到 .workbuddy/ui_baseline.json
  python ui_audit.py check  # 与基线对比并输出报告
"""
import hashlib, json, os, re, sys

FILES = [
    "hub.html",
    "fullmarket-scanner.html",
    "strength-top5-temp-holdings.html",
    "holdings-entry-bridge.html",
]
BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".workbuddy", "ui_baseline.json")


FUNCTIONAL_STYLE_PROPS = ("display", "visibility")


def _normalize_inline_style(m):
    """保留功能性样式属性(display/visibility)，剥离纯视觉属性，使视觉打磨不影响功能哈希。"""
    decls = m.group(1).split(";")
    kept = [d.strip() for d in decls if d.strip().lower().split(":")[0].strip() in FUNCTIONAL_STYLE_PROPS]
    return 'style="' + ";".join(sorted(kept)) + '"'


def strip_style(html: str) -> str:
    html = re.sub(r"<style\b[^>]*>.*?</style>", "<style>/*STYLE*/</style>", html, flags=re.S | re.I)
    # 规范化内联 style：只保留功能属性
    html = re.sub(r'style="([^"]*)"', _normalize_inline_style, html)
    html = re.sub(r"style='([^']*)'", _normalize_inline_style, html)
    return html


def css_defined_classes(html: str):
    styles = " ".join(re.findall(r"<style\b[^>]*>(.*?)</style>", html, flags=re.S | re.I))
    return set(re.findall(r"\.([A-Za-z_][\w-]*)", styles))


def used_classes(html: str):
    used = set()
    for m in re.findall(r'class=["\']([^"\']+)["\']', html):
        for c in m.split():
            used.add(c)
    # JS 里 className / class="..." 字符串（含模板字符串）
    for m in re.findall(r'class(?:Name)?\s*[=:]\s*["\'`]([^"\'`]+)["\'`]', html):
        for c in re.split(r"[\s]+", m):
            c = c.strip()
            if c and not any(x in c for x in ("${", "'", '"')):
                used.add(c)
    return used


def entry_signature(html: str):
    def uniq_sorted(xs):
        return sorted(set(xs))
    return {
        "ids": uniq_sorted(re.findall(r'\bid=["\']([\w-]+)["\']', html)),
        "data_mod": uniq_sorted(re.findall(r'data-mod=["\']([\w-]+)["\']', html)),
        "data_v": uniq_sorted(re.findall(r'data-v=["\']([\w-]+)["\']', html)),
        "data_act": uniq_sorted(re.findall(r'data-act=["\']([\w-]+)["\']', html)),
        "data_key": uniq_sorted(re.findall(r'data-key=["\']([\w-]+)["\']', html)),
        "getElementById": uniq_sorted(re.findall(r'(?:\$\(|getElementById\()["\']([\w-]+)["\']\)', html)),
        "addEventListener": uniq_sorted(re.findall(r'addEventListener\(\s*["\'](\w+)["\']', html)),
        "onclick_count": len(re.findall(r'\bonclick\s*=', html)),
        # button 可见文本（静态 + JS 模板中的 >文本<）
        "button_labels": uniq_sorted(
            re.findall(r'<button\b[^>]*>([^<]{1,20})</button>', html)
        ),
        "iframe_src": uniq_sorted(re.findall(r'<iframe\b[^>]*\bsrc=["\']([^"\']+)', html)),
    }


def analyze(path):
    html = open(path, encoding="utf-8").read()
    non_style = strip_style(html)
    return {
        "sha256_nonstyle": hashlib.sha256(non_style.encode("utf-8")).hexdigest(),
        "css_classes": sorted(css_defined_classes(html)),
        "used_classes": sorted(used_classes(html)),
        "entries": entry_signature(html),
        "bytes": len(html.encode("utf-8")),
    }


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    data = {}
    for f in FILES:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), f)
        data[f] = analyze(p)
    if mode == "save":
        os.makedirs(os.path.dirname(BASE), exist_ok=True)
        json.dump(data, open(BASE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print("BASELINE SAVED:", BASE)
        for f in FILES:
            ent = data[f]['entries']
            ent_n = sum(len(v) if isinstance(v, list) else 1 for v in ent.values())
            print(f"  {f}: nonstyle_sha={data[f]['sha256_nonstyle'][:16]}  entries={ent_n}")
        return
    # check
    if not os.path.exists(BASE):
        print("NO BASELINE. run `python ui_audit.py save` first.")
        sys.exit(2)
    base = json.load(open(BASE, encoding="utf-8"))
    ok = True
    for f in FILES:
        b, c = base[f], data[f]
        sha_same = b["sha256_nonstyle"] == c["sha256_nonstyle"]
        ent_same = b["entries"] == c["entries"]
        # 使用到的类必须仍被定义（排除 Tailwind/工具类关键字误报）
        missing = [x for x in c["used_classes"] if x not in c["css_classes"] and "-" not in x[:1]]
        print(f"\n=== {f} ===")
        print(f"  [{'OK' if sha_same else 'FAIL'}] 非样式部分(HTML+JS)哈希一致  {c['sha256_nonstyle'][:16]}")
        print(f"  [{'OK' if ent_same else 'FAIL'}] 功能入口清单一致")
        if not ent_same:
            ok = False
            for k in b["entries"]:
                if b["entries"][k] != c["entries"][k]:
                    print(f"      ! {k}: 基线={b['entries'][k]}")
                    print(f"                现={c['entries'][k]}")
        if not sha_same:
            ok = False
            print("      ! HTML/JS 结构被改动（除非有意，否则不应发生）")
        print(f"  [i] 使用类名 {len(c['used_classes'])}，定义类名 {len(c['css_classes'])}，未定义(供人工核对): {missing[:20]}")
    print("\n=== 审计结论 ===")
    print("ALL PASS — 所有功能入口与交互逻辑零改动" if ok else "FAIL — 存在功能入口或逻辑改动，请检查")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
