import { describe, expect, it } from 'vitest';
import { buildAlertAdvice } from '../alertAdvice';
import type { AlertTriggerItem } from '../../types/alerts';

const base: AlertTriggerItem = {
  id: 1,
  target: '600519',
  status: 'triggered',
  triggeredAt: '2026-08-16T10:00:00+08:00',
};

describe('buildAlertAdvice', () => {
  it('基于买入信号生成低吸建议（含入场/目标/止损与空间）', () => {
    const advice = buildAlertAdvice({
      ...base,
      observedValue: 100,
      decisionSignalSummary: {
        action: 'buy',
        entryLow: 98.5,
        entryHigh: 100.2,
        stopLoss: 96.8,
        targetPrice: 104,
        riskSummary: '大盘偏弱时注意仓位',
      },
    });
    expect(advice).not.toBeNull();
    expect(advice!.action).toBe('低吸');
    expect(advice!.tone).toBe('buy');
    expect(advice!.advice).toContain('入场区间 98.50~100.20 元');
    expect(advice!.advice).toContain('目标价 104.00 元');
    expect(advice!.advice).toContain('止损 96.80 元');
    expect(advice!.spacePct).toBeCloseTo(4, 0);
    expect(advice!.risk).toContain('仓位');
  });

  it('卖出信号生成高抛建议', () => {
    const advice = buildAlertAdvice({
      ...base,
      observedValue: 120,
      decisionSignalSummary: { action: 'sell', entryLow: 118, entryHigh: 121, stopLoss: 124 },
    });
    expect(advice!.action).toBe('高抛');
    expect(advice!.tone).toBe('sell');
    expect(advice!.advice).toContain('止损 124.00 元');
  });

  it('规避信号为风险语气', () => {
    const advice = buildAlertAdvice({
      ...base,
      decisionSignalSummary: { action: 'avoid', riskSummary: '主力资金持续净流出' },
    });
    expect(advice!.action).toBe('规避');
    expect(advice!.tone).toBe('risk');
  });

  it('无决策信号或非触发状态时返回 null', () => {
    expect(buildAlertAdvice({ ...base, decisionSignalSummary: null })).toBeNull();
    expect(buildAlertAdvice(base)).toBeNull();
  });
});
