import { describe, expect, it } from 'vitest';
import {
  isQuoteStale,
  isTradingSession,
  parseQuoteTime,
  pickRefreshMs,
  pollIntervalMs,
  quoteFreshness,
  QUOTE_STALE_MS,
  shanghaiNow,
  wsFallbackIntervalMs,
} from '../realtime';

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

  it('isTradingSession：按东八区判断集合竞价/连续竞价/午休/周末', () => {
    // 2026-10-23 是周五；UTC 01:20 = 上海 09:20（集合竞价）
    expect(isTradingSession(new Date(Date.UTC(2026, 9, 23, 1, 20)))).toBe(true);
    // 上海 11:45 午休
    expect(isTradingSession(new Date(Date.UTC(2026, 9, 23, 3, 45)))).toBe(false);
    // 上海 14:30 连续竞价
    expect(isTradingSession(new Date(Date.UTC(2026, 9, 23, 6, 30)))).toBe(true);
    // 上海 22:00 收盘后
    expect(isTradingSession(new Date(Date.UTC(2026, 9, 23, 14, 0)))).toBe(false);
    // 上海周六 10:00
    expect(isTradingSession(new Date(Date.UTC(2026, 9, 24, 2, 0)))).toBe(false);
  });

  it('shanghaiNow：浏览器时区不影响东八区换算', () => {
    const instant = new Date(Date.UTC(2026, 9, 23, 1, 20));
    // 结果用「本地 getter」读取即上海墙上时间，任意时区下都应为 09:20
    expect(shanghaiNow(instant).getHours()).toBe(9);
    expect(shanghaiNow(instant).getMinutes()).toBe(20);
  });

  it('pollIntervalMs：盘中用活跃间隔，收盘后用空闲间隔', () => {
    const trading = new Date(Date.UTC(2026, 9, 23, 6, 30)); // 上海 14:30
    const closed = new Date(Date.UTC(2026, 9, 23, 14, 0)); // 上海 22:00
    expect(pollIntervalMs(10_000, 60_000, trading)).toBe(10_000);
    expect(pollIntervalMs(10_000, 60_000, closed)).toBe(60_000);
  });

  it('wsFallbackIntervalMs：WS 推送新鲜时 HTTP 轮询降级到 30s 以上', () => {
    const now = Date.UTC(2026, 9, 23, 6, 30);
    // 5 秒前刚收到推送 → 兜底间隔不低于 30s
    expect(wsFallbackIntervalMs(3_000, 60_000, now - 5_000, now)).toBe(30_000);
    // 推送断档 30s → 回到盘中 3s 节奏
    expect(wsFallbackIntervalMs(3_000, 60_000, now - 30_000, now)).toBe(3_000);
    // 从未收到推送 → 按交易时段策略
    expect(wsFallbackIntervalMs(15_000, 60_000, 0, now)).toBe(15_000);
  });
});
