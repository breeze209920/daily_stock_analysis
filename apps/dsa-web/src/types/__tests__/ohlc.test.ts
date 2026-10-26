import { describe, expect, it } from 'vitest';

import { formatOhlc, normalizeOhlcBars, summarizeOhlc } from '../ohlc';

/**
 * OHLC 契约是推理中枢与爬虫推送的共同出口，这组用例锁住三件事：
 * 1) 常见字段命名（date / trade_date / timestamp）都能归一；
 * 2) 缺任一四价、或非数字价格的行直接丢弃，绝不伪造行情；
 * 3) 摘要与展示串按最后一根计算，涨跌幅以前一根收盘为基准。
 */
describe('ohlc contract', () => {
  it('normalizes common field names and drops bars without full prices', () => {
    const bars = normalizeOhlcBars([
      { date: '2026-10-23', open: 3200, high: '3210.5', low: 3190, close: 3205, volume: 12 },
      { trade_date: '2026-10-24', open: 3205, high: 3220, low: 3200, close: 3215 },
      { tradeDate: '2026-10-25', open: 3215, high: 3218, low: 3211, close: 3212, volume: '8' },
      { timestamp: '2026-10-26T09:30:00', open: 3212, high: null, low: 3210, close: 3213 },
      { open: 3212, high: 3213, low: 3210, close: 3211 },
      null,
    ]);

    // 缺 high 的那根被丢弃；无日期的一根保留为空日期（实时行情允许没有交易日）
    expect(bars).toHaveLength(4);
    expect(bars[0]).toEqual({ date: '2026-10-23', open: 3200, high: 3210.5, low: 3190, close: 3205, volume: 12 });
    expect(bars[1].date).toBe('2026-10-24');
    expect(bars[1].volume).toBe(0);
    expect(bars[2].date).toBe('2026-10-25');
    expect(bars[2].volume).toBe(8);
    expect(bars[3].date).toBe('');
  });

  it('returns nothing for non-array payloads', () => {
    expect(normalizeOhlcBars(undefined)).toEqual([]);
    expect(normalizeOhlcBars({ bars: [] })).toEqual([]);
  });

  it('summarizes the last bar against the previous close', () => {
    const bars = normalizeOhlcBars([
      { date: '2026-10-24', open: 10, high: 10.5, low: 9.8, close: 10 },
      { date: '2026-10-25', open: 10, high: 11, low: 9.9, close: 11 },
    ]);

    const summary = summarizeOhlc(bars);
    expect(summary).toEqual({ open: 10, high: 11, low: 9.9, close: 11, changePct: 10 });
    expect(formatOhlc(summary)).toBe('O 10.00  H 11.00  L 9.90  C 11.00');
    expect(formatOhlc(null)).toBe('O --  H --  L --  C --');
  });
});
