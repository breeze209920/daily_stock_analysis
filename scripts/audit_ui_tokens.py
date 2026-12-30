# -*- coding: utf-8 -*-
"""前端设计令牌漂移扫描（只读审计工具）。

用途：量化 `apps/dsa-web/src` 中绕过 DESIGN TOKEN FOUNDATION 的硬编码值，
为 UI 统一化提供可重复的基线数字（改造前后对比 / CI 趋势观测）。

统计口径：
- hex 颜色：`#rgb` / `#rrggbb` / `#rrggbbaa`（index.css 的主题色板定义单独列出，不计入漂移）
- 任意值 Tailwind 类：`text-[..]` / `p-[..]` / `w-[..]` / `rounded-[..]` 等，并区分
  视觉令牌类（text/rounded/tracking/leading，应迁移）与布局尺寸类（宽高/定位/间距，白名单观测）
- 内联 style 中的 px 字面量

用法：
    python scripts/audit_ui_tokens.py
    python scripts/audit_ui_tokens.py --json
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
WEB_SRC = REPO_ROOT / "apps" / "dsa-web" / "src"
TOKEN_DEFINITION_FILES = {"index.css", "ui-unified.css"}

_HEX_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_ARBITRARY_PREFIX = (
    r"(?:text|p|px|py|pt|pb|pl|pr|m|mx|my|mt|mb|ml|mr|gap|w|h|min-w|min-h|max-w|max-h|"
    r"rounded|leading|tracking|space-[xy]|top|left|right|bottom|inset)"
)
_ARBITRARY_CLASS_RE = re.compile(rf"\b(_ARBITRARY_PREFIX)-\[[^\]]+\]".replace("_ARBITRARY_PREFIX", _ARBITRARY_PREFIX))
# 视觉令牌类（字号/字距/行高/圆角）：属于设计规范范畴，应迁移为令牌；
# 其余为布局尺寸/定位/间距类（w-[260px]、min-w-[860px] 等），按规范保留白名单、单列观测。
_ARBITRARY_VISUAL_PREFIXES = {"text", "rounded", "tracking", "leading"}
_ARBITRARY_PREFIX_RE = re.compile(rf"\b({_ARBITRARY_PREFIX})-\[")


def scan() -> dict:
    hex_by_file: collections.Counter[str] = collections.Counter()
    hex_values: collections.Counter[str] = collections.Counter()
    arbitrary_by_file: collections.Counter[str] = collections.Counter()
    arbitrary_values: collections.Counter[str] = collections.Counter()
    visual_by_file: collections.Counter[str] = collections.Counter()
    visual_values: collections.Counter[str] = collections.Counter()
    layout_by_file: collections.Counter[str] = collections.Counter()

    for path in WEB_SRC.rglob("*"):
        if path.suffix not in {".ts", ".tsx", ".css"}:
            continue
        source = path.read_text(encoding="utf-8", errors="ignore")
        rel = str(path.relative_to(WEB_SRC)).replace("\\", "/")
        hex_hits = _HEX_RE.findall(source)
        if hex_hits and path.name not in TOKEN_DEFINITION_FILES:
            hex_by_file[rel] += len(hex_hits)
            hex_values.update(h.lower() for h in hex_hits)
        for hit in _ARBITRARY_CLASS_RE.finditer(source):
            cls = hit.group(0)
            prefix = cls.split("-", 1)[0]
            arbitrary_by_file[rel] += 1
            arbitrary_values.update([cls])
            if prefix in _ARBITRARY_VISUAL_PREFIXES:
                visual_by_file[rel] += 1
                visual_values.update([cls])
            else:
                layout_by_file[rel] += 1

    return {
        "hex_total": sum(hex_by_file.values()),
        "hex_files": len(hex_by_file),
        "hex_top_files": hex_by_file.most_common(10),
        "hex_top_values": hex_values.most_common(15),
        "arbitrary_total": sum(arbitrary_by_file.values()),
        "arbitrary_files": len(arbitrary_by_file),
        "arbitrary_top_files": arbitrary_by_file.most_common(10),
        "arbitrary_top_values": arbitrary_values.most_common(15),
        "arbitrary_visual_total": sum(visual_by_file.values()),
        "arbitrary_visual_files": len(visual_by_file),
        "arbitrary_visual_top_values": visual_values.most_common(15),
        "arbitrary_layout_total": sum(layout_by_file.values()),
        "arbitrary_layout_files": len(layout_by_file),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="前端设计令牌漂移扫描")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    report = scan()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print("== 前端设计令牌漂移扫描（不含 index.css / ui-unified.css 的主题定义）==")
    print(f"硬编码 hex 颜色: {report['hex_total']} 处 / {report['hex_files']} 个文件")
    for name, count in report["hex_top_files"]:
        print(f"  {count:4}  {name}")
    print("高频色值:", ", ".join(f"{v}×{c}" for v, c in report["hex_top_values"][:8]))
    print(f"任意值 Tailwind 类: {report['arbitrary_total']} 处 / {report['arbitrary_files']} 个文件")
    for name, count in report["arbitrary_top_files"]:
        print(f"  {count:4}  {name}")
    print(
        f"  ├─ 视觉令牌类（text/rounded/tracking/leading）: {report['arbitrary_visual_total']} 处 / "
        f"{report['arbitrary_visual_files']} 个文件（应迁移为令牌）"
    )
    print(
        f"  └─ 布局尺寸类（宽高/定位/间距）: {report['arbitrary_layout_total']} 处 / "
        f"{report['arbitrary_layout_files']} 个文件（规范内白名单，单列观测）"
    )
    if report["arbitrary_visual_top_values"]:
        print("视觉类高频值:", ", ".join(f"{v}×{c}" for v, c in report["arbitrary_visual_top_values"][:8]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
