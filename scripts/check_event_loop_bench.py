# -*- coding: utf-8 -*-
"""事件循环基准门禁检查（供 CI 非阻断 perf job 与本地复核使用）。

运行 `scripts/bench_event_loop_blocking.py --json`，按验收阈值断言 offloaded 模式：
- probe_gap_max_ms < 150
- probes_during_slow >= 5

若提供 `--baseline docs/architecture/perf-baseline.json`，则叠加棘轮判定：
相对参考基线不得显著劣化（含 3× 平台容忍因子），防止性能回潮。

退出码：0 达标；1 未达标。CI 中以 `continue-on-error: true` 挂载，不阻断 PR，
但结果会以 ✅/❌ 输出在 job 日志里，便于观察趋势。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
from typing import Any, Dict, List, Optional

THRESHOLDS = {
    "probe_gap_max_ms": 150.0,
    "probes_during_slow": 5,
}
DEFAULT_BASELINE = "docs/architecture/perf-baseline.json"


def evaluate_ratchet(offloaded: Dict[str, Any], baseline: Dict[str, Any]) -> List[str]:
    """按棘轮基线判定 offloaded 结果是否显著劣化；返回违规说明列表。"""
    ratchet = baseline.get("ratchet", {})
    ref = baseline.get("reference_offloaded", {})
    failed: List[str] = []

    hard_max = float(ratchet.get("probe_gap_max_ms_hard", THRESHOLDS["probe_gap_max_ms"]))
    factor = float(ratchet.get("probe_gap_max_ms_regression_factor", 1.0))
    ref_max = float(ref.get("probe_gap_max_ms", 0.0))
    allowed_max = min(hard_max, ref_max * factor) if ref_max > 0 else hard_max

    gap = float(offloaded["probe_gap_max_ms"])
    if gap >= allowed_max:
        failed.append(
            f"棘轮: offloaded probe_gap_max_ms={gap:.1f}ms >= 允许上限 {allowed_max:.1f}ms "
            f"(基线 {ref_max:.1f}ms × {factor})"
        )

    hard_probes = int(ratchet.get("probes_during_slow_hard", THRESHOLDS["probes_during_slow"]))
    tolerance = int(ratchet.get("probes_during_slow_tolerance", 0))
    ref_probes = int(ref.get("probes_during_slow", 0))
    min_probes = max(hard_probes, ref_probes - tolerance) if ref_probes > 0 else hard_probes

    probes = int(offloaded["probes_during_slow"])
    if probes < min_probes:
        failed.append(
            f"棘轮: offloaded probes_during_slow={probes} < 允许下限 {min_probes} "
            f"(基线 {ref_probes} - 容忍 {tolerance})"
        )
    return failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline",
        default="",
        help=f"棘轮基线 JSON 路径（默认不启用；可用 {DEFAULT_BASELINE}）",
    )
    args = parser.parse_args()

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    bench = repo_root / "scripts" / "bench_event_loop_blocking.py"
    proc = subprocess.run(
        [sys.executable, str(bench), "--json"],
        capture_output=True,
        text=True,
        cwd=str(repo_root),
    )
    if proc.returncode != 0:
        print("bench_event_loop_blocking.py 执行失败:", file=sys.stderr)
        print(proc.stderr, file=sys.stderr)
        return 1

    rows = json.loads(proc.stdout)
    by_mode = {row["mode"]: row for row in rows}
    blocked = by_mode.get("blocked")
    offloaded = by_mode.get("offloaded")
    if not blocked or not offloaded:
        print(f"基准输出缺少 blocked/offloaded 行: {rows}", file=sys.stderr)
        return 1

    print("mode       slow_wall  probe_gap_max  probe_gap_p95  probes_during_slow")
    for row in (blocked, offloaded):
        print(
            f"{row['mode']:9}  {row['slow_wall_s']:8.3f}s  "
            f"{row['probe_gap_max_ms']:11.1f}ms  {row['probe_gap_p95_ms']:11.1f}ms  "
            f"{row['probes_during_slow']:>17}"
        )

    failed: list[str] = []
    if offloaded["probe_gap_max_ms"] >= THRESHOLDS["probe_gap_max_ms"]:
        failed.append(
            f"offloaded probe_gap_max_ms={offloaded['probe_gap_max_ms']}ms "
            f">= {THRESHOLDS['probe_gap_max_ms']}ms"
        )
    if offloaded["probes_during_slow"] < THRESHOLDS["probes_during_slow"]:
        failed.append(
            f"offloaded probes_during_slow={offloaded['probes_during_slow']} "
            f"< {THRESHOLDS['probes_during_slow']}"
        )

    baseline_path = args.baseline
    if baseline_path:
        p = pathlib.Path(baseline_path)
        if not p.is_absolute():
            p = repo_root / p
        baseline = json.loads(p.read_text(encoding="utf-8"))
        failed.extend(evaluate_ratchet(offloaded, baseline))

    if failed:
        print("❌ 事件循环基准未达标:")
        for item in failed:
            print(f"  - {item}")
        return 1

    speedup = blocked["probe_gap_max_ms"] / max(offloaded["probe_gap_max_ms"], 0.01)
    print(
        f"✅ 事件循环基准达标: 最大卡顿 {blocked['probe_gap_max_ms']:.1f}ms -> "
        f"{offloaded['probe_gap_max_ms']:.1f}ms ({speedup:.1f}x), "
        f"慢请求期间健康探测 {blocked['probes_during_slow']} -> {offloaded['probes_during_slow']} 次"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
