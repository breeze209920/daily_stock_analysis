import { describe, expect, it } from 'vitest';
import { formatDateTime, formatDate, toDateInputValue, getRecentStartDate, getTodayInShanghai, formatReportType } from '../format';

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
});
