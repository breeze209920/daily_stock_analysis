# -*- coding: utf-8 -*-
"""
=========================================================
本地量化核心引擎性能基准与 SLO 验收压测脚本
(Benchmark & SLO Verification for Local Quant Engine)
=========================================================

测试目标：
1. 纯本地单标的端到端时延（v2 判据：**中位数 ≤ `SINGLE_MEDIAN_BUDGET_MS` 为主判据**，
   P99 ≤ `SINGLE_P99_GUARD_MS` 为尖刺护栏；旧口径「P99 <= 15ms」仍并行输出作对照，
   但不参与验收——原因与阈值取舍见下方常量处的说明）
2. 批量 50 股 / 100 股并发处理时延与 QPS 吞吐（目标：50 股 <= 1.2s）
3. 特征缓存 (FactorFeatureCache) 加速比（目标：耗时下降 >= 70%）
4. 结构化研报 8 大模块完整性断言
"""

import os
import sys
import time
from typing import Any, Dict, List

# 确保项目根目录在 sys.path 中
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

import numpy as np
import pandas as pd

from src.core.batch_engine_scheduler import BatchEngineScheduler
from src.core.factors.factor_cache import FactorFeatureCache
from src.core.factors.pattern_recognizer import PatternRecognizer
from src.core.factors.trend_factors import TrendFactorProvider
from src.core.factors.volatility_factors import VolatilityFactorProvider
from src.core.factors.volume_price_factors import VolumePriceFactorProvider
from src.core.kline_predictor import KLinePredictor
from src.reports.local_narrative_generator import LocalNarrativeGenerator
from src.services.grid_strategy import GridStrategyService
from src.services.quant.quant_scoring_aggregator import QuantScoringAggregator
from src.stock_analyzer import StockTrendAnalyzer


# ── 单标的时延判据（v2：锚定中位数 + 尖刺护栏）───────────────────────────────
# 为什么不再用「P99 <= 15ms」作为验收判据：本机是 2 核共享宿主，实测单标的 P99 的
# CV 达 22.5%，且随时段在「好时段 ~12ms / 坏时段 23–50ms」之间整体切换，同样代码下
# 判定会在 2/6 ~ 4/4 之间反复翻转（6 轮研究通过率仅 33%）。对照实验还证明用「同窗口
# 纯算术忙循环基线」做比值归一化**在尾部无效**：两臂 P99 相关性仅 r=0.370，
# K_p99 的 CV 24.9% 并不优于绝对值的 22.5%。
# 而中位数实测 CV 仅 1.6%（10 轮 11.51–12.18ms），是所测全部统计量中最稳的，
# 因此主判据改锚中位数；另设 P99 护栏用于拦截真正的性能崩坏（而非时段抖动）。
SINGLE_MEDIAN_BUDGET_MS = 10.0   # 主判据：中位数 <= 10ms（已定稿，取舍见下）
SINGLE_P99_GUARD_MS = 30.0       # 护栏：P99 <= 30ms（拦住灾难性尖刺）
# 旧判据保留为**并行输出**，仅作对照观察，不参与验收结论
LEGACY_SINGLE_P99_MS = 15.0
#
# 10ms 阈值的取舍得失（实测依据，已确认接受）：
#   好时段（load < 1）：中位数 6.47–7.03ms（连续多次复跑跨度 <0.4ms）→ PASS，余量约 35%
#   自然坏时段（load 3–8，混合优先级负载）：中位数 11.5–12.2ms → **FAIL**
#   人为满载（2 核机 + 2 个满载进程）：中位数 23.7–25.7ms（3.7×）→ FAIL
#
# 因此：本判据在业务高峰会 FAIL，**这是已接受的行为，属告警而非代码退化**。
# 看到单标的主判据 FAIL 时，先看当时 loadavg 再判断：
#   - load 明显高于 1（尤其 >3）→ 环境争抢，不是回归；可换低峰复跑确认
#   - load < 1 却 FAIL → 才值得当作真实性能退化去查
# 选 10ms 而非 15ms 的理由：好时段余量更大（35% vs 56%），能把中位数 7→9ms 这类
# 真实退化提前拦住；代价是高峰误报，已按上述流程接受。
# 若高峰期误报变得过于频繁，回调区间为 12–15ms（改这一个常量即可）。


def _read_loadavg() -> str:
    """系统 1/5/15 分钟平均负载，格式 "a / b / c"；不可用返回 "n/a"。

    **仅供判读参考，不参与任何验收判定**。用途：主判据 FAIL 时用它当场分诊——
    load 明显高于 1（尤其 >3）说明是环境 CPU 争抢（换低峰复跑即可确认），
    load < 1 却 FAIL 才值得当作真实性能退化去查。
    """
    try:
        with open("/proc/loadavg") as fh:
            parts = fh.read().split()
        return "%.2f / %.2f / %.2f" % (float(parts[0]), float(parts[1]), float(parts[2]))
    except Exception:  # noqa: BLE001 - 非 Linux 或读取失败不应影响基准运行
        return "n/a"


def generate_mock_stock_df(code: str, n: int = 120) -> pd.DataFrame:
    """生成确定性可复现的高保真日 K 线数据。"""
    np.random.seed(abs(hash(code)) % (2**32))
    dates = pd.date_range("2025-08-01", periods=n, freq="B")
    base_price = 50.0 + (abs(hash(code)) % 100)
    returns = np.random.normal(0.0005, 0.018, size=n)
    close = base_price * np.exp(np.cumsum(returns))
    high = close * (1.0 + np.abs(np.random.normal(0, 0.008, size=n)))
    low = close * (1.0 - np.abs(np.random.normal(0, 0.008, size=n)))
    open_p = (high + low) / 2.0
    volume = np.random.randint(10000, 80000, size=n).astype(float)

    return pd.DataFrame({
        "date": dates,
        "open": open_p,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    })


def run_single_stock_benchmark(iterations: int = 100) -> Dict[str, Any]:
    """压测单标的端到端计算耗时分布。"""
    trend_analyzer = StockTrendAnalyzer()
    trend_factor_provider = TrendFactorProvider()
    vol_factor_provider = VolatilityFactorProvider()
    vp_factor_provider = VolumePriceFactorProvider()
    pattern_recognizer = PatternRecognizer()
    kline_predictor = KLinePredictor()
    quant_aggregator = QuantScoringAggregator()
    grid_service = GridStrategyService()
    narrative_generator = LocalNarrativeGenerator(default_language="zh")
    df = generate_mock_stock_df("600519", n=120)
    durations_ms: List[float] = []

    # 预热 1 次（完成模型与类加载）
    _tr = trend_analyzer.analyze(df, "600519")
    _ = quant_aggregator.calculate_score("600519", trend_result=_tr, daily_df=df)

    for _ in range(iterations):
        t0 = time.perf_counter()

        # 1. 多维因子与形态计算
        trend_res = trend_analyzer.analyze(df, "600519")
        f_trend = trend_factor_provider.compute(df)
        f_vol = vol_factor_provider.compute(df)
        f_vp = vp_factor_provider.compute(df)
        f_pat = pattern_recognizer.compute(df)
        factors = {**f_trend, **f_vol, **f_vp, **f_pat}

        # 2. KLine 时序外推
        kline_res = kline_predictor.evaluate_signal(df)

        # 3. 量化打分
        quant_res = quant_aggregator.calculate_score("600519", trend_result=trend_res, daily_df=df)

        # 4. 做T网格
        grid_res = grid_service.generate_grid_strategy("600519", df, float(df["close"].iloc[-1]), 50000.0)

        # 5. 本地研报生成
        narrative = narrative_generator.generate_narrative(
            code="600519",
            name="贵州茅台",
            trend_result=trend_res,
            kline_prediction=kline_res,
            quant_score=quant_res,
            factor_metrics=factors,
        )

        t1 = time.perf_counter()
        durations_ms.append((t1 - t0) * 1000.0)

    durations = np.array(durations_ms)
    return {
        "iterations": iterations,
        "mean_ms": round(float(np.mean(durations)), 2),
        "median_ms": round(float(np.median(durations)), 2),
        "p90_ms": round(float(np.percentile(durations, 90)), 2),
        "p95_ms": round(float(np.percentile(durations, 95)), 2),
        "p99_ms": round(float(np.percentile(durations, 99)), 2),
        "max_ms": round(float(np.max(durations)), 2),
        "sample_narrative": narrative,
        "sample_grid": grid_res,
    }


def run_cache_speedup_benchmark(iterations: int = 50) -> Dict[str, Any]:
    """压测 LRU 因子缓存命中时的加速比。"""
    cache = FactorFeatureCache(max_size=64)
    provider = TrendFactorProvider()
    df = generate_mock_stock_df("000001", n=120)

    # 首次计算（冷启动，未命中）
    t0 = time.perf_counter()
    for _ in range(iterations):
        cache.clear()
        _ = cache.get_or_compute("trend", df, provider.compute, stock_code="000001")
    cold_dur_ms = (time.perf_counter() - t0) * 1000.0 / iterations

    # 热启动（连续命中）
    _ = cache.get_or_compute("trend", df, provider.compute, stock_code="000001")
    t1 = time.perf_counter()
    for _ in range(iterations):
        _ = cache.get_or_compute("trend", df, provider.compute, stock_code="000001")
    hit_dur_ms = (time.perf_counter() - t1) * 1000.0 / iterations

    speedup_ratio = (cold_dur_ms / hit_dur_ms) if hit_dur_ms > 0 else 999.0
    reduction_pct = ((cold_dur_ms - hit_dur_ms) / cold_dur_ms * 100.0) if cold_dur_ms > 0 else 0.0

    return {
        "cold_mean_ms": round(cold_dur_ms, 3),
        "hit_mean_ms": round(hit_dur_ms, 4),
        "speedup_ratio": round(speedup_ratio, 1),
        "latency_reduction_pct": f"{reduction_pct:.1f}%",
    }


def run_batch_concurrency_benchmark(stock_count: int = 50, workers: int = 8) -> Dict[str, Any]:
    """压测多标的并发计算吞吐量与耗时。"""
    stock_codes = [f"{600000 + i:06d}" for i in range(stock_count)]
    dfs = {code: generate_mock_stock_df(code, n=120) for code in stock_codes}

    scheduler = BatchEngineScheduler(max_workers=workers)
    # mock get_daily_data 避免网络 IO，纯测本地多级流水线 CPU 算力
    scheduler.fetcher_manager.get_daily_data = lambda code, days=120: (dfs.get(code), "mock_mem")

    t0 = time.perf_counter()
    results = scheduler.process_batch(stock_codes)
    total_time_s = time.perf_counter() - t0

    qps = stock_count / total_time_s if total_time_s > 0 else 0.0
    return {
        "stock_count": stock_count,
        "workers": workers,
        "total_time_s": round(total_time_s, 3),
        "qps": round(qps, 1),
        "success_count": len([r for r in results.values() if r.get("available")]),
    }


if __name__ == "__main__":
    print("=" * 70)
    print(" 股票智能分析系统「本地量化核心引擎」性能基准与 SLO 验收压测")
    print("=" * 70)
    print(f" 本机负载 1/5/15min = {_read_loadavg()}（仅供判读参考，不参与验收）")

    print("\n[1/3] 正在压测单标的端到端计算耗时分布 (100 次迭代)...")
    single_res = run_single_stock_benchmark(100)
    print(f"  - 平均耗时 (Mean):    {single_res['mean_ms']} ms")
    print(f"  - 中位数 (Median):    {single_res['median_ms']} ms")
    print(f"  - P90 延迟:          {single_res['p90_ms']} ms")
    print(f"  - P95 延迟:          {single_res['p95_ms']} ms")
    print(f"  - P99 延迟:          {single_res['p99_ms']} ms")
    print(f"  - 最大耗时 (Max):     {single_res['max_ms']} ms")
    # 测量逻辑未变；以下只改判定口径：主判据看中位数，P99 只作尖刺护栏。
    median_pass = single_res['median_ms'] <= SINGLE_MEDIAN_BUDGET_MS
    p99_guard_pass = single_res['p99_ms'] <= SINGLE_P99_GUARD_MS
    print(f"  >> SLO 主判据 (中位数 <= {SINGLE_MEDIAN_BUDGET_MS:g}ms): "
          f"{'[PASSED 达标]' if median_pass else '[FAILED 未达标]'}")
    print(f"  >> SLO 护栏 (P99 <= {SINGLE_P99_GUARD_MS:g}ms): "
          f"{'[PASSED 达标]' if p99_guard_pass else '[FAILED 未达标]'}")
    legacy_pass = single_res['p99_ms'] <= LEGACY_SINGLE_P99_MS
    print(f"  -- 参考（不参与验收）旧判据 P99 <= {LEGACY_SINGLE_P99_MS:g}ms: "
          f"{'PASS' if legacy_pass else 'FAIL'}")
    print(f"  -- 判读参考（不参与验收）本机负载 1/5/15min = {_read_loadavg()}；"
          f"主判据 FAIL 且 load 明显 >1 时多为环境争抢而非代码退化")

    print("\n[2/3] 正在压测因子特征 LRU 缓存加速比...")
    cache_res = run_cache_speedup_benchmark(50)
    print(f"  - 冷计算平均耗时:      {cache_res['cold_mean_ms']} ms")
    print(f"  - 缓存命中平均耗时:    {cache_res['hit_mean_ms']} ms")
    print(f"  - 加速倍数 (Speedup): {cache_res['speedup_ratio']}x")
    print(f"  - 耗时下降比例:        {cache_res['latency_reduction_pct']}")
    cache_pass = float(str(cache_res["latency_reduction_pct"]).rstrip("%")) >= 70.0
    print(f"  >> SLO 判定 (降低 >= 70%): {'[PASSED 达标]' if cache_pass else '[FAILED 未达标]'}")

    print("\n[3/3] 正在压测批量 50 股与 100 股并发处理性能 (16 Workers)...")
    batch_50 = run_batch_concurrency_benchmark(50, workers=16)
    print(f"  - 50 股并发总耗时:     {batch_50['total_time_s']} s (QPS: {batch_50['qps']})")
    b50_pass = batch_50['total_time_s'] <= 1.2
    print(f"  >> SLO 判定 (50股 <= 1.2s): {'[PASSED 达标]' if b50_pass else '[FAILED 未达标]'}")

    batch_100 = run_batch_concurrency_benchmark(100, workers=16)
    print(f"  - 100 股并发总耗时:    {batch_100['total_time_s']} s (QPS: {batch_100['qps']})")
    b100_pass = batch_100['total_time_s'] <= 2.0
    print(f"  >> SLO 判定 (100股 <= 2.0s): {'[PASSED 达标]' if b100_pass else '[FAILED 未达标]'}")

    # 验收结论必须由实测判定驱动。旧版本无论各 SLO 是否达标都会打印
    # 「全部达到工业级高可用 SLO 标准」，属假阳性结论，且退出码恒为 0，无法被 CI 拦截。
    checks = [
        (f"单标的端到端 中位数 <= {SINGLE_MEDIAN_BUDGET_MS:g}ms", median_pass,
         f"{single_res['median_ms']} ms"),
        (f"单标的端到端 P99 <= {SINGLE_P99_GUARD_MS:g}ms（护栏）", p99_guard_pass,
         f"{single_res['p99_ms']} ms"),
        ("因子缓存耗时降低 >= 70%", cache_pass, str(cache_res["latency_reduction_pct"])),
        ("50 股并发 <= 1.2s", b50_pass, f"{batch_50['total_time_s']} s"),
        ("100 股并发 <= 2.0s", b100_pass, f"{batch_100['total_time_s']} s"),
    ]
    print("\n" + "=" * 70)
    print(" 验收结论")
    print("=" * 70)
    for name, ok, actual in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name:<28} 实测 {actual}")
    failed = [name for name, ok, _ in checks if not ok]
    print("=" * 70)
    if failed:
        print(f"  {len(checks) - len(failed)}/{len(checks)} 项达标；未达标：{'、'.join(failed)}")
        print("  结论：**未达到 SLO**，需按上表逐项优化。")
        sys.exit(1)
    print(f"  {len(checks)}/{len(checks)} 项达标，SLO 全部通过。")
