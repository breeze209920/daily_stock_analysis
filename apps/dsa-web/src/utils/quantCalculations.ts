import type { CandlestickData, HistogramData, LineData } from 'lightweight-charts';
import { palette } from '../theme/tokens';

export interface KLineData extends CandlestickData {
  time: string;
  volume?: number;
}

/** 四舍五入到指定位数（替代高频 parseFloat(x.toFixed(n)) 分配） */
function roundTo(value: number, digits: number): number {
  const factor = 10 ** digits;
  return Math.round((value + Number.EPSILON) * factor) / factor;
}

export function calcEMA(data: KLineData[], period: number): number[] {
  const k = 2 / (period + 1);
  const ema: number[] = new Array(data.length).fill(NaN);
  let sum = 0;
  let count = 0;
  for (let i = 0; i < data.length; i++) {
    const val = Number((data[i] as CandlestickData).close ?? 0);
    if (i < period) {
      sum += val;
      count++;
      if (i === period - 1) {
        ema[i] = sum / count;
      }
    } else {
      ema[i] = val * k + ema[i - 1] * (1 - k);
    }
  }
  return ema;
}

export function calcMACD(data: KLineData[]) {
  const ema12 = calcEMA(data, 12);
  const ema26 = calcEMA(data, 26);
  const dif: number[] = new Array(data.length).fill(NaN);
  for (let i = 25; i < data.length; i++) {
    dif[i] = ema12[i] - ema26[i];
  }
  
  const dea: number[] = new Array(data.length).fill(NaN);
  let sumDif = 0;
  // 标准 MACD：DEA 为 DIF 的 9 日 EMA，首个点位从 DIF[25] 起累计 9 个值后以 SMA 初始化（0-based 33）
  const deaStartIdx = 25 + 8;
  for (let i = 25; i <= deaStartIdx && i < data.length; i++) {
    sumDif += dif[i];
    if (i === deaStartIdx) {
      dea[i] = sumDif / 9;
    }
  }
  
  const k9 = 2 / 10;
  for (let i = deaStartIdx + 1; i < data.length; i++) {
    dea[i] = dif[i] * k9 + dea[i - 1] * (1 - k9);
  }
  
  const resultDif: LineData[] = [];
  const resultDea: LineData[] = [];
  const resultMacd: HistogramData[] = [];
  for (let i = deaStartIdx; i < data.length; i++) {
    const time = data[i].time as string;
    resultDif.push({ time, value: parseFloat(dif[i].toFixed(4)) });
    resultDea.push({ time, value: parseFloat(dea[i].toFixed(4)) });
    const macdVal = (dif[i] - dea[i]) * 2;
    resultMacd.push({ 
      time, 
      value: parseFloat(macdVal.toFixed(4)), 
      color: macdVal >= 0 ? palette('red-08') : palette('cyan-02')
    });
  }
  return { dif: resultDif, dea: resultDea, macd: resultMacd };
}

export function calcRSI(data: KLineData[], period: number): LineData[] {
  const result: LineData[] = [];
  if (data.length <= period) return result;

  let avgUp = 0;
  let avgDown = 0;

  for (let i = 1; i <= period; i++) {
    const change = Number((data[i] as CandlestickData).close ?? 0) - Number((data[i - 1] as CandlestickData).close ?? 0);
    if (change > 0) avgUp += change;
    else avgDown -= change;
  }
  avgUp /= period;
  avgDown /= period;

  const firstRs = avgDown === 0 ? (avgUp === 0 ? 1 : 100) : avgUp / avgDown;
  const firstRsi = avgDown === 0 ? (avgUp === 0 ? 50 : 100) : 100 - (100 / (1 + firstRs));
   
  result.push({ time: data[period].time as any, value: parseFloat(firstRsi.toFixed(2)) });

  for (let i = period + 1; i < data.length; i++) {
    const change = Number((data[i] as CandlestickData).close ?? 0) - Number((data[i - 1] as CandlestickData).close ?? 0);
    let up = 0;
    let down = 0;
    if (change > 0) up = change;
    else down = -change;

    avgUp = (avgUp * (period - 1) + up) / period;
    avgDown = (avgDown * (period - 1) + down) / period;

    const rs = avgDown === 0 ? (avgUp === 0 ? 1 : 100) : avgUp / avgDown;
    const rsi = avgDown === 0 ? (avgUp === 0 ? 50 : 100) : 100 - (100 / (1 + rs));
     
    result.push({ time: data[i].time as any, value: parseFloat(rsi.toFixed(2)) });
  }
  return result;
}

export function calcMA(data: KLineData[], period: number): LineData[] {
  const result: LineData[] = [];
  const n = data.length;
  if (n < period || period <= 0) return result;

  // 滚动求和：O(n)，避免逐点 slice + reduce 的 O(n*k) 分配
  let sum = 0;
  for (let i = 0; i < n; i++) {
    sum += Number((data[i] as CandlestickData).close ?? 0);
    if (i >= period) {
      sum -= Number((data[i - period] as CandlestickData).close ?? 0);
    }
    if (i >= period - 1) {
      result.push({ time: data[i].time as any, value: roundTo(sum / period, 4) });
    }
  }
  return result;
}

/** 单调队列：O(n) 计算滚动窗口最低/最高价（替代逐点 slice） */
function slidingMinMax(
  lows: number[],
  highs: number[],
  period: number,
): { min: number[]; max: number[] } {
  const n = lows.length;
  const min: number[] = new Array(n);
  const max: number[] = new Array(n);
  const minDeque: number[] = []; // 递增，队首最小
  const maxDeque: number[] = []; // 递减，队首最大
  for (let i = 0; i < n; i++) {
    while (minDeque.length > 0 && lows[minDeque[minDeque.length - 1]] >= lows[i]) minDeque.pop();
    minDeque.push(i);
    while (minDeque.length > 0 && minDeque[0] <= i - period) minDeque.shift();
    min[i] = lows[minDeque[0]];

    while (maxDeque.length > 0 && highs[maxDeque[maxDeque.length - 1]] <= highs[i]) maxDeque.pop();
    maxDeque.push(i);
    while (maxDeque.length > 0 && maxDeque[0] <= i - period) maxDeque.shift();
    max[i] = highs[maxDeque[0]];
  }
  return { min, max };
}

export function calcKDJ(data: KLineData[], period: number = 9): { k: LineData[], d: LineData[], j: LineData[] } {
  const resultK: LineData[] = [];
  const resultD: LineData[] = [];
  const resultJ: LineData[] = [];

  const n = data.length;
  if (n === 0 || period <= 0) return { k: [], d: [], j: [] };

  const highs = new Array<number>(n);
  const lows = new Array<number>(n);
  for (let i = 0; i < n; i++) {
    const c = Number((data[i] as CandlestickData).close ?? 0);
    highs[i] = Number((data[i] as CandlestickData).high ?? c);
    lows[i] = Number((data[i] as CandlestickData).low ?? c);
  }
  const { min: minWindow, max: maxWindow } = slidingMinMax(lows, highs, period);

  let prevK = 50;
  let prevD = 50;

  for (let i = period - 1; i < n; i++) {
    const highN = maxWindow[i];
    const lowN = minWindow[i];

    const close = Number((data[i] as CandlestickData).close ?? 0);
    const rsv = highN === lowN ? 50 : ((close - lowN) / (highN - lowN)) * 100;

    const k = (2/3) * prevK + (1/3) * rsv;
    const d = (2/3) * prevD + (1/3) * k;
    const j = 3 * k - 2 * d;

    const time = data[i].time as any;
    resultK.push({ time, value: roundTo(k, 2) });
    resultD.push({ time, value: roundTo(d, 2) });
    resultJ.push({ time, value: roundTo(j, 2) });

    prevK = k;
    prevD = d;
  }
  return { k: resultK, d: resultD, j: resultJ };
}

export function calcBOLL(data: KLineData[], period: number = 20): { mid: LineData[], up: LineData[], down: LineData[] } {
  const resultMid: LineData[] = [];
  const resultUp: LineData[] = [];
  const resultDown: LineData[] = [];
  const n = data.length;
  if (n < period || period <= 0) return { mid: [], up: [], down: [] };

  // 滚动 和/平方和：O(n)，方差用 E[x²]-E[x]² 并夹取 ≥0 消除浮点误差
  let sum = 0;
  let sumSq = 0;
  for (let i = 0; i < n; i++) {
    const close = Number((data[i] as CandlestickData).close ?? 0);
    sum += close;
    sumSq += close * close;
    if (i >= period) {
      const old = Number((data[i - period] as CandlestickData).close ?? 0);
      sum -= old;
      sumSq -= old * old;
    }
    if (i >= period - 1) {
      const mid = sum / period;
      const variance = Math.max(0, sumSq / period - mid * mid);
      const std = Math.sqrt(variance);
      const time = data[i].time as any;
      resultMid.push({ time, value: roundTo(mid, 4) });
      resultUp.push({ time, value: roundTo(mid + 2 * std, 4) });
      resultDown.push({ time, value: roundTo(mid - 2 * std, 4) });
    }
  }
  return { mid: resultMid, up: resultUp, down: resultDown };
}

/** ATR（平均真实波幅，Wilder 平滑）：衡量真实波动，用于动态止损与仓位评估 */
export function calcATR(data: KLineData[], period: number = 14): LineData[] {
  const result: LineData[] = [];
  const n = data.length;
  if (n < period + 1 || period <= 0) return result;

  // 真实波幅 TR = max(H-L, |H-prevC|, |L-prevC|)
  const tr = new Array<number>(n);
  tr[0] = 0;
  for (let i = 1; i < n; i++) {
    const prevClose = Number((data[i - 1] as CandlestickData).close ?? 0);
    const high = Number((data[i] as CandlestickData).high ?? 0);
    const low = Number((data[i] as CandlestickData).low ?? 0);
    tr[i] = Math.max(high - low, Math.abs(high - prevClose), Math.abs(low - prevClose));
  }

  let atr = 0;
  for (let i = 1; i <= period; i++) atr += tr[i];
  atr /= period;
  result.push({ time: data[period].time as any, value: roundTo(atr, 4) });

  // Wilder 平滑：atr = (atr*(period-1) + tr) / period
  for (let i = period + 1; i < n; i++) {
    atr = (atr * (period - 1) + tr[i]) / period;
    result.push({ time: data[i].time as any, value: roundTo(atr, 4) });
  }
  return result;
}

/** VWAP（日内成交量加权均价，黄线）：累计典型价×量 / 累计量 */
export function calcVWAP(data: KLineData[]): LineData[] {
  const result: LineData[] = [];
  let cumVol = 0;
  let cumTypical = 0;
  for (let i = 0; i < data.length; i++) {
    const d = data[i] as CandlestickData;
    const high = Number(d.high ?? d.close ?? 0);
    const low = Number(d.low ?? d.close ?? 0);
    const close = Number(d.close ?? 0);
    const vol = Number((data[i] as unknown as { volume?: number }).volume ?? 0);
    if (vol > 0) {
      cumVol += vol;
      cumTypical += ((high + low + close) / 3) * vol;
      result.push({ time: data[i].time as any, value: roundTo(cumVol > 0 ? cumTypical / cumVol : close, 4) });
    }
  }
  return result;
}
