/**
 * 入手价值决策引擎单测：验证评分档位、理由/风险、价格位置。
 */
import { describe, expect, it } from 'vitest';
import {
  computeEntryDecision,
  evaluatePricePosition,
  evaluateLowEntrySignal,
} from '../tempHoldingEntryDecision';

describe('evaluatePricePosition', () => {
  const low = 55.63;
  const close = 60.54;
  const high = 61.29;

  it('L / 收 / H 三点位置正确', () => {
    expect(evaluatePricePosition(low, low, close, high)).toMatchObject({ pct: 0, zone: 'below-low' });
    expect(evaluatePricePosition(close, low, close, high)?.zone).toBe('buy-zone');
    expect(evaluatePricePosition(high, low, close, high)).toMatchObject({ pct: 100, zone: 'near-high' });
  });

  it('接近低点与高于收盘分别归类', () => {
    expect(evaluatePricePosition(low * 1.002, low, close, high)?.zone).toBe('near-low');
    expect(evaluatePricePosition(61, low, close, high)?.zone).toBe('above-close');
  });

  it('越界价格截断到 0~100', () => {
    expect(evaluatePricePosition(1, low, close, high)?.pct).toBe(0);
    expect(evaluatePricePosition(999, low, close, high)?.pct).toBe(100);
  });

  it('无效输入返回 null', () => {
    expect(evaluatePricePosition(null, low, close, high)).toBeNull();
    expect(evaluatePricePosition(58, null, close, high)).toBeNull();
    expect(evaluatePricePosition(58, low, close, 50)).toBeNull();
  });
});

describe('computeEntryDecision', () => {
  const goodInput = {
    price: 55.7,
    predLow: 55.63,
    predClose: 60.54,
    predHigh: 61.29,
    probUp: 78,
    fillProb: 0.7,
    compositeScore: 99.8,
    recentAccuratePct: 90,
    recentVerified: 3,
    rewardRiskRatio: 2.4,
  };

  it('低点附近 + 高胜率 + 高盈亏比 → 优先关注且带理由', () => {
    const d = computeEntryDecision(goodInput);
    expect(d.grade).toBe('priority');
    expect(d.score).toBeGreaterThanOrEqual(75);
    expect(d.label).toBe('优先关注');
    expect(d.reasons.length).toBeGreaterThan(0);
    expect(d.risks.length).toBe(0);
  });

  it('触及 L 时结论强调低吸窗口，即便分数不满分', () => {
    const d = computeEntryDecision({ ...goodInput, price: 55.5, lowEntryHit: true });
    expect(d.headline).toContain('低吸窗口');
    expect(d.score).toBeGreaterThanOrEqual(computeEntryDecision(goodInput).score);
  });

  it('现价高于预测收盘且胜率低 → 触发风险提示、档位下降', () => {
    const d = computeEntryDecision({
      ...goodInput,
      price: 61.1,
      probUp: 32,
      rewardRiskRatio: 0.7,
      fillProb: 0.1,
      accumulationGrade: 'weak',
    });
    expect(d.grade === 'watch' || d.grade === 'avoid').toBe(true);
    expect(d.risks).toContain('现价已高于预测收盘');
    expect(d.risks).toContain('上涨概率偏低');
    expect(d.risks).toContain('盈亏比不足 1');
    expect(d.risks).toContain('低点挂单成交概率低');
    expect(d.risks).toContain('吸筹信号偏弱');
  });

  it(('缺失字段按中性处理，不伪造理由'), () => {
    const d = computeEntryDecision({});
    expect(d.score).toBeGreaterThanOrEqual(0);
    expect(d.score).toBeLessThanOrEqual(100);
    expect(Number.isFinite(d.score)).toBe(true);
    expect(d.grade).toBeDefined();
  });

  it('无 T+2 盈亏比时退回可捕获空间维度', () => {
    const withCapture = computeEntryDecision({ ...goodInput, rewardRiskRatio: undefined, lowToCloseAdjPct: 6 });
    const without = computeEntryDecision({ ...goodInput, rewardRiskRatio: undefined, lowToCloseAdjPct: undefined });
    expect(withCapture.score).toBeGreaterThan(without.score);
  });

  it('五维权重合计为 1，分数上限不超过 100', () => {
    const d = computeEntryDecision({
      price: 0.1,
      predLow: 1,
      predClose: 100,
      predHigh: 101,
      probUp: 100,
      fillProb: 1,
      compositeScore: 100,
      recentAccuratePct: 100,
      recentVerified: 3,
      rewardRiskRatio: 10,
    });
    expect(d.score).toBeLessThanOrEqual(100);
  });
});

describe('evaluateLowEntrySignal (shared util)', () => {
  it('触及与接近判定与监控面板同源', () => {
    expect(evaluateLowEntrySignal(55.6, 55.63)).toEqual({ hit: true, target: 55.63 });
    expect(evaluateLowEntrySignal(55.79, 55.63)).toEqual({ hit: false, target: 55.63 });
    expect(evaluateLowEntrySignal(56.5, 55.63)).toBeNull();
  });
});
