# -*- coding: utf-8 -*-
"""`forecast_klines` 的表征（快照）测试 —— 为拆分 763 行大函数提供安全网。

背景（2026-10-15 中控台质量核查）
    `src/services/kronos/service.py::forecast_klines` 有 763 行、12 个分节，是「个股预测」
    的主链路，却**没有任何直接测试**——既有测试统统把它 mock 掉。于是任何"顺手拆分"
    都没有回归网：四价、概率、区间、样本分位这些口径变了也没人拦。

本文件的用法：把函数体（取数 → 推理 → 收缩/锚定 → 四价 → 区间 → 概率 → 样本分位 →
摘要）用桩件驱动起来，冻结一圈**逐字段输出**。重构时只要这份快照不变，就说明"只搬代码、
不改行为"；若快照变了，必须逐项解释为什么。

桩件边界（只挡 IO，不挡被测逻辑）：
    `_prepare_history_df`（取数）、`_lazy_load`（模型加载）、`_get_manager`（股票名）、
    `_predictor`（推理）、`next_day_ledger.record_forecast`（落库）、
    `prob_calibration.market_prior_up`（市场先验，避免依赖网络与当天预报结果）。
"""

from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import src.services.kronos.service as kronos_service  # noqa: E402

#: 当前实现下的一份基准输出（行为改动必须显式更新并说明原因）
GOLDEN = {
    'last_close': 6.5732,
    'next_day_open': 6.57,
    'next_day_high': 6.65,
    'next_day_low': 6.51,
    'next_day_close': 6.58,
    'next_day_change_pct': 0.1,
    'next_day_prob_up': 56.2,
    'next_day_prob_up_source': 'sample-frequency',
    'next_day_direction': 'range',
    'next_day_confidence': 43.5,
    'next_day_range_low': 6.56,
    'next_day_range_high': 6.6,
    'next_day_range_risk': 'normal',
    'next_day_consensus_score': 75.0,
    'next_day_sample_high': 6.66,
    'next_day_sample_low': 6.5,
    'next_day_sample_band_n': 5,
    'path_calibration_factor': 0.9,
    'path_calibrated': True,
    # §10 摘要扩展（本轮刚抽出的那一段：极值位置 / 可靠期限 / 数据来源与条数 / 有限历史）
    'pred_max_idx': 2,
    'pred_min_idx': 0,
    'expected_profit_ratio': 2.88,
    'reliable_horizon': 3,
    'history_bars': 120,
    'limited_history': False,
    'data_source': 'stub',
    'dispersion_pct': 0.283,
    'up_ratio': 100.0,
    'down_days': 0,
    'up_days': 3,
    # §8.5 方向共识校准的结果标记（本次基准跑的是「不改方向」那一支）
    'direction_revised': False,
    'next_day_action_label': '震荡观望',
    # §6/§6.1 名称与涨跌停、区间宽度校正的输出（第四刀要搬的那段）
    'interval_width_pct': 1.87,
    'next_day_model_raw_limit_clipped': False,
    'next_day_model_raw_physical_invalid': False,
    'next_day_raw_open': 6.57,
    'next_day_raw_close': 6.58,
    'max_intraday_amplitude_pct': 2.13,
}


def _frame(days=120, base=6.0) -> pd.DataFrame:
    """合成历史（≥60 行、末根为 2026-10-15），列与真实预处理管线一致。"""
    idx = pd.bdate_range(end='2026-10-15', periods=days)
    close = base + np.linspace(0, 0.6, days) + 0.05 * np.sin(np.linspace(0, 12, days))
    return pd.DataFrame({
        'timestamps': idx,
        'open': close - 0.02,
        'high': close + 0.06,
        'low': close - 0.07,
        'close': close,
        'volume': 1_000_000.0,
        'amount': 6_000_000.0,
    })


class _StubPredictor:
    """确定性「采样器」：S 条路径按索引对称漂移，便于断言样本分位与频率。"""

    device = 'cpu'

    def predict_with_uncertainty(self, *, df, x_timestamp, y_timestamp, pred_len,
                                 T, top_p, sample_count, verbose=False):
        last = float(df['close'].iloc[-1])
        n = len(y_timestamp)
        base = last * (1 + np.linspace(0.001, 0.01, n))
        samples = np.zeros((sample_count, n, 6), dtype=float)
        for s in range(sample_count):
            closes = base * (1 + (s - (sample_count - 1) / 2) * 0.002)
            samples[s, :, 0] = closes * 0.999
            samples[s, :, 1] = closes * 1.01
            samples[s, :, 2] = closes * 0.99
            samples[s, :, 3] = closes
            samples[s, :, 4] = 1_000_000.0
            samples[s, :, 5] = 6_000_000.0
        index = pd.Series(list(y_timestamp))
        point = pd.DataFrame({
            'open': samples[:, :, 0].mean(axis=0),
            'high': samples[:, :, 1].mean(axis=0),
            'low': samples[:, :, 2].mean(axis=0),
            'close': samples[:, :, 3].mean(axis=0),
            'volume': samples[:, :, 4].mean(axis=0),
            'amount': samples[:, :, 5].mean(axis=0),
        }, index=index)
        std = pd.DataFrame({'close': samples[:, :, 3].std(axis=0)}, index=index)
        return {'point': point, 'mean': point.copy(), 'std': std, 'samples': samples}

    def predict(self, **kwargs):   # pragma: no cover - 单采样路径不应被走到
        raise AssertionError('本用例只覆盖多采样（sample_count>1）路径')


class _StubManager:
    def get_stock_name(self, code):
        return '测试股'


@pytest.fixture()
def stub_env(monkeypatch):
    """挡掉全部 IO，并让两次调用之间不共享缓存/落库/先验。"""
    monkeypatch.setenv('KRONOS_FORECAST_CACHE_TTL_SECONDS', '0')
    monkeypatch.setenv('DISABLE_WRITE', '1')
    monkeypatch.setattr(kronos_service, '_prepare_history_df',
                        lambda *a, **k: (_frame(), 'stub'))
    monkeypatch.setattr(kronos_service.forecast_service, '_lazy_load', lambda mt: True)
    monkeypatch.setattr(kronos_service.forecast_service, '_get_manager', lambda: _StubManager())
    monkeypatch.setattr(kronos_service.forecast_service, '_predictor', _StubPredictor())

    from src.services.quant import prob_calibration

    monkeypatch.setattr(prob_calibration, 'market_prior_up', lambda **k: None)

    from src.services.kronos import next_day_ledger

    written: list = []
    monkeypatch.setattr(next_day_ledger, 'record_forecast',
                        lambda **kwargs: written.append(kwargs) or True)
    return written


def _run(**overrides):
    params = dict(lookback=180, pred_len=3, model_type='kronos-mini',
                  temperature=0.30, top_p=0.88, sample_count=5, apply_price_limit=True)
    params.update(overrides)
    return kronos_service.forecast_service.forecast_klines('600664', **params)


def _stable(summary: dict) -> dict:
    """去掉与耗时相关的易变字段，只留口径相关内容用于比对/快照。"""
    return {k: v for k, v in summary.items() if k != 'performance'}


def test_summary_matches_golden_snapshot(stub_env):
    """逐字段基准：拆分/重构这个函数时，这份输出必须保持一致。"""
    result = _run()

    assert result['success'] is True
    summary = result['summary']
    for key, expected in GOLDEN.items():
        if isinstance(expected, float):
            assert summary[key] == pytest.approx(expected, abs=1e-6), key
        else:
            assert summary[key] == expected, key
    # 市场先验已被中和：不得混入环境相关数值
    assert summary['next_day_prob_market_prior'] is None
    # §6：股票名来自数据源，必须原样透出（缺失时不影响预测）
    assert result['stock_name'] == '测试股'


def test_preprocessing_outputs_are_pinned(stub_env):
    """§6/§6.1 的三个「隐形输出」必须稳定：涨跌停未裁剪、原始四价保留、区间宽度标定已应用。"""
    summary = _run()['summary']

    assert summary['next_day_model_raw_limit_clipped'] is False
    assert summary['next_day_model_raw_physical_invalid'] is False
    assert summary['next_day_raw_open'] == pytest.approx(6.57, abs=1e-6)
    assert summary['interval_width_pct'] == pytest.approx(1.87, abs=1e-6)


def test_output_is_deterministic(stub_env):
    """同一输入两次调用必须逐字段一致（桩件确定 + 内部种子确定）。"""
    first = _stable(_run()['summary'])
    second = _stable(_run()['summary'])

    assert first == second


def test_four_price_invariants(stub_env):
    """口径不变量：0.01 网格、OHLC 物理一致、概率/σ 在合理范围。"""
    summary = _run()['summary']

    for key in ('next_day_open', 'next_day_high', 'next_day_low', 'next_day_close'):
        value = summary[key]
        assert round(value * 100, 6) == pytest.approx(round(value * 100), abs=1e-6), key
    assert summary['next_day_low'] <= min(summary['next_day_open'], summary['next_day_close'])
    assert summary['next_day_high'] >= max(summary['next_day_open'], summary['next_day_close'])
    assert 5.0 <= summary['next_day_prob_up'] <= 95.0
    assert 0.0 < summary['next_day_prob_sigma_pct'] < 20.0
    assert summary['next_day_range_low'] <= summary['next_day_close']
    assert summary['next_day_range_high'] >= summary['next_day_close']


def test_sample_band_is_wider_than_mean_path_band(stub_env):
    """样本分位口径必须比「平均路径」更宽——被平滑掉的极值要能被看见。"""
    summary = _run()['summary']

    assert summary['next_day_sample_band_n'] == 5
    assert summary['next_day_sample_high'] > summary['next_day_high']
    assert summary['next_day_sample_low'] < summary['next_day_low']


def test_predicted_path_is_kept_and_ledger_write_is_stubbed(stub_env):
    """返回值结构稳定：predicted_data 存在且首根与卡片四价同源；落库被桩件接住。"""
    result = _run()

    first = result['predicted_data'][0]
    for key in ('open', 'high', 'low', 'close', 'prob_up', 'reliable_horizon'):
        assert key in first, key
    assert first['high'] >= first['close'] >= first['low']
    # 落库必须被桩件接住（真实台账不参与单测）：一次留存、且带股票代码
    assert len(stub_env) == 1, '应恰好拦下一次落库调用'
    assert stub_env[0]['stock_code'] == '600664'


def test_summary_performance_block_is_present_but_excluded_from_stability(stub_env):
    """§10 的耗时块结构必须稳定（键名固定），但其数值不参与逐字段比对。"""
    summary = _run()['summary']

    assert set(summary['performance']) == {
        'data_seconds', 'inference_seconds', 'total_seconds', 'cache_ttl_seconds',
    }
    assert summary['performance']['cache_ttl_seconds'] == 0.0   # 测试环境已关闭缓存
    assert 'performance' not in _stable(summary)


def test_scenario_failure_is_fail_open(monkeypatch, stub_env):
    """§11 情景剧本是展示增强：构建失败必须不影响四价与区间（返回 None 而非抛错）。"""
    import src.services.kronos.scenario as scenario_module

    def _boom(**kwargs):
        raise RuntimeError('scenario down')

    monkeypatch.setattr(scenario_module, 'build_prediction_scenario', _boom)

    result = _run()

    assert result['success'] is True
    assert result.get('scenario') is None
    assert result['summary']['next_day_close'] == pytest.approx(GOLDEN['next_day_close'], abs=1e-6)


# ── §8.5 方向共识校准（第三刀抽出的那段，两个分支都要锁住）──────────────


def _consensus_summary():
    return {
        'direction': 'up',
        'confidence': 60.0,
        'next_day_direction': 'up',
        'next_day_confidence': 55.0,
    }


def test_direction_consensus_downgrades_both_gates_on_low_consensus():
    """共识不足（25 分）：主方向与**次日方向**都必须降级为观望，并留下原因。"""
    summary = _consensus_summary()

    kronos_service._apply_direction_consensus(
        summary,
        {'adjusted_confidence': 60.0, 'consensus_score': 25.0,
         'regime_risk_level': 'normal', 'data_quality_score': 100.0},
    )

    assert summary['direction_revised'] is True
    assert summary['next_day_direction'] == 'range'
    assert summary['next_day_action'] == 'hold'
    assert summary['next_day_action_label'] == '震荡观望'
    assert '共识' in summary['next_day_action_reason']
    assert summary['direction_revise_reason']           # 不得为 None


def test_direction_consensus_keeps_direction_when_technicals_support_it():
    """技术面支持（共识 80、置信 70、次日置信 60）：不得改动任何方向字段。"""
    summary = _consensus_summary()

    kronos_service._apply_direction_consensus(
        summary,
        {'adjusted_confidence': 70.0, 'consensus_score': 80.0,
         'regime_risk_level': 'normal', 'data_quality_score': 100.0},
    )

    assert summary['direction_revised'] is False
    assert summary['direction_revise_reason'] is None
    assert summary['direction'] == 'up'
    assert summary['next_day_direction'] == 'up'


def test_direction_consensus_is_fail_open_when_calibrator_raises(monkeypatch):
    """校准器异常时必须沿用原方向（校准不该让预测失败）。"""
    import src.services.kronos.quality as quality_module

    def _boom(**kwargs):
        raise RuntimeError('calibrator down')

    monkeypatch.setattr(quality_module, 'calibrate_direction', _boom)
    summary = _consensus_summary()

    kronos_service._apply_direction_consensus(
        summary,
        {'adjusted_confidence': 70.0, 'consensus_score': 80.0,
         'regime_risk_level': 'normal', 'data_quality_score': 100.0},
    )

    assert summary['direction_revised'] is False
    assert summary['direction'] == 'up'
    assert summary['next_day_direction'] == 'up'


def test_direction_consensus_skips_when_quality_missing():
    """quality 缺失（旧调用方）时只写标记、不动方向。"""
    summary = _consensus_summary()

    kronos_service._apply_direction_consensus(summary, None)

    assert summary['direction_revised'] is False
    assert summary['direction'] == 'up'


# ── §7/§12 台账留存（第五刀抽出的两段）────────────────────────────────


def test_historical_data_formatting(stub_env):
    """§7 纯映射：日期字符串 + 四位小数 OHLCV，逐行对应输入。"""
    data = _run()['historical_data']

    assert len(data) == len(_frame())
    assert set(data[0]) == {'date', 'open', 'high', 'low', 'close', 'volume'}
    assert data[-1]['date'] == '2026-10-15'
    assert data[-1]['close'] == pytest.approx(6.5732, abs=1e-3)


def test_ledger_retention_skips_when_anchor_is_unfinished_today(monkeypatch, stub_env):
    """锚点=今天且未收盘 → **不得**写台账（盘中快照会挡住收盘后的正式行）。"""
    monkeypatch.setattr(kronos_service, '_anchor_is_unfinished_today',
                        lambda *a, **k: True)

    kronos_service._maybe_record_next_day_ledger(
        stock_code='600664', stock_name='测试股',
        last_ts=pd.Timestamp('2026-10-15'), target_ts=pd.Timestamp('2026-10-16'),
        summary={'next_day_close': 6.58}, intraday_degraded=False,
        session_in_progress=False,
    )

    assert stub_env == [], '盘中快照不应写入台账'


def test_ledger_retention_skips_when_intraday_degraded(stub_env):
    """盘中实时取数失败（降级）→ 同样不写，避免降级预测参与回测定级。"""
    kronos_service._maybe_record_next_day_ledger(
        stock_code='600664', stock_name='测试股',
        last_ts=pd.Timestamp('2026-10-15'), target_ts=pd.Timestamp('2026-10-16'),
        summary={'next_day_close': 6.58}, intraday_degraded=True,
        session_in_progress=True,
    )

    assert stub_env == [], '降级状态不应写入台账'


def test_ledger_retention_writes_formal_forecast(stub_env):
    """收线后（非盘中、未降级）→ 恰好写一次，且带股票代码与引擎档位。"""
    kronos_service._maybe_record_next_day_ledger(
        stock_code='600664', stock_name='测试股',
        last_ts=pd.Timestamp('2026-10-15'), target_ts=pd.Timestamp('2026-10-16'),
        summary={'next_day_close': 6.58}, intraday_degraded=False,
        session_in_progress=False,
    )

    assert len(stub_env) == 1
    assert stub_env[0]['stock_code'] == '600664'
    assert stub_env[0]['engine_tier'] == 'kronos'
