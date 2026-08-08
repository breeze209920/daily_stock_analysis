import { describe, expect, it } from 'vitest';
import { calcMA5Strategy } from '../ma5Strategy';
import type { KLineBar } from '../../api/kline';

const gen = (
  closes: number[],
  opts: { ma5?: number[]; pctChg?: (number | null)[] } = {},
): KLineBar[] =>
  closes.map((c, i) => {
    const pct = opts.pctChg?.[i];
    // 给定 pctChg 时按涨幅反推开盘价，保证大阳线 close > open
    const open = pct == null ? c - 0.5 : c / (1 + pct / 100);
    return {
      date: `2026-08-${String(4 + i).padStart(2, '0')}`,
      open,
      high: c + 0.5,
      low: c - 0.5,
      close: c,
      volume: 1000,
      pctChg: pct ?? 1.0,
      ma5: opts.ma5?.[i] ?? c - 0.2,
    };
  });

describe('calcMA5Strategy', () => {
  it('returns forbidden placeholder for empty bars', () => {
    const res = calcMA5Strategy([]);
    expect(res.entryStatus).toBe('forbidden');
    expect(res.entryReason).toBe('无数据');
  });

  it('marks big yang candles and forbids entry without one', () => {
    // 全部小阳/阴线，无大阳线
    const bars = gen(Array.from({ length: 30 }, (_, i) => 10 + i * 0.05));
    const res = calcMA5Strategy(bars);
    expect(res.hasBigYang).toBe(false);
    expect(res.entryStatus).toBe('forbidden');
    expect(res.signals.some((s) => s.type === 'big_yang')).toBe(false);
  });

  it('detects big_yang signal with pctChg ≥ 5%', () => {
    const closes = Array.from({ length: 25 }, (_, i) => 10 + i * 0.1);
    const pctChg = closes.map((_, i) => (i === 10 ? 6.5 : 1.0));
    const res = calcMA5Strategy(gen(closes, { pctChg }));
    expect(res.hasBigYang).toBe(true);
    expect(res.signals.some((s) => s.type === 'big_yang')).toBe(true);
    expect(res.entryStatus).not.toBe('forbidden');
  });

  it('emits clear_all after 3 consecutive closes below MA5', () => {
    // 前段正常，最后 3 根跌破 MA5
    const closes = Array.from({ length: 15 }, (_, i) => 10 + i * 0.1);
    const ma5 = closes.map((_, i) => (i >= 12 ? 11.6 : closes[i] - 0.2));
    const res = calcMA5Strategy(gen(closes, { ma5 }));
    expect(res.consecutiveBelowMA5).toBeGreaterThanOrEqual(3);
    expect(res.signals.some((s) => s.type === 'clear_all')).toBe(true);
    expect(res.entryStatus).toBe('forbidden');
  });

  it('emits half_sell when price deviates ≥8% above MA5', () => {
    const closes = Array.from({ length: 20 }, (_, i) => 10 + i * 0.1);
    closes[18] = 21.0; // 远离 MA5
    closes[19] = 21.5;
    const ma5 = closes.map((_, i) => (i >= 18 ? 19.0 : closes[i] - 0.2));
    const res = calcMA5Strategy(gen(closes, { ma5 }));
    expect(res.signals.some((s) => s.type === 'half_sell')).toBe(true);
  });

  it('emits buy_point on pullback to MA5 after a recent big yang', () => {
    // 第 6 根大阳线 → 之后一根回踩 MA5 不破
    const closes = Array.from({ length: 20 }, (_, i) => 10 + i * 0.1);
    closes[6] = 11.0;
    const pctChg = closes.map((_, i) => (i === 6 ? 6.0 : 1.0));
    // 回踩日：close 略高于 MA5，low 触及 MA5
    closes[8] = 10.3;
    const ma5 = closes.map((_, i) => {
      if (i === 8) return 10.25;
      if (i === 7) return 10.5;
      return closes[i] - 0.2;
    });
    const bars = gen(closes, { pctChg, ma5 });
    bars[8].low = 10.25;
    const res = calcMA5Strategy(bars);
    expect(res.signals.some((s) => s.type === 'buy_point')).toBe(true);
  });
});
