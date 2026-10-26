import { describe, expect, it } from 'vitest';
import type { MultiStockMonitorItem } from '../../stores/multiStockMonitorStore';
import {
  evaluateMonitorAlerts,
  evaluateMonitorHlAlert,
  validateMonitorAlertConfig,
  type MonitorQuoteSnapshot,
} from '../multiStockMonitorAlerts';

const item = (overrides: Partial<MultiStockMonitorItem> = {}): MultiStockMonitorItem => ({
  code: '600519',
  name: '贵州茅台',
  height: 320,
  wide: false,
  chartPeriod: '1min',
  pinned: false,
  customGroup: '',
  buyPrice: 100,
  buyPriceSource: 'manual',
  quantity: null,
  alerts: {
    risePct: 5,
    fallPct: 3,
    upperPrice: 110,
    lowerPrice: 95,
    takeProfitPrice: 108,
    stopLossPrice: 96,
    turnoverMin: 3,
    turnoverMax: 8,
    volumeRatioMin: null,
  },
  ...overrides,
});

const quotes = (quote: MonitorQuoteSnapshot) => new Map([['600519', quote]]);

describe('multiStockMonitorAlerts', () => {
  it('uses inclusive boundaries for price, exit and turnover alerts', () => {
    const result = evaluateMonitorAlerts(
      [item()],
      quotes({
        price: 108,
        changePct: 5,
        turnoverRate: 3,
      }),
    );
    expect(result.newAlerts.map((alert) => alert.type)).toEqual([
      'price_rise',
      'take_profit',
      'turnover_range',
    ]);
  });

  it('does not repeat an alert while the same condition stays active', () => {
    const first = evaluateMonitorAlerts(
      [item()],
      quotes({ price: 96, changePct: -3, turnoverRate: 9 }),
    );
    expect(first.newAlerts.map((alert) => alert.type)).toEqual([
      'price_fall',
      'stop_loss',
    ]);

    const second = evaluateMonitorAlerts(
      [item()],
      quotes({ price: 95.8, changePct: -4, turnoverRate: 9 }),
      first.activeKeys,
    );
    expect(second.newAlerts).toHaveLength(0);
  });

  it('re-arms an alert after the condition clears and crosses again', () => {
    const first = evaluateMonitorAlerts([item()], quotes({ price: 111, changePct: 6 }));
    const cleared = evaluateMonitorAlerts(
      [item()],
      quotes({ price: 106, changePct: 2 }),
      first.activeKeys,
    );
    expect(cleared.activeKeys.size).toBe(0);

    const again = evaluateMonitorAlerts([item()], quotes({ price: 111, changePct: 6 }));
    expect(again.newAlerts.some((alert) => alert.type === 'price_rise')).toBe(true);
  });

  it('supports a volume-ratio threshold as an independent alert dimension', () => {
    const result = evaluateMonitorAlerts(
      [item({ alerts: { ...item().alerts, volumeRatioMin: 2.5 } })],
      quotes({ price: 100, changePct: 1, volumeRatio: 2.5 }),
    );
    expect(result.newAlerts.map((alert) => alert.type)).toContain('volume_ratio');
  });

  it('validates turnover ranges, exit lines and buy-price relationships', () => {
    const errors = validateMonitorAlertConfig(
      {
        risePct: -1,
        fallPct: 3,
        upperPrice: 0,
        lowerPrice: null,
        takeProfitPrice: 99,
        stopLossPrice: 101,
        turnoverMin: 9,
        turnoverMax: 3,
        volumeRatioMin: null,
      },
      100,
    );
    expect(errors).toContain('上涨幅度必须是大于等于 0 的数字');
    expect(errors).toContain('固定上破价必须是大于 0 的数字');
    expect(errors).toContain('换手率上限不能低于下限');
    expect(errors).toContain('止盈线必须高于止损线');
    expect(errors).toContain('止盈线必须高于买入价');
    expect(errors).toContain('止损线必须低于买入价');
  });
});

describe('evaluateMonitorHlAlert', () => {
  const forecast = { high: 11.2, low: 9.7 };

  it('marks a hit when price reaches or breaks the forecast high', () => {
    expect(evaluateMonitorHlAlert(11.2, forecast)).toEqual({
      tone: 'high',
      hit: true,
      target: 11.2,
    });
    expect(evaluateMonitorHlAlert(11.45, forecast)).toEqual({
      tone: 'high',
      hit: true,
      target: 11.2,
    });
  });

  it('marks a hit when price reaches or breaks the forecast low', () => {
    expect(evaluateMonitorHlAlert(9.7, forecast)).toEqual({
      tone: 'low',
      hit: true,
      target: 9.7,
    });
  });

  it('marks a near warning inside the 0.3% buffer without a hit', () => {
    expect(evaluateMonitorHlAlert(11.17, forecast)).toEqual({
      tone: 'high',
      hit: false,
      target: 11.2,
    });
    expect(evaluateMonitorHlAlert(9.72, forecast)).toEqual({
      tone: 'low',
      hit: false,
      target: 9.7,
    });
  });

  it('returns null when price is inside the range or inputs are invalid', () => {
    expect(evaluateMonitorHlAlert(10.3, forecast)).toBeNull();
    expect(evaluateMonitorHlAlert(null, forecast)).toBeNull();
    expect(evaluateMonitorHlAlert(10, null)).toBeNull();
    expect(evaluateMonitorHlAlert(10, { high: null, low: null })).toBeNull();
    expect(evaluateMonitorHlAlert(10, { high: 9, low: 10 })).toBeNull();
  });
});
