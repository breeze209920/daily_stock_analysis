import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { calcCES, calcTradingAgeHours, describeIndicators, reconcileForecastTrend } from '../compositeSignal';
import type { MA5StrategyResult } from '../ma5Strategy';

const positiveMa5: MA5StrategyResult = {
  entryStatus: 'allowed',
  entryReason: 'MA5 上行且价格站上 MA5',
} as any;

const negativeMa5: MA5StrategyResult = {
  entryStatus: 'forbidden',
  entryReason: '价格跌破 MA5',
} as any;

// 整个文件固定到 2026-08-04 周二 10:00：calcTradingAgeHours 内部使用 new Date()，
// 不固定系统时间的话，跨过 72h 时效窗口后 calcCES 的共振分支会被误判为高风险。
beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-08-04T10:00:00+08:00')); // 周二
});
afterEach(() => {
  vi.useRealTimers();
});

describe('calcTradingAgeHours', () => {
  it('returns 0 for future or equal report time', () => {
    expect(calcTradingAgeHours('2026-08-04T12:00:00+08:00')).toBe(0);
    expect(calcTradingAgeHours('2026-08-04T10:00:00+08:00')).toBe(0);
  });

  it('subtracts weekend days from report age', () => {
    // 周五 09:00 的报告 → 下周二 10:00 为 97 自然小时，扣除周六周日 48 小时 = 49 小时
    const hours = calcTradingAgeHours('2026-07-31T09:00:00+08:00');
    expect(hours).toBe(49);
  });
});

describe('calcCES', () => {
  it('gives high score and prime verdict for aligned bullish signals', () => {
    const res = calcCES({
      action: 'buy',
      reportTime: '2026-08-04T09:30:00+08:00',
      strategy: positiveMa5,
      currentPrice: 10.5,
      changePct: 2.0,
      volumeRatio: 1.8,
      high: 10.6,
      low: 10.1,
      chip: { avgCost: 10.0, profitRatio: 60 },
      prediction: { model_confidence: 0.9, drawdown: 5 },
    });
    expect(res.score).toBeGreaterThanOrEqual(80);
    expect(res.verdict).toBe('prime_entry');
    expect(res.isAligned).toBe(true);
    expect(res.riskLevel).toBe('low');
    expect(res.confidenceLabel).toContain('极高置信');
    expect(res.signals).toHaveLength(4);
  });

  it('returns avoid verdict for aligned bearish signals', () => {
    const res = calcCES({
      action: 'sell',
      reportTime: '2026-08-04T09:30:00+08:00',
      strategy: negativeMa5,
      currentPrice: 9.2,
      changePct: -3.0,
      volumeRatio: 0.6,
      high: 9.5,
      low: 9.1,
    });
    expect(res.verdict).toBe('avoid');
    expect(res.isAligned).toBe(true);
    // 信号共振但方向为回避：中等风险（做空/减仓场景不放大为高风险）
    expect(res.riskLevel).toBe('medium');
  });

  it('penalizes stale reports (age > 72h) with high risk', () => {
    const res = calcCES({
      action: 'buy',
      reportTime: '2026-07-01T09:30:00+08:00',
      strategy: positiveMa5,
      currentPrice: 10.5,
      changePct: 1.0,
      volumeRatio: 1.0,
    });
    expect(res.riskLevel).toBe('high');
  });

  it('penalizes high drawdown prediction', () => {
    const noPred = calcCES({
      action: 'buy',
      reportTime: '2026-08-04T09:30:00+08:00',
      strategy: positiveMa5,
      currentPrice: 10.5,
      changePct: 1.0,
      volumeRatio: 1.0,
    });
    const withRisk = calcCES({
      action: 'buy',
      reportTime: '2026-08-04T09:30:00+08:00',
      strategy: positiveMa5,
      currentPrice: 10.5,
      changePct: 1.0,
      volumeRatio: 1.0,
      prediction: { drawdown: 20 },
    });
    expect(withRisk.score).toBeLessThan(noPred.score);
  });

  it('marks conflicting signals as not aligned', () => {
    const res = calcCES({
      action: 'buy',
      reportTime: '2026-08-04T09:30:00+08:00',
      strategy: negativeMa5,
      currentPrice: 10.0,
      changePct: 0.5,
      volumeRatio: 1.0,
    });
    expect(res.isAligned).toBe(false);
  });

  it('downgrades prime entry when K-line engine reports reduce', () => {
    const res = calcCES({
      action: 'buy',
      engineAction: 'reduce',
      reportTime: '2026-08-04T09:30:00+08:00',
      strategy: positiveMa5,
      currentPrice: 10.5,
      changePct: 2.0,
      volumeRatio: 1.8,
      high: 10.6,
      low: 10.1,
      chip: { avgCost: 10.0, profitRatio: 60 },
      prediction: { model_confidence: 0.9, drawdown: 5 },
    });

    expect(res.score).toBeGreaterThanOrEqual(80);
    expect(res.verdict).toBe('standby');
    expect(res.riskLevel).toBe('medium');
    expect(res.confidenceLabel).toContain('动作分歧');
    expect(res.confidenceLabel).not.toContain('极高置信');
    expect(res.timingAdvice).toContain('K线引擎提示减仓');
  });

  it('turns a K-line engine sell conflict into avoid', () => {
    const res = calcCES({
      action: 'buy',
      engineAction: 'strong_sell',
      reportTime: '2026-08-04T09:30:00+08:00',
      strategy: positiveMa5,
      currentPrice: 10.5,
      changePct: 2.0,
      volumeRatio: 1.8,
      high: 10.6,
      low: 10.1,
      chip: { avgCost: 10.0, profitRatio: 60 },
    });

    expect(res.verdict).toBe('avoid');
    expect(res.color).toBe('#ef4444');
    expect(res.timingAdvice).toContain('K线引擎提示卖出');
  });
});

describe('reconcileForecastTrend', () => {
  it('marks a bullish label with non-positive 3d change as conflicting', () => {
    expect(reconcileForecastTrend('强烈看多', -0.19)).toContain('震荡分歧');
  });

  it('marks a bearish label with positive 3d change as conflicting', () => {
    expect(reconcileForecastTrend('看空', 0.8)).toContain('震荡分歧');
  });

  it('keeps the label when direction and magnitude agree', () => {
    expect(reconcileForecastTrend('看多', 1.2)).toBe('看多');
    expect(reconcileForecastTrend('看空', -1.2)).toBe('看空');
  });
});

describe('技术维度降级（MACD/RSI/KDJ）', () => {
  it('MA5 策略缺失时用真实技术指标降级，不再显示无技术数据', () => {
    const res = calcCES({
      action: 'buy',
      reportTime: '2026-08-04T09:30:00+08:00',
      strategy: null,
      indicators: { macdDIF: 0.12, macdDEA: 0.05, rsi: 62, kdjK: 68, kdjD: 55, kdjJ: 94 },
      currentPrice: 10.0,
      changePct: 3.7,
      volumeRatio: 1.7,
    });
    const tech = res.signals[1];
    expect(tech.label).not.toContain('无技术数据');
    expect(tech.label).toContain('MACD金叉');
    expect(tech.label).toContain('RSI62');
    expect(tech.score).toBeGreaterThan(15);
  });

  it('指标与行情完全缺失时仍降级为无技术数据', () => {
    const res = calcCES({
      action: 'buy',
      reportTime: '2026-08-04T09:30:00+08:00',
      strategy: null,
      indicators: null,
      currentPrice: 10.0,
      changePct: 1.0,
      volumeRatio: 1.0,
    });
    expect(res.signals[1].label).toBe('无技术数据');
  });

  it('describeIndicators 标记超买/超卖状态', () => {
    const overbought = describeIndicators({ macdDIF: 0.1, macdDEA: 0.05, rsi: 72, kdjK: 88, kdjD: 70, kdjJ: 110 });
    expect(overbought?.desc).toContain('超买');
    expect(overbought?.status).toBe('positive');
    const oversold = describeIndicators({ macdDIF: -0.1, macdDEA: -0.05, rsi: 28, kdjK: 15, kdjD: 20, kdjJ: 5 });
    expect(oversold?.desc).toContain('超卖');
  });
});

describe('筹码维度丰富化', () => {
  it('展示集中度/获利比例/主力动向', () => {
    const res = calcCES({
      action: 'buy',
      reportTime: '2026-08-04T09:30:00+08:00',
      strategy: positiveMa5,
      currentPrice: 34.75,
      changePct: 3.7,
      volumeRatio: 1.7,
      chip: { avgCost: 32.5, profitRatio: 0.92, concentration90: 0.085, mainForceTrend: 'accumulating' },
    });
    const chipSignal = res.signals[3];
    expect(chipSignal.label).toContain('均成本上方');
    expect(chipSignal.desc).toContain('集中度8.5%');
    expect(chipSignal.desc).toContain('获利92%');
    expect(chipSignal.desc).toContain('主力吸筹');
  });
});

describe('关联性分析 coherenceNotes', () => {
  it('放量上攻量价关系与技术共振（量比1.7 × 涨幅3.7%）', () => {
    const res = calcCES({
      action: 'buy',
      reportTime: '2026-08-04T09:30:00+08:00',
      strategy: positiveMa5,
      indicators: { macdDIF: 0.12, macdDEA: 0.05, rsi: 62, kdjK: 68, kdjD: 55 },
      currentPrice: 34.75,
      changePct: 3.7,
      volumeRatio: 1.7,
    });
    expect(res.coherenceNotes.some((n) => n.includes('放量上攻'))).toBe(true);
    expect(res.coherenceNotes.some((n) => n.includes('共振'))).toBe(true);
  });

  it('AI 建议与技术面一致性评估', () => {
    const res = calcCES({
      action: 'buy',
      reportTime: '2026-08-04T09:30:00+08:00',
      strategy: positiveMa5,
      currentPrice: 10.0,
      changePct: 1.0,
      volumeRatio: 1.0,
    });
    expect(res.coherenceNotes.some((n) => n.includes('AI 建议') && n.includes('一致'))).toBe(true);
  });

  it('上涨中主力派发给出拉高出货提示', () => {
    const res = calcCES({
      action: 'buy',
      reportTime: '2026-08-04T09:30:00+08:00',
      strategy: positiveMa5,
      chip: { avgCost: 32.5, mainForceTrend: 'distributing' },
      currentPrice: 34.75,
      changePct: 3.7,
      volumeRatio: 1.7,
    });
    expect(res.coherenceNotes.some((n) => n.includes('主力派发'))).toBe(true);
  });
});
