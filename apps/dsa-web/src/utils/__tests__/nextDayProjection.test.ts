import { describe, expect, it } from 'vitest';
import { alignPredictedPathToProjection, formatTradingDateLabel } from '../nextDayProjection';

describe('formatTradingDateLabel', () => {
  it('appends the Chinese weekday used by the 甲乙K线分析预测 card', () => {
    expect(formatTradingDateLabel('2026-10-12')).toBe('2026-10-12（周一）');
    expect(formatTradingDateLabel('2026-10-10')).toBe('2026-10-10（周六）');
  });

  it('falls back to 待定 for empty input', () => {
    expect(formatTradingDateLabel(undefined)).toBe('待定');
    expect(formatTradingDateLabel(null)).toBe('待定');
    expect(formatTradingDateLabel('')).toBe('待定');
    expect(formatTradingDateLabel('   ')).toBe('待定');
  });

  it('keeps timed / numeric time axes untouched instead of truncating them', () => {
    expect(formatTradingDateLabel('1791234567890')).toBe('1791234567890');
    expect(formatTradingDateLabel('2026-10-12 09:30')).toBe('2026-10-12 09:30');
  });

  it('tolerates a trailing time when the caller asks for a date-only label', () => {
    expect(formatTradingDateLabel('2026-10-12T00:00:00', { dateOnly: true })).toBe('2026-10-12（周一）');
    expect(formatTradingDateLabel('2026-10-12', { dateOnly: true })).toBe('2026-10-12（周一）');
  });
});

describe('alignPredictedPathToProjection', () => {
  const projection = { open: 9.98, high: 10.3, low: 9.9, close: 10.05 };
  const bars = () => [
    { date: '2026-10-12', open: 10.0, high: 10.5, low: 9.8, close: 10.2 },
    { date: '2026-10-13', open: 10.21, high: 10.6, low: 10.1, close: 10.4 },
    { date: '2026-10-14', open: 10.4, high: 10.9, low: 10.3, close: 10.7 },
  ];

  it('rewrites the first bar to the card四价 and shifts the rest by the same delta', () => {
    const input = bars();
    const aligned = alignPredictedPathToProjection(input, projection, {
      targetDate: '2026-10-12',
      lastHistoryDate: '2026-10-09',
    });

    expect(aligned[0]).toMatchObject({ ...projection, date: '2026-10-12' });
    // delta = 卡片收盘 10.05 - 原始首根收盘 10.20 = -0.15
    expect(aligned[1].open).toBeCloseTo(10.06, 10);
    expect(aligned[1].high).toBeCloseTo(10.45, 10);
    expect(aligned[1].low).toBeCloseTo(9.95, 10);
    expect(aligned[1].close).toBeCloseTo(10.25, 10);
    expect(aligned[2].close).toBeCloseTo(10.55, 10);
  });

  it('preserves the absolute gaps between consecutive bars', () => {
    const aligned = alignPredictedPathToProjection(bars(), projection, {});
    expect(aligned[1].close - aligned[0].close).toBeCloseTo(10.4 - 10.2, 10);
    expect(aligned[2].close - aligned[1].close).toBeCloseTo(10.7 - 10.4, 10);
  });

  it('does not mutate the input array or its bars', () => {
    const input = bars();
    alignPredictedPathToProjection(input, projection, {});
    expect(input[0].close).toBe(10.2);
    expect(input[1].close).toBe(10.4);
  });

  it('returns the input untouched when any card price is missing or non-positive', () => {
    const input = bars();
    expect(alignPredictedPathToProjection(input, null)).toBe(input);
    expect(alignPredictedPathToProjection(input, { ...projection, high: null })).toBe(input);
    expect(alignPredictedPathToProjection(input, { ...projection, low: 0 })).toBe(input);
    expect(alignPredictedPathToProjection(input, { ...projection, close: Number.NaN })).toBe(input);
  });

  it('returns an empty array for empty input', () => {
    expect(alignPredictedPathToProjection([], projection)).toEqual([]);
  });

  it('retargets the first bar date only when the time axis stays ordered', () => {
    const reorderRisk = [
      { date: '2026-10-08', open: 10.0, high: 10.4, low: 9.9, close: 10.1 },
      { date: '2026-10-09', open: 10.1, high: 10.5, low: 10.0, close: 10.2 },
    ];
    const kept = alignPredictedPathToProjection(reorderRisk, projection, {
      targetDate: '2026-10-12',
      lastHistoryDate: '2026-10-07',
    });
    expect(kept[0].date).toBe('2026-10-08');

    const retargetable = [
      { date: '2026-10-08', open: 10.0, high: 10.4, low: 9.9, close: 10.1 },
      { date: '2026-10-13', open: 10.1, high: 10.5, low: 10.0, close: 10.2 },
    ];
    const moved = alignPredictedPathToProjection(retargetable, projection, {
      targetDate: '2026-10-12',
      lastHistoryDate: '2026-10-07',
    });
    expect(moved[0].date).toBe('2026-10-12');
  });

  it('keeps the date when the target is not after the last history bar', () => {
    const kept = alignPredictedPathToProjection(bars(), projection, {
      targetDate: '2026-10-09',
      lastHistoryDate: '2026-10-09',
    });
    expect(kept[0].date).toBe('2026-10-12');
  });
});
