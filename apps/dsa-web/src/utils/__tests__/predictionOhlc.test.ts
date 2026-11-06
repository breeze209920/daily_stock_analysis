import { describe, expect, it } from 'vitest';
import {
  changePctOf,
  formatSignedPct,
  lowToClosePct,
  normalizeOhlc,
  toFiniteNumber,
  toFinitePrice,
} from '../predictionOhlc';

describe('predictionOhlc', () => {
  it('filters non-finite / non-positive prices instead of rendering NaN', () => {
    expect(toFinitePrice(Number.NaN)).toBeNull();
    expect(toFinitePrice(Number.POSITIVE_INFINITY)).toBeNull();
    expect(toFinitePrice(0)).toBeNull();
    expect(toFinitePrice(-3)).toBeNull();
    expect(toFinitePrice('')).toBeNull();
    expect(toFinitePrice('12.30')).toBe(12.3);
    expect(toFiniteNumber(-4.5)).toBe(-4.5);
    expect(toFiniteNumber(Number.NaN)).toBeNull();
  });

  it('flags partial OHLC and keeps valid values', () => {
    const result = normalizeOhlc({ open: 10, high: 10.5, low: null, close: 10.2 });
    expect(result.open).toBe(10);
    expect(result.low).toBeNull();
    expect(result.issues).toContain('partial');
    expect(result.complete).toBe(false);
    expect(result.hasAny).toBe(true);
    expect(result.anomalous).toBe(false);
  });

  it('tightens impossible high/low around the open-close body', () => {
    const high = normalizeOhlc({ open: 10, high: 9.8, low: 10.4, close: 10.2 });
    expect(high.high).toBe(10.2);
    expect(high.low).toBe(10);
    expect(high.issues).toEqual(expect.arrayContaining(['high_below_body', 'low_above_body']));
    expect(high.anomalous).toBe(true);
    expect(high.complete).toBe(true);
  });

  it('swaps reversed high/low and marks the row', () => {
    const result = normalizeOhlc({ high: 9, low: 11 });
    expect(result.high).toBe(11);
    expect(result.low).toBe(9);
    expect(result.issues).toContain('high_below_low');
  });

  it('marks out-of-band predictions without rewriting values', () => {
    const result = normalizeOhlc(
      { open: 10, high: 16, low: 9.5, close: 15.5 },
      10,
      { maxDeviationPct: 60 },
    );
    expect(result.close).toBe(15.5);
    expect(result.issues).toContain('out_of_band');
    expect(result.anomalous).toBe(true);
  });

  it('can disable band detection for live quotes', () => {
    const result = normalizeOhlc(
      { open: 10, high: 26, low: 9, close: 25 },
      10,
      { maxDeviationPct: 0 },
    );
    expect(result.issues).not.toContain('out_of_band');
  });

  it('computes low-to-close only when both ends are valid', () => {
    expect(lowToClosePct(10, 11)).toBeCloseTo(10, 6);
    expect(lowToClosePct(null, 11)).toBeNull();
    expect(lowToClosePct(10, 9)).toBeNull();
    expect(lowToClosePct(Number.NaN, 11)).toBeNull();
  });

  it('positive change percentage text has a + sign; missing shows --', () => {
    expect(formatSignedPct(1.236)).toBe('+1.24%');
    expect(formatSignedPct(-2.5)).toBe('-2.50%');
    expect(formatSignedPct(null)).toBe('--');
    expect(formatSignedPct(Number.NaN)).toBe('--');
  });

  it('derives change pct from price and previous close', () => {
    expect(changePctOf(11, 10)).toBeCloseTo(10, 6);
    expect(changePctOf(9, 10)).toBeCloseTo(-10, 6);
    expect(changePctOf(10, 0)).toBeNull();
    expect(changePctOf(Number.NaN, 10)).toBeNull();
  });
});
