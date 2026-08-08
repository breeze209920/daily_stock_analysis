import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { calcCES, calcTradingAgeHours } from '../compositeSignal';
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
});
