import { describe, expect, it } from 'vitest';
import {
  buildOhlcRangeLines,
  mergeOhlcRangeIntoPriceRange,
} from '../compactKronosChartLines';

describe('compact Kronos OHLC range lines', () => {
  it('only returns the exact high and low source values', () => {
    expect(buildOhlcRangeLines({
      open: 10,
      high: 11.25,
      low: 9.75,
      close: 10.8,
    })).toEqual([
      { key: 'high', label: 'H', price: 11.25 },
      { key: 'low', label: 'L', price: 9.75 },
    ]);
  });

  it('omits missing or invalid range values without substituting other prices', () => {
    expect(buildOhlcRangeLines({ high: null, low: 9.75 })).toEqual([
      { key: 'low', label: 'L', price: 9.75 },
    ]);
    expect(buildOhlcRangeLines({ high: 0, low: Number.NaN })).toEqual([]);
  });
});

describe('compact Kronos price scale range', () => {
  it('expands the series range so out-of-range H/L stay visible inside the chart', () => {
    expect(mergeOhlcRangeIntoPriceRange({ minValue: 10, maxValue: 10.5 }, {
      high: 12,
      low: 8,
    })).toEqual({ minValue: 8, maxValue: 12 });
  });

  it('keeps the wider series range when the prediction sits inside it', () => {
    expect(mergeOhlcRangeIntoPriceRange({ minValue: 8, maxValue: 13 }, {
      high: 12,
      low: 9,
    })).toEqual({ minValue: 8, maxValue: 13 });
  });

  it('works without a series range and ignores missing or invalid values', () => {
    expect(mergeOhlcRangeIntoPriceRange(null, { high: 12, low: 9 })).toEqual({
      minValue: 9,
      maxValue: 12,
    });
    expect(mergeOhlcRangeIntoPriceRange(null, { high: 12 })).toEqual({
      minValue: 12,
      maxValue: 12,
    });
    const fallback = { minValue: 10, maxValue: 11 };
    expect(mergeOhlcRangeIntoPriceRange(fallback, null)).toBe(fallback);
    expect(mergeOhlcRangeIntoPriceRange(fallback, { high: 0, low: Number.NaN })).toBe(fallback);
  });
});
