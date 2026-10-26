import { describe, expect, it } from 'vitest';
import {
  barDisplayKey,
  isMinutePeriod,
  normalizeKLineBars,
  normalizeKLineTime,
  normalizeOHLCBars,
} from '../klineNormalize';

describe('klineNormalize（K线时间归一化数据管道）', () => {
  it('分钟线 "YYYY-MM-DD HH:mm:ss" 转为 +08:00 Unix 秒时间戳', () => {
    const ts = normalizeKLineTime('2026-08-04 09:30:00', '1min');
    expect(typeof ts).toBe('number');
    // 2026-08-04 09:30:00 +08:00 → epoch 秒
    expect(ts).toBe(new Date('2026-08-04T09:30:00+08:00').getTime() / 1000);
  });

  it('分钟线无秒时自动补 :00（历史缺陷：双秒导致 NaN）', () => {
    const ts = normalizeKLineTime('2026-08-04 10:15', '5min');
    expect(typeof ts).toBe('number');
    expect(Number.isNaN(ts)).toBe(false);
    expect(ts).toBe(new Date('2026-08-04T10:15:00+08:00').getTime() / 1000);
  });

  it('分钟线已带时区标记时不再叠加 +08:00', () => {
    const ts = normalizeKLineTime('2026-08-04T01:30:00Z', '1min');
    expect(ts).toBe(new Date('2026-08-04T01:30:00Z').getTime() / 1000);
  });

  it('日/周/月线保留 YYYY-MM-DD，含时间部分则截断', () => {
    expect(normalizeKLineTime('2026-08-04', 'day')).toBe('2026-08-04');
    expect(normalizeKLineTime('2026-08-04 15:00:00', 'week')).toBe('2026-08-04');
    expect(normalizeKLineTime('2026-08-04', 'month')).toBe('2026-08-04');
  });

  it('分钟线支持带毫秒的 ISO 字符串（不再透传原始串）', () => {
    const withMs = normalizeKLineTime('2026-10-23T11:21:59.081Z', '1min');
    expect(typeof withMs).toBe('number');
    expect(withMs).toBe(new Date('2026-10-23T11:21:59.081Z').getTime() / 1000);

    // 毫秒 + 显式时区偏移
    const withOffset = normalizeKLineTime('2026-10-23T19:21:59.081+08:00', '5min');
    expect(withOffset).toBe(new Date('2026-10-23T19:21:59.081+08:00').getTime() / 1000);
  });

  it('分钟线仅到分钟且带时区时，秒补齐在时区标记之前', () => {
    const ts = normalizeKLineTime('2026-10-23T09:30Z', '1min');
    expect(ts).toBe(new Date('2026-10-23T09:30:00Z').getTime() / 1000);
  });

  it('日线遇到 ISO 日期时间时截断为 YYYY-MM-DD', () => {
    expect(normalizeKLineTime('2026-10-23T11:21:59.081Z', 'day')).toBe('2026-10-23');
    expect(normalizeKLineTime('2026-10-23T11:21:59+08:00', 'week')).toBe('2026-10-23');
  });

  it('无法识别的字符串原样返回，不臆造时间', () => {
    expect(normalizeKLineTime('not-a-date', '1min')).toBe('not-a-date');
    expect(normalizeKLineTime('2026/10/23', 'day')).toBe('2026/10/23');
  });

  it('数值时间戳与空值原样透传', () => {
    expect(normalizeKLineTime(1722749400, '1min')).toBe(1722749400);
    expect(normalizeKLineTime(undefined, 'day')).toBeUndefined();
  });

  it('isMinutePeriod 正确识别分钟级周期', () => {
    for (const p of ['1min', '5min', '15min', '30min', '60min'] as const) {
      expect(isMinutePeriod(p)).toBe(true);
    }
    for (const p of ['day', 'week', 'month'] as const) {
      expect(isMinutePeriod(p)).toBe(false);
    }
  });

  it('normalizeKLineBars 批量转换 date/time 两种字段形态', () => {
    const out = normalizeKLineBars(
      [
        { date: '2026-08-04 09:30:00', close: 10 },
        { time: '2026-08-05', close: 11 },
      ],
      '1min',
    );
    expect(typeof out[0].time).toBe('number');
    expect(String(out[1].time)).toBe('2026-08-05');
  });

  it('barDisplayKey 优先取 date 字段用于十字线/标记匹配', () => {
    expect(barDisplayKey({ date: '2026-08-04', time: 1722749400 })).toBe('2026-08-04');
    expect(barDisplayKey({ time: 1722749400 })).toBe('1722749400');
  });

  it('OHLC 管道过滤残缺数据、修复价格包络、去重并按时间升序', () => {
    const out = normalizeOHLCBars(
      [
        { date: '2026-08-04 10:00:00', open: 12, high: 11.8, low: 11.9, close: 12.2 },
        { date: '2026-08-04 09:30:00', open: 10, high: 10.4, low: 9.8, close: 10.2, ma5: 10.1 },
        { date: '2026-08-04 09:30:00', open: 10.1, high: 10.5, low: 9.9, close: 10.3 },
        { date: '2026-08-04 09:45:00', open: 11, high: 11.2, low: 10.8 },
      ],
      '1min',
    );

    expect(out).toHaveLength(2);
    expect(out[0]).toMatchObject({
      open: 10.1,
      high: 10.5,
      low: 9.9,
      close: 10.3,
    });
    expect(out[0].time).toBe(new Date('2026-08-04T09:30:00+08:00').getTime() / 1000);
    expect(out[1].time).toBe(new Date('2026-08-04T10:00:00+08:00').getTime() / 1000);
    expect(out[1].high).toBeGreaterThanOrEqual(Math.max(out[1].open, out[1].close, out[1].low));
    expect(out[1].low).toBeLessThanOrEqual(Math.min(out[1].open, out[1].close, out[1].high));
  });
});
