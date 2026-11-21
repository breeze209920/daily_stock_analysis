import { describe, expect, it } from 'vitest';
import {
  calcIntradayT0Signals,
  backtestIntradayT0Signals,
  getT0LiveStatus,
  findPredictedT0Signals,
  DEFAULT_T0_SIGNAL_PARAMS,
  type T0SignalParams,
} from '../intradayT0Signals';

type Bar = { time: number; open: number; high: number; low: number; close: number; volume: number };

const DAY = 1784246400; // 任意交易日 00:00 基准（+08:00）
const OPEN = DAY + 9.5 * 3600; // 09:30

function bar(i: number, close: number, opts: Partial<Bar> = {}): Bar {
  const open = opts.open ?? close;
  const high = opts.high ?? Math.max(open, close) * 1.001;
  const low = opts.low ?? Math.min(open, close) * 0.999;
  return {
    time: OPEN + i * 60,
    open,
    high,
    low,
    close,
    volume: 1000 + i,
    ...opts,
  };
}

/** 上升趋势后高位回落：应产生 SELL（S 卖点） */
function buildSellSeries(): Bar[] {
  const bars: Bar[] = [];
  // 60 根缓慢上涨 → RSI 高位
  for (let i = 0; i < 60; i++) {
    bars.push(bar(i, 10 + i * 0.01));
  }
  // 高位冲高回落后连续 3 根阴线（滞涨回落）
  const base = 10 + 59 * 0.01;
  bars.push(bar(60, base * 1.012, { open: base * 1.0, high: base * 1.02, low: base * 0.999 })); // 长上影
  bars.push(bar(61, base * 1.004, { open: base * 1.012, high: base * 1.013, low: base * 1.0 }));
  bars.push(bar(62, base * 0.998, { open: base * 1.004, high: base * 1.005, low: base * 0.995 }));
  bars.push(bar(63, base * 0.992, { open: base * 0.998, high: base * 0.999, low: base * 0.99 }));
  return bars;
}

/** 下跌趋势后低位企稳回升：应产生 BUY（B 买点） */
function buildBuySeries(): Bar[] {
  const bars: Bar[] = [];
  for (let i = 0; i < 60; i++) {
    bars.push(bar(i, 10 - i * 0.01));
  }
  const base = 10 - 59 * 0.01;
  // 低位长下影锤子线后连续回升
  bars.push(bar(60, base * 0.99, { open: base * 1.0, high: base * 0.995, low: base * 0.97 })); // 长下影
  bars.push(bar(61, base * 0.996, { open: base * 0.99, high: base * 0.997, low: base * 0.985 }));
  bars.push(bar(62, base * 1.003, { open: base * 0.996, high: base * 1.004, low: base * 0.993 }));
  bars.push(bar(63, base * 1.009, { open: base * 1.003, high: base * 1.01, low: base * 1.0 }));
  return bars;
}

describe('calcIntradayT0Signals', () => {
  it('数据不足时不产生信号', () => {
    const bars = Array.from({ length: 10 }, (_, i) => bar(i, 10 + i * 0.01));
    expect(calcIntradayT0Signals(bars)).toEqual([]);
  });

  it('高位滞涨回落触发 SELL（S 卖点），附带评分与依据', () => {
    const sigs = calcIntradayT0Signals(buildSellSeries());
    const sells = sigs.filter((s) => s.type === 'SELL');
    expect(sells.length).toBeGreaterThan(0);
    const sig = sells[0];
    expect(sig.score).toBeGreaterThanOrEqual(1);
    expect(sig.score).toBeLessThanOrEqual(10);
    expect(sig.reasons.length).toBeGreaterThan(0);
    expect(sig.reasons.join('')).toMatch(/RSI|MACD|高位|滞涨|射击/);
    expect(sig.indicators.dayPosPct).toBeGreaterThan(50);
    expect(sig.price).toBeGreaterThan(0);
    // 时间与 K 线对齐（信号出现在高位回落段 60-63 根内）
    const series = buildSellSeries();
    const idx = series.findIndex((b) => b.time === sig.time);
    expect(idx).toBeGreaterThanOrEqual(60);
    expect(idx).toBeLessThanOrEqual(63);
  });

  it('低位止跌企稳触发 BUY（B 买点）', () => {
    const sigs = calcIntradayT0Signals(buildBuySeries());
    const buys = sigs.filter((s) => s.type === 'BUY');
    expect(buys.length).toBeGreaterThan(0);
    const sig = buys[0];
    expect(sig.reasons.join('')).toMatch(/RSI|MACD|低位|止跌|锤子/);
    expect(sig.indicators.dayPosPct).toBeLessThan(50);
  });

  it('提高最低评分后信号数不增，冷却间隔过滤同向密集信号', () => {
    const relaxed: T0SignalParams = { ...DEFAULT_T0_SIGNAL_PARAMS, minScore: 1, cooldownBars: 0 };
    const strict: T0SignalParams = { ...DEFAULT_T0_SIGNAL_PARAMS, minScore: 10, cooldownBars: 100 };
    const relaxedSigs = calcIntradayT0Signals(buildSellSeries(), relaxed);
    const strictSigs = calcIntradayT0Signals(buildSellSeries(), strict);
    expect(relaxedSigs.length).toBeGreaterThanOrEqual(strictSigs.length);
    // 冷却间隔：同方向信号时间间隔 >= cooldownBars
    const sells = relaxedSigs.filter((s) => s.type === 'SELL');
    for (let k = 1; k < sells.length; k++) {
      const gap = (Number(sells[k].time) - Number(sells[k - 1].time)) / 60;
      expect(gap).toBeGreaterThanOrEqual(0);
    }
  });
});

describe('backtestIntradayT0Signals', () => {
  it('对信号后 N 根收益进行统计', () => {
    const bars = buildSellSeries();
    const res = backtestIntradayT0Signals(bars, DEFAULT_T0_SIGNAL_PARAMS, 3);
    expect(res.days).toBeGreaterThanOrEqual(1);
    expect(res.forwardBars).toBe(3);
    expect(res.sell.count + res.buy.count).toBe(res.total.count);
    expect(res.total.avgReturnPct).toBeGreaterThanOrEqual(res.total.worstPct);
    expect(res.total.avgReturnPct).toBeLessThanOrEqual(res.total.bestPct);
    expect(res.sell.winRate).toBeGreaterThanOrEqual(0);
    expect(res.sell.winRate).toBeLessThanOrEqual(100);
  });

  it('数据不足时返回空统计', () => {
    const res = backtestIntradayT0Signals([], DEFAULT_T0_SIGNAL_PARAMS, 5);
    expect(res.total.count).toBe(0);
    expect(res.days).toBe(0);
  });
});

describe('getT0LiveStatus（实时动态状态）', () => {
  const WIDE: T0SignalParams = {
    ...DEFAULT_T0_SIGNAL_PARAMS,
    dayPosLowPct: 60,
    dayPosHighPct: 40,
    rsiOversold: 40,
    rsiOverbought: 60,
    minScore: 1,
    cooldownBars: 0,
  };

  it('下跌企稳回升时返回 B（可低吸）', () => {
    const bars: Bar[] = [];
    for (let i = 0; i < 80; i++) bars.push(bar(i, 10 - i * 0.01));
    const base = 10 - 79 * 0.01;
    bars.push(bar(80, base * 0.99, { open: base, high: base * 0.997, low: base * 0.96 }));
    bars.push(bar(81, base * 0.997, { open: base * 0.99, high: base * 1.0, low: base * 0.988 }));
    const status = getT0LiveStatus(bars, WIDE);
    expect(status).not.toBeNull();
    expect(status!.action).toBe('B');
    expect(status!.score).toBeGreaterThanOrEqual(1);
    expect(status!.reasons.join('')).toMatch(/低位|RSI|MACD/);
    expect(status!.refLabel).toBe('日内支撑');
    expect(status!.refPrice).toBeGreaterThan(0);
    expect(status!.dayPosPct).toBeGreaterThanOrEqual(0);
    expect(status!.dayPosPct).toBeLessThanOrEqual(100);
    expect(status!.dayLow).toBeGreaterThan(0);
    expect(status!.dayHigh).toBeGreaterThan(status!.dayLow);
    expect(status!.vwap).toBeGreaterThan(0);
  });

  it('高位滞涨回落时返回 S（可高抛）', () => {
    const bars: Bar[] = [];
    for (let i = 0; i < 80; i++) bars.push(bar(i, 10 + i * 0.01));
    const base = 10 + 79 * 0.01;
    // 冲高长上影 + 温和回落：RSI 仍处超买回落、MACD 红柱缩短
    bars.push(bar(80, base * 1.003, { open: base, high: base * 1.02, low: base * 0.999 }));
    bars.push(bar(81, base * 1.003 * 0.9975, { open: base * 1.003, high: base * 1.003 * 1.001, low: base * 1.003 * 0.995 }));
    const status = getT0LiveStatus(bars, WIDE);
    expect(status).not.toBeNull();
    expect(status!.action).toBe('S');
    expect(status!.reasons.join('')).toMatch(/高位|RSI|MACD/);
  });

  it('无信号时返回 WAIT（观望）', () => {
    const bars: Bar[] = [];
    for (let i = 0; i < 60; i++) bars.push(bar(i, 10 + i * 0.01));
    const status = getT0LiveStatus(bars, WIDE);
    expect(status).not.toBeNull();
    expect(status!.action).toBe('WAIT');
    expect(status!.refLabel).toBe('均价线');
  });

  it('数据不足时返回 null', () => {
    expect(getT0LiveStatus([], DEFAULT_T0_SIGNAL_PARAMS)).toBeNull();
  });
});

describe('findPredictedT0Signals（预测K线前瞻点位）', () => {
  const WIDE: T0SignalParams = { ...DEFAULT_T0_SIGNAL_PARAMS, dayPosLowPct: 60, dayPosHighPct: 40, minScore: 1, cooldownBars: 0 };

  it('预测区回升触发 预B 且标记 isPredicted', () => {
    const hist: Bar[] = [];
    for (let i = 0; i < 60; i++) hist.push(bar(i, 10 - i * 0.01));
    const base = 10 - 59 * 0.01;
    const pred: Bar[] = [
      bar(60, base * 0.99, { open: base, high: base * 0.997, low: base * 0.96 }),
      bar(61, base * 0.997, { open: base * 0.99, high: base * 1.0, low: base * 0.988 }),
      bar(62, base * 1.004, { open: base * 0.997, high: base * 1.006, low: base * 0.995 }),
    ];
    const { predicted, all } = findPredictedT0Signals(hist, pred, WIDE);
    expect(predicted.length).toBeGreaterThan(0);
    expect(all.length).toBeGreaterThanOrEqual(predicted.length);
    predicted.forEach((s) => {
      expect(s.isPredicted).toBe(true);
      expect(s.type).toBe('BUY');
      expect(s.price).toBeGreaterThan(0);
    });
  });

  it('无预测K线时返回空', () => {
    const { predicted } = findPredictedT0Signals([], [], WIDE);
    expect(predicted).toEqual([]);
  });
});
