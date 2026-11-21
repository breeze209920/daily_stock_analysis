import { describe, expect, it } from 'vitest';
import { mergeLiveIntoBars, quoteMinuteBucket, type ChartBar } from '../compactKronosLive';

const bar = (time: number | string, close: number, rawDate?: string): ChartBar => ({
  time,
  open: close,
  high: close + 0.5,
  low: close - 0.5,
  close,
  rawDate: rawDate ?? String(time),
});

// 取一个整分钟时间戳，保证与图表的时间桶对齐
const minute = Math.floor(1_760_000_000 / 60) * 60;

describe('compactKronosLive', () => {
  it('parses the quote timestamp into a minute bucket', () => {
    const bucket = quoteMinuteBucket('2026-10-23T10:31:45+08:00');
    expect(bucket).not.toBeNull();
    expect((bucket as number) % 60).toBe(0);
    expect(quoteMinuteBucket('not-a-date')).toBeNull();
    expect(quoteMinuteBucket(null)).toBeNull();
  });

  it('overwrites the tail close when the quote lands in the same minute', () => {
    const bars = [bar(minute - 60, 10), bar(minute, 10.2)];
    const updated = mergeLiveIntoBars(bars, '1min', {
      price: 10.6,
      isTrading: true,
      updatedAt: new Date((minute + 20) * 1000).toISOString(),
    });
    expect(updated).toHaveLength(2);
    expect(updated[1].close).toBe(10.6);
    // 分时只跟收盘价，不把日级高低价混进分钟线
    expect(updated[1].high).toBe(10.7);
  });

  it('appends a new bar within five minutes and refuses larger gaps', () => {
    const bars = [bar(minute, 10)];
    const appended = mergeLiveIntoBars(bars, '1min', {
      price: 10.4,
      isTrading: true,
      updatedAt: new Date((minute + 120) * 1000).toISOString(),
    });
    expect(appended).toHaveLength(2);
    expect(appended[1]).toMatchObject({ time: minute + 120, close: 10.4 });

    const tooFar = mergeLiveIntoBars(bars, '1min', {
      price: 10.4,
      isTrading: true,
      updatedAt: new Date((minute + 600) * 1000).toISOString(),
    });
    expect(tooFar).toBe(bars);
  });

  it('updates the daily candle only when the trade date matches the last bar', () => {
    const bars = [bar('2026-10-22', 10, '2026-10-22'), bar('2026-10-23', 10.2, '2026-10-23')];
    const updated = mergeLiveIntoBars(bars, 'day', {
      price: 11.1,
      isTrading: true,
      tradeDate: '2026-10-23',
      updatedAt: '2026-10-23T14:00:00+08:00',
    });
    expect(updated[1]).toMatchObject({ close: 11.1, high: 11.1, open: 10.2 });

    const stale = mergeLiveIntoBars(bars, 'day', {
      price: 11.1,
      isTrading: true,
      tradeDate: '2026-10-24',
      updatedAt: '2026-10-24T14:00:00+08:00',
    });
    expect(stale).toBe(bars);
  });

  it('keeps the original reference for closed markets or invalid prices', () => {
    const bars = [bar(minute, 10)];
    expect(mergeLiveIntoBars(bars, '1min', { price: 10.5, isTrading: false })).toBe(bars);
    expect(mergeLiveIntoBars(bars, '1min', { price: 0, isTrading: true })).toBe(bars);
    expect(mergeLiveIntoBars(bars, '1min', null)).toBe(bars);
    expect(mergeLiveIntoBars([], '1min', { price: 10.5, isTrading: true })).toEqual([]);
  });
});
