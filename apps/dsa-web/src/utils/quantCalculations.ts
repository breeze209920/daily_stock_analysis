import type { CandlestickData, HistogramData, LineData } from 'lightweight-charts';

export interface KLineData extends CandlestickData {
  time: string;
  volume?: number;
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
      color: macdVal >= 0 ? '#E5393599' : '#00897B99' 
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

  const firstRs = avgDown === 0 ? 100 : avgUp / avgDown;
  const firstRsi = avgDown === 0 ? 100 : 100 - (100 / (1 + firstRs));
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  result.push({ time: data[period].time as any, value: parseFloat(firstRsi.toFixed(2)) });

  for (let i = period + 1; i < data.length; i++) {
    const change = Number((data[i] as CandlestickData).close ?? 0) - Number((data[i - 1] as CandlestickData).close ?? 0);
    let up = 0;
    let down = 0;
    if (change > 0) up = change;
    else down = -change;

    avgUp = (avgUp * (period - 1) + up) / period;
    avgDown = (avgDown * (period - 1) + down) / period;

    const rs = avgDown === 0 ? 100 : avgUp / avgDown;
    const rsi = avgDown === 0 ? 100 : 100 - (100 / (1 + rs));
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    result.push({ time: data[i].time as any, value: parseFloat(rsi.toFixed(2)) });
  }
  return result;
}

export function calcMA(data: KLineData[], period: number): LineData[] {
  const result: LineData[] = [];
  for (let i = period - 1; i < data.length; i++) {
    const slice = data.slice(i - period + 1, i + 1);
    const avg = slice.reduce((sum, d) => sum + Number((d as CandlestickData).close ?? 0), 0) / period;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    result.push({ time: data[i].time as any, value: parseFloat(avg.toFixed(4)) });
  }
  return result;
}

export function calcKDJ(data: KLineData[], period: number = 9): { k: LineData[], d: LineData[], j: LineData[] } {
  const resultK: LineData[] = [];
  const resultD: LineData[] = [];
  const resultJ: LineData[] = [];
  
  if (data.length === 0) return { k: [], d: [], j: [] };

  let prevK = 50;
  let prevD = 50;

  for (let i = 0; i < data.length; i++) {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const time = data[i].time as any;
    if (i < period - 1) {
      continue;
    }
    
    const slice = data.slice(i - period + 1, i + 1);
    let lowN = Infinity;
    let highN = -Infinity;
    slice.forEach(d => {
      const h = Number((d as CandlestickData).high ?? 0);
      const l = Number((d as CandlestickData).low ?? 0);
      if (h > highN) highN = h;
      if (l < lowN) lowN = l;
    });
    
    const close = Number((data[i] as CandlestickData).close ?? 0);
    const rsv = highN === lowN ? 50 : ((close - lowN) / (highN - lowN)) * 100;
    
    const k = (2/3) * prevK + (1/3) * rsv;
    const d = (2/3) * prevD + (1/3) * k;
    const j = 3 * k - 2 * d;
    
    resultK.push({ time, value: parseFloat(k.toFixed(2)) });
    resultD.push({ time, value: parseFloat(d.toFixed(2)) });
    resultJ.push({ time, value: parseFloat(j.toFixed(2)) });
    
    prevK = k;
    prevD = d;
  }
  return { k: resultK, d: resultD, j: resultJ };
}

export function calcBOLL(data: KLineData[], period: number = 20): { mid: LineData[], up: LineData[], down: LineData[] } {
  const resultMid: LineData[] = [];
  const resultUp: LineData[] = [];
  const resultDown: LineData[] = [];
  
  for (let i = period - 1; i < data.length; i++) {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const time = data[i].time as any;
    const slice = data.slice(i - period + 1, i + 1);
    const closes = slice.map(d => Number((d as CandlestickData).close ?? 0));
    
    const sum = closes.reduce((a, b) => a + b, 0);
    const mid = sum / period;
    
    const variance = closes.reduce((acc, val) => acc + Math.pow(val - mid, 2), 0) / period;
    const std = Math.sqrt(variance);
    
    const up = mid + 2 * std;
    const down = mid - 2 * std;
    
    resultMid.push({ time, value: parseFloat(mid.toFixed(4)) });
    resultUp.push({ time, value: parseFloat(up.toFixed(4)) });
    resultDown.push({ time, value: parseFloat(down.toFixed(4)) });
  }
  return { mid: resultMid, up: resultUp, down: resultDown };
}
