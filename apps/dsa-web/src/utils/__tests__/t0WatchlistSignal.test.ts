import { describe, expect, it, vi } from 'vitest';
import { calcT0WatchlistSignal } from '../t0WatchlistSignal';
import { T0_GRID_PCT } from '../t0Shared';
import type { RealtimeQuote } from '../../api/kline';

// 做T信号尾盘纪律（北京时间 14:40 后强制平仓）会让测试产生时间依赖，
// 固定为非尾盘时段，保证用例在任何运行时间稳定通过
vi.mock('../t0Shared', async () => {
  const actual = await vi.importActual<typeof import('../t0Shared')>('../t0Shared');
  return { ...actual, isSettlementPhaseNow: () => false };
});

const baseQuote = (overrides: Partial<RealtimeQuote>): RealtimeQuote => ({
  stockCode: '600001',
  price: 10.0,
  prevClose: 10.0,
  high: 10.3,
  low: 9.7,
  changePct: 0,
  volumeRatio: 1.0,
  isTrading: true,
  marketPhase: 'intraday',
  updatedAt: '2026-08-04T10:00:00+08:00',
  ...overrides,
});

describe('calcT0WatchlistSignal', () => {
  it('returns NO_TRADE when price or prevClose is missing', () => {
    const s1 = calcT0WatchlistSignal(baseQuote({ price: undefined }));
    expect(s1.action).toBe('NO_TRADE');
    expect(s1.label).toBe('无行情');

    const s2 = calcT0WatchlistSignal(baseQuote({ prevClose: undefined }));
    expect(s2.action).toBe('NO_TRADE');
  });

  it('returns NO_TRADE outside trading hours', () => {
    const s = calcT0WatchlistSignal(
      baseQuote({ isTrading: false, marketPhase: 'postmarket', price: 10.3 }),
    );
    expect(s.action).toBe('NO_TRADE');
    expect(s.label).toBe('已收盘');
  });

  it('returns SELL_T when price is ≥5 grids above VWAP', () => {
    // vwap = amount/volume = 100000/10000 = 10.0; price 10.30 → 上偏 6 格
    const s = calcT0WatchlistSignal(
      baseQuote({
        price: 10.3,
        amount: 100000,
        volume: 10000,
        changePct: 3.0,
        high: 10.35,
        low: 9.9,
        volumeRatio: 1.6,
      }),
    );
    expect(s.action).toBe('SELL_T');
    expect(s.label).toBe('高抛');
    expect(s.gridsFromVwap).toBeGreaterThanOrEqual(5);
    expect(s.entryHint).toContain('10.00');
  });

  it('returns BUY_T when price is ≥5 grids below VWAP', () => {
    const s = calcT0WatchlistSignal(
      baseQuote({
        price: 9.7,
        amount: 100000,
        volume: 10000,
        changePct: -3.0,
        high: 10.2,
        low: 9.6,
      }),
    );
    expect(s.action).toBe('BUY_T');
    expect(s.label).toBe('低吸');
    expect(s.gridsFromVwap).toBeLessThanOrEqual(-5);
    expect(s.stopHint).toContain('止损');
  });

  it('returns HOLD (管住双手) when within 3 grids of VWAP', () => {
    const s = calcT0WatchlistSignal(
      baseQuote({
        price: 10.05,
        amount: 100000,
        volume: 10000,
        changePct: 0.5,
        high: 10.2,
        low: 9.8,
      }),
    );
    expect(s.action).toBe('HOLD');
    expect(s.label).toBe('管住双手');
  });

  it('returns HOLD with 空间极小 when amplitude is below 1%', () => {
    const s = calcT0WatchlistSignal(
      baseQuote({
        price: 10.05,
        amount: 100000,
        volume: 10000,
        changePct: 0.5,
        high: 10.04,
        low: 9.99,
      }),
    );
    expect(s.action).toBe('HOLD');
    expect(s.label).toBe('空间极小');
  });

  it('returns WATCH_SPIKE on sharp volume surge above VWAP', () => {
    // 最近 6 笔历史价格快速上行：斜率 > 4 格
    const history = [10.0, 10.05, 10.1, 10.15, 10.2, 10.3];
    const s = calcT0WatchlistSignal(
      baseQuote({
        price: 10.3,
        amount: 100000,
        volume: 10000,
        changePct: 3.0,
        high: 10.35,
        low: 9.9,
        volumeRatio: 1.5,
      }),
      history,
    );
    expect(s.action).toBe('WATCH_SPIKE');
    expect(s.label).toBe('急冲观察');
  });

  it('exposes a consistent grid percentage constant', () => {
    expect(T0_GRID_PCT).toBe(0.5);
  });
});

describe('t0WatchlistSignal 2.0 增强（波动率动态止损）', () => {
  it('BUY_T 止损位随日内真实波幅放大（2×ATR 动态止损）', () => {
    // 高波动：H-L=0.6（10.3→9.7），2×TR=1.2 > 1.5%×9.7=0.1455 → 止损=9.7-1.2=8.50
    const s = calcT0WatchlistSignal(
      baseQuote({
        price: 9.7,
        amount: 100000,
        volume: 10000,
        changePct: -3.0,
        high: 10.3,
        low: 9.7,
        open: 10.0,
        prevClose: 10.0,
      }),
    );
    expect(s.action).toBe('BUY_T');
    expect(s.stopHint).toContain('8.50');
    expect(s.stopHint).toContain('2×ATR');
  });

  it('缺失高低价时退化为最小百分比缓冲（-1.5%）', () => {
    // 无 high/low → TR 不可估，止损 = 9.7×0.985 ≈ 9.55
    const s = calcT0WatchlistSignal(
      baseQuote({
        price: 9.7,
        amount: 100000,
        volume: 10000,
        changePct: -3.0,
        high: undefined,
        low: undefined,
        prevClose: 10.0,
      }),
    );
    expect(s.action).toBe('BUY_T');
    expect(s.stopHint).toContain('9.55');
    expect(s.stopHint).toContain('-1.5%');
  });
});
