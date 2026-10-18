import { describe, expect, it } from 'vitest';
import { buildFourPriceDecision, hasCompleteFourPrice } from '../fourPriceDecision';

describe('fourPriceDecision', () => {
  it('derives a bullish decision from the canonical four-price snapshot', () => {
    const decision = buildFourPriceDecision({
      currentPrice: 10.08,
      prediction: {
        open: 10.12,
        high: 10.66,
        low: 9.98,
        close: 10.48,
        prevClose: 10,
        probUp: 63,
        confidence: 72,
        source: 'engine',
        asOfDate: '2026-10-16',
        targetDate: '2026-10-19',
        note: '四价测试',
      },
      summary: {
        analysisSummary: '',
        operationAdvice: '持有',
        trendPrediction: '',
        sentimentScore: 50,
      },
    });

    expect(decision.available).toBe(true);
    expect(decision.direction).toBe('bullish');
    expect(decision.sentimentScore).toBeGreaterThan(50);
    expect(decision.closePositionPct).toBeCloseTo(73.5, 1);
    expect(decision.probUp).toBe(63);
    expect(decision.thesis).toContain('开 10.12、高 10.66、低 9.98、收 10.48');
    expect(decision.radar.find((item) => item.key === 'probability')?.score).toBe(63);
  });

  it('turns a weak close into a defensive action instead of trusting legacy advice', () => {
    const decision = buildFourPriceDecision({
      currentPrice: 10.55,
      prediction: {
        open: 10.3,
        high: 10.62,
        low: 9.8,
        close: 9.92,
        prevClose: 10.5,
        probUp: 28,
        confidence: 61,
        source: 'panel',
        asOfDate: '2026-10-16',
        targetDate: '2026-10-19',
        note: '四价测试',
      },
      summary: {
        analysisSummary: '',
        operationAdvice: '买入',
        trendPrediction: '看多',
        sentimentScore: 78,
      },
    });

    expect(decision.direction).toBe('bearish');
    expect(['reduce', 'sell', 'avoid']).toContain(decision.action);
    expect(decision.actionLabel).not.toBe('分批买入');
    expect(decision.exit).toContain('跌破 9.80 继续离场');
  });

  it('keeps missing probability explicit and does not fabricate a score', () => {
    const decision = buildFourPriceDecision({
      currentPrice: 10,
      prediction: {
        open: 10,
        high: 10.3,
        low: 9.8,
        close: 10.1,
        prevClose: 9.9,
        probUp: null,
        confidence: null,
        source: 'engine',
        asOfDate: '2026-10-16',
        targetDate: '2026-10-19',
        note: '四价测试',
      },
    });

    expect(decision.probUp).toBeNull();
    expect(decision.radar.find((item) => item.key === 'probability')?.score).toBeNull();
    expect(decision.basis.join(' ')).toContain('模型未给出上涨概率');
  });

  it('requires all four prices before exposing an actionable decision', () => {
    expect(hasCompleteFourPrice({ open: 10, high: 10.5, low: 9.8, close: 10.2 })).toBe(true);
    expect(hasCompleteFourPrice({ open: 10, high: 10.5, low: 9.8 })).toBe(false);
    expect(buildFourPriceDecision({ prediction: { open: 10, high: 10.5 } }).available).toBe(false);
  });
});
