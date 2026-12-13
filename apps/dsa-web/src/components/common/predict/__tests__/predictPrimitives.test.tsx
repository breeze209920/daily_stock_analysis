import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { ForecastAccuracySummary } from '../ForecastAccuracySummary';
import { ForecastPanelShell } from '../ForecastPanelShell';
import { DirectionSignalStrip } from '../DirectionSignalStrip';
import { ForecastResultHeadline } from '../ForecastResultHeadline';
import { OhlcFactorStrip } from '../OhlcFactorStrip';
import type { OhlcDirection } from '../../../../api/dashboard';

describe('ForecastAccuracySummary', () => {
  it('renders items and positive grade chips in grid layout', () => {
    render(
      <ForecastAccuracySummary
        testId="accuracy"
        title="历史偏差"
        items={[
          { key: 'verified', label: '已验证', value: 12 },
          { key: 'mape', label: 'MAPE', value: '+2.10%' },
        ]}
        grades={[
          { key: '精准', label: '精准', count: 3 },
          { key: '错误', label: '错误', count: 0 },
        ]}
      />,
    );

    const root = screen.getByTestId('accuracy');
    expect(root).toHaveTextContent('历史偏差');
    expect(root).toHaveTextContent('已验证');
    expect(root).toHaveTextContent('12');
    expect(root).toHaveTextContent('MAPE');
    expect(root).toHaveTextContent('+2.10%');
    // 计数为 0 的档位不占位，避免把统计区堆满
    expect(root).toHaveTextContent('精准');
    expect(root).not.toHaveTextContent('错误');
  });

  it('falls back to empty text when nothing to show', () => {
    render(<ForecastAccuracySummary testId="accuracy" items={[]} emptyText="暂无偏差样本" />);

    expect(screen.getByTestId('accuracy')).toHaveTextContent('暂无偏差样本');
  });

  it('renders inline layout without the grid container title', () => {
    render(
      <ForecastAccuracySummary
        testId="accuracy-inline"
        layout="inline"
        title="不应显示"
        items={[{ key: 'hit', label: '≤1%', value: '62.5%' }]}
      />,
    );

    const root = screen.getByTestId('accuracy-inline');
    expect(root).toHaveTextContent('≤1%');
    expect(root).toHaveTextContent('62.5%');
    expect(root).not.toHaveTextContent('不应显示');
  });
});

describe('ForecastPanelShell', () => {
  it('renders state text instead of content when not ready', () => {
    const { rerender } = render(
      <ForecastPanelShell
        testId="shell"
        title="预测"
        state="loading"
        stateText={{ loading: '正在取数' }}
      >
        <p>内容</p>
      </ForecastPanelShell>,
    );
    expect(screen.getByTestId('shell')).toHaveTextContent('正在取数');
    expect(screen.queryByText('内容')).not.toBeInTheDocument();

    rerender(
      <ForecastPanelShell testId="shell" title="预测" state="disabled" stateText={{ disabled: '已停用' }}>
        <p>内容</p>
      </ForecastPanelShell>,
    );
    expect(screen.getByTestId('shell')).toHaveTextContent('已停用');
  });

  it('renders children and footer when ready, and forwards refresh clicks', () => {
    const onRefresh = vi.fn();
    render(
      <ForecastPanelShell
        testId="shell"
        title="预测"
        code="600519"
        state="ready"
        onRefresh={onRefresh}
        refreshLabel="刷新"
        refreshTestId="shell-refresh"
        footer={<span>质量统计</span>}
      >
        <p>内容</p>
      </ForecastPanelShell>,
    );

    const root = screen.getByTestId('shell');
    expect(root).toHaveTextContent('600519');
    expect(screen.getByText('内容')).toBeInTheDocument();
    expect(screen.getByText('质量统计')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('shell-refresh'));
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });
});

describe('OhlcFactorStrip', () => {
  const factors = {
    available: true,
    barsUsed: 80,
    ma: {
      values: { ma5: 105, ma10: 104, ma20: 102, ma30: 100 },
      deviationPct: { ma5: 1.2, ma10: 2.1, ma20: 3.9, ma30: 5.8 },
      slope: { ma5: 0.4, ma10: 0.3, ma20: 0.2, ma30: 0.1 },
      alignmentCn: '多头排列',
    },
    bollinger: {
      pctB: 0.86, bandwidthPct: 7.2, upper: 110, mid: 102, lower: 94,
      stateCn: '布林开口', touchedCn: '触碰上轨',
    },
    volume: {
      ratio5d: 1.8, ratio10d: 1.5,
      ma: { ma5v: 3000, ma10v: 2800, ma20v: 2500 },
      stateCn: '放量', divergenceCn: '价涨量缩（上攻乏力）',
    },
    candle: {
      bodyPct: 1.1, upperWickPct: 22.5, lowerWickPct: 15.0,
      swingLow: 96.5, swingHigh: 112.0, rangePct: 2.3,
    },
    trend: {
      returnsPct: { ret1dPct: 0.4, ret3dPct: 1.2, ret5dPct: 2.8, ret10dPct: 4.1, ret20dPct: 7.5 },
      atr14: 2.4, atrPct: 2.2, realizedVolPct: 1.8,
    },
    signals: {
      maAlignmentCn: '多头排列', bollStateCn: '布林开口', bollTouchedCn: '触碰上轨',
      volumeStateCn: '放量', volumeDivergenceCn: '价涨量缩（上攻乏力）',
      nearSwingHigh: true, nearSwingLow: false,
    },
    dimensionHints: { trend: 'bullish', momentum: 'overbought', volume: 'surge', volatility: 'expansion' },
  };
  const adjustment = {
    mode: 'on', driftDamping: 0.35, meanReversionPct: -0.24,
    wickScale: 1.22, confidenceDelta: -0.05, baseDriftPct: 0.62,
  };

  it('默认折叠只显示一行关键信号，展开后呈现五类因子与调整量', () => {
    render(<OhlcFactorStrip factors={factors} adjustment={adjustment} />);
    const root = screen.getByTestId('dashboard-ohlc-factors');
    expect(root).toHaveTextContent('技术因子');
    expect(root).toHaveTextContent('均线 多头排列');
    expect(root).toHaveTextContent('布林开口');
    expect(root).toHaveTextContent('价涨量缩');
    expect(root).not.toHaveTextContent('前低/前高');

    fireEvent.click(screen.getByTestId('dashboard-ohlc-factors-toggle'));
    expect(root).toHaveTextContent('MA30');
    expect(root).toHaveTextContent('%B');
    expect(root).toHaveTextContent('前低/前高');
    expect(root).toHaveTextContent('实现波动');
    expect(root).toHaveTextContent('漂移衰减');
    expect(root).toHaveTextContent('v2 因子口径');
    expect(root).toHaveTextContent('96.50 / 112.00');
  });

  it('无因子快照时不渲染，旧后端 v1 不受影响', () => {
    render(<OhlcFactorStrip />);
    expect(screen.queryByTestId('dashboard-ohlc-factors')).not.toBeInTheDocument();
  });
});

describe('DirectionSignalStrip', () => {
  const direction: OhlcDirection = {
    schemaVersion: 1, available: true, mode: 'on',
    label: 'down', labelCn: '偏空', baseLabel: 'up', baseLabelCn: '偏多',
    probability: 0.53, confidence: { level: '低', score: 0.42 },
    abstain: false, actionable: false,
    calibration: {
      applied: true, state: 'high_score_reversal', reversalRisk: true,
      lowZone: false, highScoreZone: true, score: 82, bollPctB: 0.8, ma20DeviationPct: 1.2,
      reasons: ['推理评分 82 处于高分区', '反向校准：高分区看涨外推已收敛为偏空'],
    },
    evidence: {
      baseUpRatePct: 47.09, alwaysDownHitRatePct: 52.91,
      empiricalHitRatePct: 53.07, note: '概率为经验频率的有界映射，不是模型置信度',
    },
  };

  it('默认一行显示方向/经验命中/校准状态，并明确不建议按方向行动', () => {
    render(<DirectionSignalStrip direction={direction} />);
    const root = screen.getByTestId('dashboard-ohlc-direction');
    expect(root).toHaveTextContent('次日方向');
    expect(root).toHaveTextContent('偏空');
    expect(root).toHaveTextContent('经验命中 53.1%');
    expect(root).toHaveTextContent('高分区反转校准');
    expect(root).toHaveTextContent('不建议按方向行动');
    expect(root).not.toHaveTextContent('恒定看跌基线');
  });

  it('展开后给出四价隐含方向、校准依据与恒定基线', () => {
    render(<DirectionSignalStrip direction={direction} />);
    fireEvent.click(screen.getByTestId('dashboard-ohlc-direction-toggle'));
    const root = screen.getByTestId('dashboard-ohlc-direction');
    expect(root).toHaveTextContent('偏多');
    expect(root).toHaveTextContent('已发生方向校准');
    expect(root).toHaveTextContent('恒定看跌基线 52.9%');
    expect(root).toHaveTextContent('经验频率');
  });

  it('旧后端无 direction 时不渲染', () => {
    render(<DirectionSignalStrip />);
    expect(screen.queryByTestId('dashboard-ohlc-direction')).not.toBeInTheDocument();
  });
});

describe('ForecastResultHeadline', () => {
  const direction: OhlcDirection = {
    schemaVersion: 1, available: true, mode: 'on',
    label: 'down', labelCn: '偏空', baseLabel: 'up', baseLabelCn: '偏多',
    probability: 0.53, confidence: { level: '低', score: 0.42 },
    abstain: false, actionable: false,
    calibration: {
      applied: true, state: 'high_score_reversal', reversalRisk: true,
      lowZone: false, highScoreZone: true, score: 82, bollPctB: 0.8, ma20DeviationPct: 1.2,
      reasons: ['高分区看涨外推已收敛'],
    },
    evidence: {
      baseUpRatePct: 47.09, alwaysDownHitRatePct: 52.91,
      empiricalHitRatePct: 53.07, note: '经验频率映射',
    },
  };

  it('结果数字与方向结论是主视觉，并给出命中率 vs 恒定基线的诚实对照', () => {
    render(
      <ForecastResultHeadline
        close={38.61}
        changePct={1.23}
        target="2026-12-14"
        confidence={{ level: '中', score: 0.72 }}
        direction={direction}
      />,
    );
    const root = screen.getByTestId('dashboard-ohlc-headline');
    expect(root).toHaveTextContent('38.61');
    expect(root).toHaveTextContent('+1.23%');
    expect(root).toHaveTextContent('次日方向 · 偏空');
    expect(root).toHaveTextContent('不建议按方向行动');
    expect(root).toHaveTextContent('经验命中 53.1%');
    expect(root).toHaveTextContent('恒定看跌基线 52.9%');
    expect(root.querySelector('.text-3xl')?.className).toContain('text-rose-500');
  });

  it('下跌用绿；旧后端无方向信号时如实标注四价隐含，不伪造证据', () => {
    render(
      <ForecastResultHeadline
        close={9.8}
        changePct={-2.0}
        target="2026-12-14"
        confidence={{ level: '低', score: 0.4 }}
      />,
    );
    const root = screen.getByTestId('dashboard-ohlc-headline');
    expect(root).toHaveTextContent('次日方向 · 偏空');
    expect(root).toHaveTextContent('四价隐含方向（旧口径）');
    expect(root.querySelector('.text-3xl')?.className).toContain('text-emerald-500');
    expect(root).not.toHaveTextContent('经验命中');
    expect(root).not.toHaveTextContent('恒定看跌基线');
  });
});

describe('ForecastAccuracySummary headline', () => {
  it('传入 headline 时凸出主结论，且不吞掉原有统计数字', () => {
    render(
      <ForecastAccuracySummary
        testId="accuracy"
        title="历史偏差"
        headline={<span>结果报告 · 方向 52.9% vs 恒定基线 54.6%</span>}
        items={[{ key: 'mape', label: 'MAPE', value: '1.39%' }]}
      />,
    );
    const root = screen.getByTestId('accuracy');
    expect(root).toHaveTextContent('结果报告');
    expect(root).toHaveTextContent('恒定基线 54.6%');
    expect(root).toHaveTextContent('MAPE');
  });

  it('不传 headline 时保持原外观，其他面板不受影响', () => {
    render(<ForecastAccuracySummary testId="accuracy" items={[]} emptyText="暂无偏差样本" />);
    const root = screen.getByTestId('accuracy');
    expect(root).toHaveTextContent('暂无偏差样本');
    expect(root).not.toHaveTextContent('结果报告');
  });
});
