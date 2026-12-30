# -*- coding: utf-8 -*-
"""从 docs/CHANGELOG.md 的 [修复] 条目生成不变量清单（可复跑）。

产物：
- docs/quality/invariant-inventory-2026-12-28.json  机器可读清单
- docs/quality/invariant-inventory-2026-12-28.md    人读清单（摘要 + 全量表格）

分类仅按关键词启发式给出初稿，目的是把 371 条修复分桶到可执行的测试类型，
不替代逐条人工判定。用法：python scripts/build_invariant_inventory.py
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = ROOT / "docs" / "CHANGELOG.md"
OUT_DIR = ROOT / "docs" / "quality"
STAMP = "2026-12-28"

# (类别, 关键词)：按顺序命中即归类，越靠前越优先
RULES = [
    ("UI/示例回归", ("前端", "页面", "组件", "样式", "弹窗", "按钮", "布局", "滚动", "图表", "文案", "css", "tsx", "vitest", "tailwind", "首页")),
    ("并发/状态不变量", ("并发", "锁", "熔断", "重试", "幂等", "线程", "冷却", "队列", "去重", "缓存", "单飞", "singleflight", "竞态", "死锁")),
    ("数据源/容错不变量", ("数据源", "网络", "超时", "降级", "fallback", "抓取", "行情", "腾讯", "新浪", "东财", "baostock", "fetcher")),
    ("契约/配置守卫", ("配置", "schema", "字段", "api", "接口", "退出码", "兼容", "注册表", "迁移", "环境变量", "env", "契约")),
    ("纯函数/属性测试候选", ("价格", "涨跌停", "锚点", "容差", "日期", "时间", "排序", "排名", "归一化", "四价", "百分比", "边界", "校验", "舍入", "分位", "clamp", "limit", "round", "交易日", "窗口", "评分", "过滤")),
    ("工程/CI 守卫", ("ci", "脚本", "workflow", "构建", "部署", "docker", "pytest", "flake8", "ruff", "sys.path", "python")),
]

ENTRY_RE = re.compile(r"^- \[修复\]\s*(?:\*\*(?P<title>.+?)\*\*[：:]?)?(?P<desc>.*)$")
TICK_RE = re.compile(r"`([^`]+)`")
PATH_RE = re.compile(r"[\w./-]+\.(?:py|tsx?|sh|md|json|ya?ml|css)")


def classify(text: str) -> str:
    low = text.lower()
    for name, keys in RULES:
        if any(k.lower() in low for k in keys):
            return name
    return "待人工判定"


def extract_refs(text: str) -> list[str]:
    refs = [t for t in TICK_RE.findall(text) if PATH_RE.search(t) or "/" in t]
    return list(dict.fromkeys(refs))[:6]


def main() -> None:
    entries = []
    for line in CHANGELOG.read_text(encoding="utf-8").splitlines():
        m = ENTRY_RE.match(line.strip())
        if not m:
            continue
        if m.group("title"):
            title = m.group("title").strip()
            desc = m.group("desc").strip()
        else:
            desc = m.group("desc").strip()
            title = re.split(r"[：:]", desc, maxsplit=1)[0][:60] or desc[:60]
        full = f"{title} {desc}"
        entries.append({
            "title": title,
            "category": classify(full),
            "refs": extract_refs(desc),
            "chars": len(full),
        })

    counts: dict[str, int] = {}
    for e in entries:
        counts[e["category"]] = counts.get(e["category"], 0) + 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / f"invariant-inventory-{STAMP}.json").write_text(
        json.dumps({"total": len(entries), "counts": counts, "entries": entries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    lines = [
        f"# 修复条目不变量清单（{STAMP}）",
        "",
        f"数据源：`docs/CHANGELOG.md` 中全部 `- [修复]` 条目，共 {len(entries)} 条；由 `scripts/build_invariant_inventory.py` 生成。",
        "",
        "分类是按关键词的初稿，用于把修复分桶到可执行的测试类型，不替代逐条判定。",
        "",
        "## 分类统计",
        "",
        "| 类别 | 条数 | 对应验证手段 |",
        "| --- | --- | --- |",
    ]
    methods = {
        "UI/示例回归": "组件测试 / 截图回归",
        "并发/状态不变量": "并发交错测试 + 状态机属性",
        "数据源/容错不变量": "fail-open/降级属性测试",
        "契约/配置守卫": "AST/静态守卫 + 契约测试",
        "纯函数/属性测试候选": "Hypothesis 属性测试 / 有限域穷举",
        "工程/CI 守卫": "静态脚本守卫",
        "待人工判定": "人工阅读后归类",
    }
    for name, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        lines.append(f"| {name} | {n} | {methods.get(name, '人工判定')} |")
    lines += ["", "## 全量条目", "", "| # | 类别 | 标题 | 涉及文件/标识 |", "| --- | --- | --- | --- |"]
    for i, e in enumerate(entries, 1):
        refs = ", ".join(f"`{r}`" for r in e["refs"]) or "—"
        title = e["title"].replace("|", "\\|")
        lines.append(f"| {i} | {e['category']} | {title} | {refs} |")
    (OUT_DIR / f"invariant-inventory-{STAMP}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"total": len(entries), "counts": counts}, ensure_ascii=False))


if __name__ == "__main__":
    main()
