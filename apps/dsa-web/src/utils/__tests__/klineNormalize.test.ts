import { describe, expect, it } from 'vitest';
import {
  barDisplayKey,
  isMinutePeriod,
  normalizeKLineBars,
  normalizeKLineTime,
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
});
