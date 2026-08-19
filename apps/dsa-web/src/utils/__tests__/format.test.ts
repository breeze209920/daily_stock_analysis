import { describe, expect, it } from 'vitest';
import {
  formatDateTime,
  formatDate,
  formatNumber,
  formatNumberTrim,
  formatPercent,
  formatConfidence,
  toDateInputValue,
  getRecentStartDate,
  getTodayInShanghai,
  formatReportType,
} from '../format';

describe('format utils', () => {
  it('formats ISO timestamps with zh-CN style', () => {
    const out = formatDateTime('2026-08-04T10:00:00+08:00');
    expect(out).not.toBe('—');
    expect(out).toContain('2026');
  });

  it('returns — for empty values and raw value for unparsable input', () => {
    expect(formatDateTime(null)).toBe('—');
    expect(formatDateTime(undefined)).toBe('—');
    expect(formatDateTime('not-a-date')).toBe('not-a-date');
    expect(formatDate('')).toBe('—');
  });

  it('converts Date to YYYY-MM-DD input value', () => {
    expect(toDateInputValue(new Date(2026, 7, 4))).toBe('2026-08-04');
  });

  it('returns Shanghai-timezone YYYY-MM-DD strings', () => {
    expect(getTodayInShanghai()).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(getRecentStartDate(7)).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });

  it('maps report types to readable labels', () => {
    expect(formatReportType('daily')).toBeTruthy();
    expect(formatReportType('')).toBeTruthy();
    expect(formatReportType(undefined)).toBeTruthy();
  });

  it('formatNumberTrim: 语义快照（空值/非法值/尾零）', () => {
    expect(formatNumberTrim(null)).toBe('-');
    expect(formatNumberTrim(undefined)).toBe('-');
    expect(formatNumberTrim(Number.NaN)).toBe('-');
    expect(formatNumberTrim(Number.POSITIVE_INFINITY)).toBe('-');
    expect(formatNumberTrim(10)).toBe('10');
    expect(formatNumberTrim(10.5)).toBe('10.5');
    expect(formatNumberTrim(10.55)).toBe('10.55');
    expect(formatNumberTrim(10.556)).toBe('10.56');
  });

  it('formatPercent: 空值透传，有效值附加 %', () => {
    expect(formatPercent(null)).toBe('-');
    expect(formatPercent(10.5)).toBe('10.5%');
    expect(formatPercent(-3.2)).toBe('-3.2%');
  });

  it('formatNumber: 保留小数位版语义快照', () => {
    expect(formatNumber(null)).toBe('-');
    expect(formatNumber('')).toBe('-');
    expect(formatNumber(Number.NaN)).toBe('-');
    expect(formatNumber(10)).toBe('10.00');
    expect(formatNumber(10.556)).toBe('10.56');
    expect(formatNumber(10, 0)).toBe('10');
    expect(formatNumber(10.556, 1)).toBe('10.6');
  });

  it('formatConfidence: |值|<=1 自动 ×100，其余原样', () => {
    expect(formatConfidence(null)).toBe('-');
    expect(formatConfidence(0.75)).toBe('75%');
    expect(formatConfidence(1)).toBe('100%');
    expect(formatConfidence(56.9)).toBe('56.9%');
    expect(formatConfidence(-0.2)).toBe('-20%');
  });
});
