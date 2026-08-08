import { describe, expect, it } from 'vitest';
import { calcEMA, calcMACD, calcRSI, calcMA, calcKDJ, calcBOLL, calcATR, calcVWAP } from '../quantCalculations';
import type { KLineData } from '../quantCalculations';

const series = (closes: number[], count = 40): KLineData[] =>
  Array.from({ length: count }, (_, i) => ({
    time: `2026-08-${String(4 + i).padStart(2, '0')}`,
    open: closes[i] ?? 10,
    high: (closes[i] ?? 10) * 1.01,
    low: (closes[i] ?? 10) * 0.99,
    close: closes[i] ?? 10,
    volume: 1000,
  }));

const trending = Array.from({ length: 40 }, (_, i) => 10 + i * 0.15);

describe('quantCalculations (K线技术指标)', () => {
  it('calcEMA seeds with SMA then applies exponential smoothing', () => {
    const ema = calcEMA(series([1, 2, 3], 3), 2);
    // k = 2/3；ema[1] = SMA(1,2)=1.5；ema[2] = 3*(2/3)+1.5*(1/3)=2.5
    expect(ema[0]).toBeNaN();
    expect(ema[1]).toBeCloseTo(1.5, 6);
    expect(ema[2]).toBeCloseTo(2.5, 6);
  });

  it('calcMACD returns aligned DIF/DEA/Hist arrays', () => {
    const { dif, dea, macd: hist } = calcMACD(series(trending));
    // 仅返回已就绪点位（DEA 起点 33 起）
    expect(dif.length).toBe(7);
    expect(dea.length).toBe(7);
    expect(hist.length).toBe(7);
    expect(dif[0]).not.toBeNaN();
    // 上升趋势下 DIF 应大于 0
    expect((dif[6].value as number) ?? 0).toBeGreaterThan(0);
  });

  it('calcRSI stays within 0-100', () => {
    const rsi = calcRSI(series(trending), 14);
    expect(rsi.length).toBe(26);
    for (const point of rsi) {
      if (point.value !== undefined && !Number.isNaN(point.value)) {
        expect(point.value).toBeGreaterThanOrEqual(0);
        expect(point.value).toBeLessThanOrEqual(100);
      }
    }
  });

  it('calcMA pads leading NaNs and tracks the mean', () => {
    const ma = calcMA(series(trending), 5);
    expect(ma.length).toBe(36);
    expect(ma[0].value).toBeCloseTo((10 + 10.15 + 10.3 + 10.45 + 10.6) / 5, 6);
  });

  it('calcKDJ returns K/D/J line arrays', () => {
    const { k, d, j } = calcKDJ(series(trending));
    expect(k.length).toBe(32);
    expect(d.length).toBe(32);
    expect(j.length).toBe(32);
    expect(k[31].value).not.toBeNaN();
  });

  it('calcBOLL returns mid/up/down bands with up ≥ mid ≥ down', () => {
    const { mid, up, down } = calcBOLL(series(trending));
    expect(mid.length).toBe(21);
    expect(up.length).toBe(21);
    expect(down.length).toBe(21);
    for (let i = 0; i < mid.length; i++) {
      expect(up[i].value).toBeGreaterThanOrEqual(mid[i].value);
      expect(mid[i].value).toBeGreaterThanOrEqual(down[i].value);
    }
  });
});

describe('quantCalculations 2.0 引擎优化（O(n) 滚动窗口 + 新增指标）', () => {
  const closeOf = (d: KLineData) => Number(d.close ?? 0);
  const highOf = (d: KLineData) => Number(d.high ?? closeOf(d));
  const lowOf = (d: KLineData) => Number(d.low ?? closeOf(d));

  // 独立参考实现：与 O(n) 版本结果一致性（锁定重构不改变输出口径）
  const refMA = (data: KLineData[], period: number) => {
    const out: number[] = [];
    for (let i = period - 1; i < data.length; i++) {
      const slice = data.slice(i - period + 1, i + 1);
      out.push(slice.reduce((s, d) => s + closeOf(d), 0) / period);
    }
    return out;
  };
  const refKDJ = (data: KLineData[], period: number) => {
    const kk: number[] = [];
    const dd: number[] = [];
    const jj: number[] = [];
    let pk = 50;
    let pd = 50;
    for (let i = period - 1; i < data.length; i++) {
      const win = data.slice(i - period + 1, i + 1);
      let lo = Infinity;
      let hi = -Infinity;
      for (const d of win) {
        hi = Math.max(hi, highOf(d));
        lo = Math.min(lo, lowOf(d));
      }
      const rsv = hi === lo ? 50 : ((closeOf(data[i]) - lo) / (hi - lo)) * 100;
      const k = (2 / 3) * pk + (1 / 3) * rsv;
      const d = (2 / 3) * pd + (1 / 3) * k;
      kk.push(k);
      dd.push(d);
      jj.push(3 * k - 2 * d);
      pk = k;
      pd = d;
    }
    return { k: kk, d: dd, j: jj };
  };
  const refBOLL = (data: KLineData[], period: number) => {
    const mid: number[] = [];
    const up: number[] = [];
    const down: number[] = [];
    for (let i = period - 1; i < data.length; i++) {
      const closes = data.slice(i - period + 1, i + 1).map(closeOf);
      const m = closes.reduce((a, b) => a + b, 0) / period;
      const v = closes.reduce((acc, val) => acc + Math.pow(val - m, 2), 0) / period;
      const sd = Math.sqrt(v);
      mid.push(m);
      up.push(m + 2 * sd);
      down.push(m - 2 * sd);
    }
    return { mid, up, down };
  };

  const noise = Array.from({ length: 200 }, (_, i) =>
    10 + Math.sin(i / 7) * 2 + (i % 13) * 0.11,
  );

  it('O(n) 重构后的 MA/KDJ/BOLL 与参考实现输出一致', () => {
    const bars = series(noise, 200);
    const ma = calcMA(bars, 20);
    const ref = refMA(bars, 20);
    expect(ma.length).toBe(ref.length);
    for (let i = 0; i < ref.length; i++) {
      expect(ma[i].value).toBeCloseTo(ref[i], 4);
    }

    const { k, d, j } = calcKDJ(bars, 9);
    const refK = refKDJ(bars, 9);
    for (let i = 0; i < refK.k.length; i++) {
      expect(k[i].value).toBeCloseTo(refK.k[i], 2);
      expect(d[i].value).toBeCloseTo(refK.d[i], 2);
      expect(j[i].value).toBeCloseTo(refK.j[i], 2);
    }

    const boll = calcBOLL(bars, 20);
    const refB = refBOLL(bars, 20);
    for (let i = 0; i < refB.mid.length; i++) {
      expect(boll.mid[i].value).toBeCloseTo(refB.mid[i], 4);
      expect(boll.up[i].value).toBeCloseTo(refB.up[i], 4);
      expect(boll.down[i].value).toBeCloseTo(refB.down[i], 4);
    }
  });

  it('calcATR 计算真实波幅并做 Wilder 平滑', () => {
    // series 助手中 high=close*1.01、low=close*0.99，故 TR 以跳空口径为主
    const bars = series([10, 12, 9, 10.5, 11.2], 5);
    const atr = calcATR(bars, 3);
    expect(atr.length).toBe(2);
    // TR[1]=max(0.24,2.12,1.88)=2.12；TR[2]=max(0.18,2.91,3.09)=3.09；TR[3]=max(0.21,1.605,1.395)=1.605 → SMA=(2.12+3.09+1.605)/3≈2.2717
    expect(atr[0].value).toBeCloseTo(2.2717, 2);
    // Wilder: TR[4]=max(0.224,0.812,0.588)=0.812 → (2.2717*2+0.812)/3≈1.7851
    expect(atr[1].value).toBeCloseTo(1.7851, 2);
  });

  it('calcVWAP 为累计量加权均价（黄线口径）', () => {
    const bars = series([10, 11, 12], 3).map((d, i) => ({ ...d, volume: 100 * (i + 1) }));
    const vwap = calcVWAP(bars);
    expect(vwap.length).toBe(3);
    // 第2点：(10*100 + 11*200)/300 ≈ 10.6667
    expect(vwap[1].value).toBeCloseTo(10.6667, 2);
    // 第3点：(10*100 + 11*200 + 12*300)/600 = 11.3333
    expect(vwap[2].value).toBeCloseTo(11.3333, 2);
  });

  it('calcATR/calcVWAP 数据不足时安全返回空数组', () => {
    expect(calcATR(series([1, 2], 2), 14)).toHaveLength(0);
    expect(calcVWAP(series([1, 2], 2).map((d) => ({ ...d, volume: 0 })))).toHaveLength(0);
  });
});
