import { describe, expect, it } from 'vitest';
import type { RealtimeQuote } from '../../api/kline';
import type { MultiStockMonitorItem } from '../../stores/multiStockMonitorStore';
import {
  buildMonitorGroups,
  computeMonitorForecastMetrics,
  formatMonitorField,
  getMonitorOrderImbalance,
  type MonitorForecastMetrics,
} from '../monitorMarketView';

const makeItem = (code: string, overrides: Partial<MultiStockMonitorItem> = {}): MultiStockMonitorItem => ({
  code,
  name: `股票${code.slice(-2)}`,
  height: 240,
  wide: false,
  chartPeriod: '1min',
  pinned: false,
  customGroup: '',
  buyPrice: null,
  buyPriceSource: null,
  quantity: null,
  alerts: {
    risePct: null,
    fallPct: null,
    upperPrice: null,
    lowerPrice: null,
    takeProfitPrice: null,
    stopLossPrice: null,
    turnoverMin: null,
    turnoverMax: null,
    volumeRatioMin: null,
  },
  ...overrides,
});

const quote = (code: string, changePct: number, turnoverRate = 2): RealtimeQuote => ({
  stockCode: code,
  price: 10 + changePct,
  changePct,
  turnoverRate,
  isTrading: true,
  updatedAt: '2026-10-20T14:00:00+08:00',
});

describe('monitorMarketView', () => {
  it('sorts pinned rows first and supports numeric sorting direction', () => {
    const items = [
      makeItem('600001'),
      makeItem('600002', { pinned: true }),
      makeItem('600003'),
    ];
    const quotes = new Map([
      ['600001', quote('600001', 1, 4)],
      ['600002', quote('600002', -1, 2)],
      ['600003', quote('600003', 3, 6)],
    ]);

    const groups = buildMonitorGroups({
      items,
      quotes,
      groupMode: 'none',
      sortKey: 'turnoverRate',
      sortDirection: 'desc',
    });
    expect(groups[0].items.map((item) => item.code)).toEqual(['600002', '600003', '600001']);
  });

  it('groups by movement and by user-defined group names', () => {
    const items = [
      makeItem('600001', { customGroup: '核心' }),
      makeItem('600002', { customGroup: '观察' }),
      makeItem('600003', { customGroup: '核心' }),
    ];
    const quotes = new Map([
      ['600001', quote('600001', 2)],
      ['600002', quote('600002', -2)],
      ['600003', quote('600003', 0)],
    ]);
    expect(buildMonitorGroups({
      items,
      quotes,
      groupMode: 'movement',
      sortKey: 'manual',
      sortDirection: 'desc',
    }).map((group) => group.label)).toEqual(['上涨', '下跌', '平盘']);
    expect(buildMonitorGroups({
      items,
      quotes,
      groupMode: 'custom',
      sortKey: 'manual',
      sortDirection: 'desc',
    }).map((group) => group.label)).toEqual(['核心', '观察']);
  });

  it('formats compact fields and derives order imbalance when the feed provides bid/ask volumes', () => {
    const value: RealtimeQuote = {
      ...quote('600001', 2),
      volume: 12_500_000,
      amount: 230_000_000,
      volumeRatio: 2.35,
      bidVolume: 300,
      askVolume: 100,
    };
    expect(formatMonitorField('volume', value)).toBe('1250.0万');
    expect(formatMonitorField('amount', value)).toBe('2.30亿');
    expect(formatMonitorField('changePct', value)).toBe('+2.00%');
    expect(getMonitorOrderImbalance(value)).toBe(50);
    expect(formatMonitorField('bidAskRatio', value)).toBe('+50.00%');
  });

  it('handles 100 stocks and repeated sorting within the interaction budget', () => {
    const items = Array.from({ length: 100 }, (_, index) => makeItem(String(600000 + index)));
    const quotes = new Map(items.map((item, index) => [item.code, quote(item.code, index % 10 - 5, index % 20)]));
    const started = performance.now();
    for (let index = 0; index < 30; index += 1) {
      buildMonitorGroups({
        items,
        quotes,
        groupMode: index % 2 === 0 ? 'movement' : 'none',
        sortKey: index % 3 === 0 ? 'changePct' : 'turnoverRate',
        sortDirection: index % 2 === 0 ? 'desc' : 'asc',
      });
    }
    // A 2-vCPU host can briefly exceed 50 ms while other suites run in
    // parallel; 250 ms still catches algorithmic regressions.
    expect(performance.now() - started).toBeLessThan(250);
  });

  it('derives 开→收 / 低→收 from the fixed prediction and weights them into a value score', () => {
    const metrics = computeMonitorForecastMetrics({ open: 10, low: 9.5, close: 10.2 });
    expect(metrics.openToClose).toBeCloseTo(2, 6);
    expect(metrics.lowToClose).toBeCloseTo(7.368421, 5);
    expect(metrics.value).toBeCloseTo(2 * 0.7 + 7.368421 * 0.3, 4);
  });

  it('degrades to the available metric and ignores invalid prediction prices', () => {
    expect(computeMonitorForecastMetrics({ open: 10, low: null, close: 11 })).toMatchObject({
      openToClose: 10,
      lowToClose: null,
      value: 10,
    });
    expect(computeMonitorForecastMetrics({ open: 10, low: 9, close: null })).toMatchObject({
      openToClose: null,
      lowToClose: null,
      value: null,
    });
    expect(computeMonitorForecastMetrics({ open: 0, low: -1, close: 10 })).toMatchObject({
      openToClose: null,
      lowToClose: null,
      value: null,
    });
    expect(computeMonitorForecastMetrics(null).value).toBeNull();
  });

  it('sorts by predicted value with the most valuable stock first and unpredicted rows last', () => {
    const items = [
      makeItem('600001'),
      makeItem('600002'),
      makeItem('600003'),
      makeItem('600004'),
    ];
    const quotes = new Map([
      ['600001', quote('600001', 1)],
      ['600002', quote('600002', 6)],
      ['600003', quote('600003', 2)],
      ['600004', quote('600004', 3)],
    ]);
    const forecast = new Map<string, MonitorForecastMetrics>([
      // 开→收 2.00% / 低→收 7.37% → 价值 3.61
      ['600001', computeMonitorForecastMetrics({ open: 10, low: 9.5, close: 10.2 })],
      // 开→收 8.00% / 低→收 17.39% → 价值 10.82
      ['600002', computeMonitorForecastMetrics({ open: 10, low: 9.2, close: 10.8 })],
      // 开→收 1.00% / 低→收 6.32% → 价值 2.59
      ['600003', computeMonitorForecastMetrics({ open: 10, low: 9.5, close: 10.1 })],
    ]);
    const forecastOf = (code: string) => forecast.get(code) ?? null;

    const desc = buildMonitorGroups({
      items,
      quotes,
      groupMode: 'none',
      sortKey: 'predValue',
      sortDirection: 'desc',
      forecastOf,
    });
    expect(desc[0].items.map((item) => item.code)).toEqual([
      '600002',
      '600001',
      '600003',
      '600004',
    ]);

    // 升序时价值最低的在前，无预测的仍然靠后
    const asc = buildMonitorGroups({
      items,
      quotes,
      groupMode: 'none',
      sortKey: 'predValue',
      sortDirection: 'asc',
      forecastOf,
    });
    expect(asc[0].items.map((item) => item.code)).toEqual([
      '600003',
      '600001',
      '600002',
      '600004',
    ]);
  });

  it('sorts by 开→收 and 低→收 independently and keeps pinned rows on top', () => {
    const items = [makeItem('600001'), makeItem('600002'), makeItem('600003', { pinned: true })];
    const quotes = new Map([
      ['600001', quote('600001', 1)],
      ['600002', quote('600002', 2)],
      ['600003', quote('600003', 3)],
    ]);
    const forecast = new Map<string, MonitorForecastMetrics>([
      ['600001', computeMonitorForecastMetrics({ open: 10, low: 9.8, close: 10.5 })],
      ['600002', computeMonitorForecastMetrics({ open: 10, low: 9.0, close: 10.2 })],
      ['600003', computeMonitorForecastMetrics({ open: 10, low: 9.9, close: 10.1 })],
    ]);
    const forecastOf = (code: string) => forecast.get(code) ?? null;

    const openClose = buildMonitorGroups({
      items,
      quotes,
      groupMode: 'none',
      sortKey: 'predOpenClose',
      sortDirection: 'desc',
      forecastOf,
    });
    expect(openClose[0].items.map((item) => item.code)).toEqual(['600003', '600001', '600002']);

    const lowClose = buildMonitorGroups({
      items,
      quotes,
      groupMode: 'none',
      sortKey: 'predLowClose',
      sortDirection: 'desc',
      forecastOf,
    });
    expect(lowClose[0].items.map((item) => item.code)).toEqual(['600003', '600002', '600001']);
  });
});
