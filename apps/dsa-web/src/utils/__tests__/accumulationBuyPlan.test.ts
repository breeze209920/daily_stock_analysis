import { describe, expect, it } from 'vitest';

import type { AccumulationZone } from '../../api/capitalAccumulation';
import { buildAccumulationBuyPlan, pickActionableZone } from '../accumulationBuyPlan';

const zone = (overrides: Partial<AccumulationZone> = {}): AccumulationZone => ({
  startDate: '2026-11-02',
  endDate: '2026-11-10',
  grade: 'strong',
  durationDays: 7,
  priceLow: 10,
  priceHigh: 11,
  breakout: false,
  verification: { forwardBars: 5, verdict: 'pending', breakout: false },
  status: 'closed',
  ...overrides,
} as AccumulationZone);

describe('pickActionableZone', () => {
  it('活跃吸筹(status=active)优先于最近闭合区间', () => {
    const zones = [
      zone({ startDate: '2026-11-01', priceLow: 9, priceHigh: 10 }),
      zone({ status: 'active', priceLow: 20, priceHigh: 21 }),
    ];
    const picked = pickActionableZone(zones);
    expect(picked?.priceLow).toBe(20);
    expect(buildAccumulationBuyPlan({ zone: picked! })!.active).toBe(true);
  });

  it('无有效价格时返回 null，不臆造区间', () => {
    expect(pickActionableZone([])).toBeNull();
    expect(pickActionableZone([zone({ priceLow: 0, priceHigh: 0 })])).toBeNull();
  });
});

describe('buildAccumulationBuyPlan', () => {
  it('现价在区间内按现价给关注价，止损=吸筹下沿，数量按 100 股对齐', () => {
    const plan = buildAccumulationBuyPlan({ zone: zone(), currentPrice: 10.5, availableCash: 12_345 });
    expect(plan).not.toBeNull();
    expect(plan!.entryPrice).toBe(10.5);
    expect(plan!.stopPrice).toBe(10);
    expect(plan!.watchHigh).toBe(11);
    expect(plan!.quantity).toBe(1100); // 12345 / 10.5 = 1175 → 1100
    expect(plan!.unavailableReason).toBeNull();
    expect(plan!.disclaimer).toContain('需用户手动确认下单');
  });

  it('现价高于上沿时回落到上沿，不追高', () => {
    const plan = buildAccumulationBuyPlan({ zone: zone(), currentPrice: 12 });
    expect(plan!.entryPrice).toBe(11);
    expect(plan!.reasons.join('')).toContain('不追高');
  });

  it('现价跌破下沿时结构失效，不给买入数量', () => {
    const plan = buildAccumulationBuyPlan({ zone: zone(), currentPrice: 9.5, availableCash: 100_000 });
    expect(plan!.quantity).toBe(0);
    expect(plan!.structureInvalid).toBe(true);
    expect(plan!.unavailableReason).toContain('结构失效');
  });

  it('仅资金未就绪不算结构失效：按钮仍可点开去加载账户（避免按需 SWR 死锁）', () => {
    const plan = buildAccumulationBuyPlan({ zone: zone(), currentPrice: 10.5 });
    expect(plan!.unavailableReason).toContain('资金为 0');
    expect(plan!.structureInvalid).toBe(false);
  });

  it('目标价优先用后端 outlook 上沿，缺省按区间高度等距上移', () => {
    const withOutlook = buildAccumulationBuyPlan({ zone: zone({ outlook: { forwardBars: 10, breakout: false, targetPriceHigh: 12.8 } }) });
    expect(withOutlook!.targetPrice).toBe(12.8);
    const without = buildAccumulationBuyPlan({ zone: zone() });
    expect(without!.targetPrice).toBe(12);
  });

  it('可用资金不足一手时不臆造数量', () => {
    const plan = buildAccumulationBuyPlan({ zone: zone(), currentPrice: 10.5, availableCash: 500 });
    expect(plan!.quantity).toBe(0);
    expect(plan!.unavailableReason).toContain('不足一手');
  });

  it('价格全部缺失时仍按吸筹区间上沿给关注价，不返回 null', () => {
    const plan = buildAccumulationBuyPlan({ zone: zone(), availableCash: 5000 });
    expect(plan!.entryPrice).toBe(11);
    expect(plan!.reasons.some((r) => r.includes('缺少实时行情'))).toBe(true);
  });

  it('无效区间返回 null', () => {
    expect(buildAccumulationBuyPlan({ zone: zone({ priceHigh: 0 }) })).toBeNull();
  });
});
