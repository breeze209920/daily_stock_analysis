# -*- coding: utf-8 -*-
"""清理 static/assets 里历次上线残留的旧产物（2026-10-17 用户诉求 ③）。

为什么需要：每次 `vite build` 都会生成一批**内容哈希命名**的新 chunk，部署只增不删 ——
实测已积到 3023 个 js / 161MB，其中 95% 是旧构建的孤儿。

怎么保证不误删（这里没有"文件年龄"这种可靠信号：历次部署把 mtime 都刷成了上线时间）：
  1. **闭包**：从 `index.html`（+ `sw.js` / `registerSW.js`）出发，顺着 chunk 里的引用
     反复收敛，得到"当前这份前端真正会加载的文件集"，一律保留；
  2. **代次兜底**：把 assets 按 mtime 分簇（每次构建的文件都在同一分钟内），
     除当前代次外再保留最近 `--keep-generations` 代，避免"浏览器还拿着上一版 index.html
     的用户"懒加载时 404；
  3. 只有既不在闭包里、也不在保留代次里的文件才会被删，并且默认只 dry-run，
     `--apply` 才真删（同时把删除清单写到 `--report` 指定的文件，便于追溯）。

用法：
    python scripts/prune_static_assets.py                     # 预演（默认）
    python scripts/prune_static_assets.py --apply --keep-generations 5
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Set, Tuple

REPO = Path(__file__).resolve().parent.parent

ASSET_EXT = (".js", ".css")
NAME_RE = re.compile(r"[A-Za-z0-9._-]+\.(?:js|css)")


def _iter_assets(assets_dir: Path) -> List[Path]:
    return sorted(p for p in assets_dir.iterdir() if p.is_file() and p.suffix in ASSET_EXT)


def _seed_names(static_dir: Path, names: Set[str]) -> Set[str]:
    """index.html / sw.js / registerSW.js 里提到的产物名。"""
    kept: Set[str] = set()
    for entry in ("index.html", "sw.js", "registerSW.js"):
        path = static_dir / entry
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in NAME_RE.findall(text):
            if match in names:
                kept.add(match)
    return kept


def _closure(assets_dir: Path, names: Set[str], seed: Set[str]) -> Set[str]:
    """顺着 chunk 之间的引用反复收敛（懒加载 chunk 也要保住，否则点了路由就 404）。"""
    kept = set(seed)
    frontier = list(seed)
    while frontier:
        current = frontier.pop()
        path = assets_dir / current
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in NAME_RE.findall(text):
            if match in names and match not in kept:
                kept.add(match)
                frontier.append(match)
    return kept


def _generations(paths: Iterable[Path]) -> Dict[str, List[Path]]:
    """按 mtime 分钟分簇＝按"构建代次"分组。"""
    buckets: Dict[str, List[Path]] = {}
    for path in paths:
        stamp = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        buckets.setdefault(stamp, []).append(path)
    return buckets


def main() -> int:
    ap = argparse.ArgumentParser(description="清理 static/assets 旧构建产物")
    ap.add_argument("--static-dir", type=Path, default=REPO / "static")
    ap.add_argument("--keep-generations", type=int, default=5, help="除当前代次外再保留几代")
    ap.add_argument("--apply", action="store_true", help="真的删除（默认只预演）")
    ap.add_argument("--report", type=Path, default=None, help="删除/保留清单落盘路径")
    args = ap.parse_args()

    static_dir: Path = args.static_dir
    assets_dir = static_dir / "assets"
    if not assets_dir.is_dir():
        print(f"[prune] 找不到 {assets_dir}")
        return 2

    files = _iter_assets(assets_dir)
    names = {p.name for p in files}
    seed = _seed_names(static_dir, names)
    if not seed:
        print("[prune] 无法从 index.html 解析出当前产物（中止：宁可不删）")
        return 2
    keep = _closure(assets_dir, names, seed)

    generations = _generations(files)
    ordered = sorted(generations.keys(), reverse=True)
    keep_gens = {stamp for stamp, group in generations.items() if any(p.name in keep for p in group)}
    extra = [stamp for stamp in ordered if stamp not in keep_gens][: max(0, args.keep_generations)]
    keep_gens.update(extra)

    def _generation_of(path: Path) -> str:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")

    doomed = [p for p in files if p.name not in keep and _generation_of(p) not in keep_gens]
    doomed_bytes = sum(p.stat().st_size for p in doomed)

    print(f"[prune] static={static_dir} 文件={len(files)} 代次={len(ordered)}")
    print(f"[prune] 当前闭包={len(keep)} 文件；保留代次={sorted(keep_gens, reverse=True)}")
    print(f"[prune] 待删={len(doomed)} 文件 / {doomed_bytes / 1048576:.1f} MB"
          f"（保留 {len(files) - len(doomed)} 个 / "
          f"{(sum(p.stat().st_size for p in files) - doomed_bytes) / 1048576:.1f} MB）")

    report = args.report or (REPO / "logs" / f"asset-prune-{datetime.now():%Y%m%d-%H%M}.txt")
    try:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(
            "# static/assets 清理清单\n"
            f"# apply={args.apply} keep_generations={args.keep_generations}\n"
            f"# kept={len(files) - len(doomed)} removed={len(doomed)} bytes={doomed_bytes}\n"
            + "".join(f"{p.name}\n" for p in doomed),
            encoding="utf-8",
        )
        print(f"[prune] 清单已写入 {report}")
    except Exception as exc:  # noqa: BLE001
        print(f"[prune] 清单写入失败（忽略）：{exc}")

    if not args.apply:
        print("[prune] 预演结束（未删除任何文件）；确认无误后加 --apply")
        return 0

    removed = 0
    for path in doomed:
        try:
            path.unlink()
            removed += 1
        except OSError as exc:
            print(f"  [warn] 删除失败 {path.name}: {exc}")
    print(f"[prune] 已删除 {removed}/{len(doomed)} 个文件，释放约 {doomed_bytes / 1048576:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
