import { describe, expect, it } from 'vitest';
import { calcT0Signals } from '../intradayT0Signals';
import { isLateSessionTime } from '../t0Shared';
import type { KLineBar } from '../../api/kline';

const bar = (i: number, close: number, volume = 1000): KLineBar => ({
  date: `2026-08-04 09:${String(30 + i).padStart(2, '0')}`,
  open: close,
  high: close,
  low: close,
  close,
  volume,
});

describe('calcT0Signals', () => {
  it('returns HOLD placeholder for empty data or invalid preClose', () => {
    expect(calcT0Signals([], 10).currentStatus).toBe('HOLD');
    expect(calcT0Signals([bar(0, 10)], 0).currentStatus).toBe('HOLD');
    const empty = calcT0Signals([], 10);
    expect(empty.currentDesc).toContain('无数据');
  });

  it('stays HOLD during the first 5 minutes (early noise filter)', () => {
    const bars = Array.from({ length: 5 }, (_, i) => bar(i, 10 + i * 0.1));
    const res = calcT0Signals(bars, 10);
    expect(res.currentStatus).toBe('HOLD');
    expect(res.currentDesc).toContain('早盘');
  });

  it('emits SELL_T when price deviates ≥5 grids above VWAP and 0-axis', () => {
    const closes = [10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.8];
    const bars = closes.map((c, i) => bar(i, c));
    const res = calcT0Signals(bars, 10);
    expect(res.currentStatus).toBe('SELL_T');
    expect(res.signals.some((s) => s.type === 'SELL_T')).toBe(true);
    expect(res.signals[0].whiteVal).toBeGreaterThan(10);
  });

  it('emits BUY_T when price deviates ≥5 grids below VWAP and 0-axis', () => {
    const closes = [10.0, 9.9, 9.8, 9.7, 9.6, 9.5, 9.4, 9.3, 9.2];
    const bars = closes.map((c, i) => bar(i, c));
    const res = calcT0Signals(bars, 10);
    expect(res.currentStatus).toBe('BUY_T');
    expect(res.signals.some((s) => s.type === 'BUY_T')).toBe(true);
  });

  it('emits WATCH_SPIKE on 3-min surge with volume spike', () => {
    // 前 8 根平缓上行，最后一根放量急拉
    const closes = [10.0, 10.05, 10.1, 10.15, 10.2, 10.25, 10.3, 10.35, 10.65];
    const bars = closes.map((c, i) => bar(i, c, i === 8 ? 5000 : 1000));
    const res = calcT0Signals(bars, 10);
    expect(res.currentStatus).toBe('WATCH_SPIKE');
    expect(res.signals.some((s) => s.type === 'WATCH_SPIKE')).toBe(true);
  });

  it('emits BACK_VWAP when price returns to VWAP after a SELL_T', () => {
    // 冲高后回落至均线附近
    const closes = [10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.58, 10.39];
    const bars = closes.map((c, i) => bar(i, c));
    const res = calcT0Signals(bars, 10);
    const types = res.signals.map((s) => s.type);
    expect(types.includes('SELL_T')).toBe(true);
    expect(types.includes('BACK_VWAP')).toBe(true);
  });
});

describe('calcT0Signals 2.0 增强（滑动量窗 + 尾盘纪律 + 偏离字段）', () => {
  const lateBar = (i: number, close: number, volume = 1000): KLineBar => ({
    date: `2026-08-04 14:${String(35 + i).padStart(2, '0')}`,
    open: close,
    high: close,
    low: close,
    close,
    volume,
  });

  it('isLateSessionTime 识别 14:40 及之后的时间', () => {
    expect(isLateSessionTime('2026-08-04 14:39')).toBe(false);
    expect(isLateSessionTime('2026-08-04 14:40')).toBe(true);
    expect(isLateSessionTime('2026-08-04 14:58')).toBe(true);
    expect(isLateSessionTime('2026-08-04 15:00')).toBe(true);
    expect(isLateSessionTime('2026-08-04 10:30')).toBe(false);
  });

  it('尾盘（≥14:40）不再发出新开 T 仓的 BUY_T，转 HOLD 纪律提示', () => {
    const closes = [10.0, 9.9, 9.8, 9.7, 9.6, 9.5, 9.4, 9.3, 9.2, 9.1];
    const bars = closes.map((c, i) => lateBar(i, c));
    const res = calcT0Signals(bars, 10);
    expect(res.currentStatus).toBe('HOLD');
    expect(res.currentDesc).toContain('尾盘纪律');
    expect(res.signals.some((s) => s.type === 'BUY_T')).toBe(false);
  });

  it('信号附带偏离格数与 VWAP 字段（供评分与提示使用）', () => {
    const closes = [10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.8];
    const bars = closes.map((c, i) => bar(i, c));
    const res = calcT0Signals(bars, 10);
    const sell = res.signals.find((s) => s.type === 'SELL_T');
    expect(sell).toBeDefined();
    expect(sell!.gridsFromVwap).toBeGreaterThan(3);
    expect(sell!.gridsFromAxis).toBeGreaterThan(5);
    expect(sell!.vwap).toBeGreaterThan(10);
    expect(sell!.isLateSession).toBe(false);
  });
});
