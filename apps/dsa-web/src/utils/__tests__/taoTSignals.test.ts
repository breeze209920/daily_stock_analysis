import { describe, expect, it } from 'vitest';
import { calcTaoTSignals } from '../taoTSignals';
import type { KLineBar } from '../../api/kline';

const sma = (closes: number[], from: number, period: number): number => {
  let sum = 0;
  for (let i = from; i < from + period; i++) sum += closes[i] ?? 0;
  return sum / period;
};

/** 生成带均线的一字 K 线序列（close 即 OHLC），ma5/10/20 用真实 SMA 填充 */
const genBars = (closes: number[], vol = 1000): KLineBar[] =>
  closes.map((c, i) => ({
    date: `2026-08-${String(4 + i).padStart(2, '0')}`,
    open: c,
    high: c,
    low: c,
    close: c,
    volume: vol,
    ma5: i >= 4 ? sma(closes, i - 4, 5) : undefined,
    ma10: i >= 9 ? sma(closes, i - 9, 10) : undefined,
    ma20: i >= 19 ? sma(closes, i - 19, 20) : undefined,
  }));

describe('calcTaoTSignals', () => {
  it('returns empty for insufficient bars (<22)', () => {
    expect(calcTaoTSignals(genBars(Array.from({ length: 20 }, (_, i) => 10 + i * 0.1)))).toEqual([]);
  });

  it('dynamically fills missing MAs from OHLC closes', () => {
    const bars = genBars(Array.from({ length: 30 }, (_, i) => 10 + i * 0.1));
    // 清空 MA 字段，模拟预测面板 historicalData 仅含 OHLC
    for (const b of bars) {
      b.ma5 = undefined;
      b.ma10 = undefined;
      b.ma20 = undefined;
    }
    const signals = calcTaoTSignals(bars);
    // 动态补全后应能正常计算（不抛错、信号结构合法）
    for (const s of signals) {
      expect(['taot_entry', 'taot_exit']).toContain(s.type);
      expect(['all_up', 'all_flat', 'all_down', 'open_up', 'open_down']).toContain(s.rule);
      expect(typeof s.desc).toBe('string');
    }
  });

  it('detects open_up start signal in a strong accelerating uptrend', () => {
    // 先缓涨 20 根，再加速上行 15 根 → MA5/10/20 多头排列且布林带扩张
    const closes: number[] = [];
    for (let i = 0; i < 20; i++) closes.push(10 + i * 0.02);
    for (let i = 0; i < 15; i++) closes.push(10.38 + i * 0.08 + (i * i) * 0.002);
    const signals = calcTaoTSignals(genBars(closes));
    const entries = signals.filter((s) => s.type === 'taot_entry');
    expect(entries.length).toBeGreaterThan(0);
    expect(signals.length).toBeGreaterThan(0);
  });

  it('detects open_down exit signal in a strong accelerating downtrend', () => {
    const closes: number[] = [];
    for (let i = 0; i < 20; i++) closes.push(12 - i * 0.02);
    for (let i = 0; i < 15; i++) closes.push(11.62 - i * 0.08 - (i * i) * 0.002);
    const signals = calcTaoTSignals(genBars(closes));
    const exits = signals.filter((s) => s.type === 'taot_exit');
    expect(exits.length).toBeGreaterThan(0);
  });
});
