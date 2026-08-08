import { describe, expect, it } from 'vitest';
import { isQuoteStale, pickRefreshMs, quoteFreshness, QUOTE_STALE_MS } from '../realtime';

const NOW = Date.UTC(2026, 7, 4, 10, 0, 0); // 2026-08-04 10:00:00 UTC

describe('realtime（盯盘实时性工具）', () => {
  it('isQuoteStale：超过 3 分钟判定为数据延迟', () => {
    const fresh = { updatedAt: new Date(NOW - 60_000).toISOString() };
    expect(isQuoteStale(fresh, NOW)).toBe(false);

    const stale = { updatedAt: new Date(NOW - QUOTE_STALE_MS - 5000).toISOString() };
    expect(isQuoteStale(stale, NOW)).toBe(true);
  });

  it('isQuoteStale：缺失或非法 updatedAt 不误报', () => {
    expect(isQuoteStale(null, NOW)).toBe(false);
    expect(isQuoteStale({ updatedAt: '' }, NOW)).toBe(false);
    expect(isQuoteStale({ updatedAt: 'not-a-date' }, NOW)).toBe(false);
  });

  it('quoteFreshness 分级 fresh/stale/unknown', () => {
    expect(quoteFreshness({ updatedAt: new Date(NOW - 10_000).toISOString() }, NOW)).toBe('fresh');
    expect(quoteFreshness({ updatedAt: new Date(NOW - 10 * 60_000).toISOString() }, NOW)).toBe('stale');
    expect(quoteFreshness(null, NOW)).toBe('unknown');
  });

  it('pickRefreshMs：盘中 3s，非盘中 15s，折叠/隐藏 30s', () => {
    expect(pickRefreshMs({ trading: true, collapsed: false, hidden: false })).toBe(3000);
    expect(pickRefreshMs({ trading: false, collapsed: false, hidden: false })).toBe(15000);
    expect(pickRefreshMs({ trading: true, collapsed: true, hidden: false })).toBe(30000);
    expect(pickRefreshMs({ trading: true, collapsed: false, hidden: true })).toBe(30000);
  });
});
