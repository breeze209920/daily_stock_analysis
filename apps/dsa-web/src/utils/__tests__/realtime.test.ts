import { describe, expect, it } from 'vitest';
import { isQuoteStale, parseQuoteTime, pickRefreshMs, quoteFreshness, QUOTE_STALE_MS } from '../realtime';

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

  it('parseQuoteTime：裸时间戳按上海时间解释（后端 updated_at 就是裸上海时间）', () => {
    // 2026-10-15 14:30:12（上海）= 06:30:12Z
    const expected = Date.UTC(2026, 9, 15, 6, 30, 12, 123);

    expect(parseQuoteTime('2026-10-15T14:30:12.123456')).toBe(expected);
    expect(parseQuoteTime('2026-10-15T14:30:12.123456+08:00')).toBe(expected);
    expect(parseQuoteTime('2026-10-15T06:30:12.123Z')).toBe(expected);
  });

  it('parseQuoteTime：空值与非法输入返回 NaN，不抛异常', () => {
    expect(Number.isNaN(parseQuoteTime(''))).toBe(true);
    expect(Number.isNaN(parseQuoteTime(null))).toBe(true);
    expect(Number.isNaN(parseQuoteTime('not-a-date'))).toBe(true);
  });

  it('isQuoteStale：非 UTC+8 浏览器不再把每条行情都误判为延迟', () => {
    // 同一个时刻：行情是 30 秒前生成的，无论浏览器在哪个时区，都不该报延迟
    const quoteAt = '2026-10-15T14:30:12';               // 裸上海时间
    const now = Date.UTC(2026, 9, 15, 6, 30, 42);        // = 上海 14:30:42
    expect(isQuoteStale({ updatedAt: quoteAt }, now)).toBe(false);

    // 超过 3 分钟则如实报延迟
    expect(isQuoteStale({ updatedAt: quoteAt }, now + QUOTE_STALE_MS + 1000)).toBe(true);
  });

  it('pickRefreshMs：盘中 3s，非盘中 15s，折叠/隐藏 30s', () => {
    expect(pickRefreshMs({ trading: true, collapsed: false, hidden: false })).toBe(3000);
    expect(pickRefreshMs({ trading: false, collapsed: false, hidden: false })).toBe(15000);
    expect(pickRefreshMs({ trading: true, collapsed: true, hidden: false })).toBe(30000);
    expect(pickRefreshMs({ trading: true, collapsed: false, hidden: true })).toBe(30000);
  });
});
