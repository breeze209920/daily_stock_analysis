import type { IChartApi, Time } from 'lightweight-charts';
import type { HistogramData } from 'lightweight-charts';

import type { KLineData } from '../../utils/quantCalculations';
import { computeVwapSeries } from '../../utils/klineChartShared';
import { normalizeKLineTime } from '../../utils/klineNormalize';
import { palette } from '../../theme/tokens';

export const PERIOD_LABELS: Record<string, string> = {
  day: '日线',
  week: '周线',
  month: '月线',
  '60min': '60分',
  '30min': '30分',
  '15min': '15分',
  '5min': '5分',
  '1min': '分时',
};

/** A 股配色：红 = 上涨，绿 = 下跌 */
export const CN_COLORS = {
  up: palette('red-07'),
  down: palette('cyan-01'),
  predUp: palette('red-14'),
  predDown: palette('cyan-15'),
  volume: palette('cyan-14'),
  predVolume: palette('blue-38'),
};

/** 国际配色（保留备用） */
export const INTL_COLORS = {
  up: palette('cyan-11'),
  down: palette('red-13'),
  predUp: palette('green-18'),
  predDown: palette('red-25'),
  volume: palette('cyan-14'),
  predVolume: palette('blue-38'),
};

export const DARK_CHART = {
  bg: palette('blue-16'),
  text: palette('blue-44'),
  grid: palette('blue-17'),
  border: palette('blue-21'),
  crosshair: palette('blue-28'),
};

export const LIGHT_CHART = {
  bg: palette('white-05'),
  text: palette('blue-22'),
  grid: palette('white-01'),
  border: palette('slate-07'),
  crosshair: palette('blue-40'),
};

export const MA_CONFIG = [
  { period: 5, color: palette('orange-09') },
  { period: 10, color: palette('violet-04') },
  { period: 20, color: palette('cyan-05') },
];

type FunnelRecord = KLineData & {
  upperBound?: number;
  lowerBound?: number;
  upperBound95?: number;
  lowerBound95?: number;
  /** 历史字段别名：部分上游/快照使用 lower95Bound/upper95Bound。 */
  lower95Bound?: number;
  upper95Bound?: number;
  reliableHorizon?: boolean;
};

const finiteValue = (value: unknown): number | undefined =>
  typeof value === 'number' && Number.isFinite(value) ? value : undefined;

const minDefined = (values: Array<number | undefined>): number | undefined => {
  const clean = values.filter((value): value is number => value !== undefined);
  return clean.length > 0 ? Math.min(...clean) : undefined;
};

const maxDefined = (values: Array<number | undefined>): number | undefined => {
  const clean = values.filter((value): value is number => value !== undefined);
  return clean.length > 0 ? Math.max(...clean) : undefined;
};

/**
 * 构造预测置信漏斗的四条边界线。
 *
 * 兼容历史字段别名，并保证逐根满足 lower95 <= lower <= 蜡烛最低 <= 蜡烛最高
 * <= upper <= upper95：上游字段错位或手工快照不会画出交叉的漏斗线。
 */
export function buildFunnelData(predictedData: KLineData[]) {
  const upper: Array<{ time: Time; value: number }> = [];
  const lower: Array<{ time: Time; value: number }> = [];
  const upper95: Array<{ time: Time; value: number }> = [];
  const lower95: Array<{ time: Time; value: number }> = [];
  let reliableCount = predictedData.length;

  predictedData.forEach((data, index) => {
    const record = data as FunnelRecord;
    const time = record.time as Time;
    let lo95 = finiteValue(record.lowerBound95) ?? finiteValue(record.lower95Bound);
    let up95 = finiteValue(record.upperBound95) ?? finiteValue(record.upper95Bound);
    let lo = finiteValue(record.lowerBound);
    let up = finiteValue(record.upperBound);

    const candleLow = minDefined([
      finiteValue(record.low), finiteValue(record.open), finiteValue(record.close),
    ]);
    const candleHigh = maxDefined([
      finiteValue(record.high), finiteValue(record.open), finiteValue(record.close),
    ]);

    if (lo95 !== undefined && candleLow !== undefined) lo95 = Math.min(lo95, candleLow);
    if (lo !== undefined) {
      if (lo95 !== undefined) lo = Math.max(lo, lo95);
      if (candleLow !== undefined) lo = Math.min(lo, candleLow);
    }
    if (up95 !== undefined && candleHigh !== undefined) up95 = Math.max(up95, candleHigh);
    if (up !== undefined) {
      if (up95 !== undefined) up = Math.min(up, up95);
      if (candleHigh !== undefined) up = Math.max(up, candleHigh);
    }

    if (up !== undefined) upper.push({ time, value: up });
    if (lo !== undefined) lower.push({ time, value: lo });
    if (up95 !== undefined) upper95.push({ time, value: up95 });
    if (lo95 !== undefined) lower95.push({ time, value: lo95 });
    if (record.reliableHorizon === false && reliableCount === predictedData.length) {
      reliableCount = index;
    }
  });

  return { upper, lower, upper95, lower95, reliableCount };
}

export function buildVolumeData(
  data: KLineData[],
  upColor: string,
  downColor: string,
): HistogramData[] {
  return data
    .filter((bar) => bar.volume != null && bar.volume > 0)
    .map((bar) => ({
      time: bar.time,
      value: bar.volume!,
      color: Number(bar.close ?? 0) >= Number(bar.open ?? 0)
        ? `${upColor}99`
        : `${downColor}99`,
    })) as HistogramData[];
}

export const INTRADAY_FULL_RANGE = { from: -0.5, to: 240.5 } as const;

// 预测模式下默认可视的历史根数（非日K周期）。取足够大的值，让首屏尽量铺满已有历史，
// 用户仍可用滚轮缩放细看。
const PREDICTION_VISIBLE_HISTORY_BARS = 1500;

// 日K默认可视历史根数：与普通K线「最近 60 根」的常规视图保持一致，
// 避免首屏一次性铺满全量历史导致K线过密；需要更早历史时仍可用滚轮缩放。
export const PREDICTION_DAILY_VISIBLE_HISTORY_BARS = 60;

export function getPredictionDefaultVisibleRange(
  historicalCount: number,
  predictedCount: number,
  visibleHistoryBars: number = PREDICTION_VISIBLE_HISTORY_BARS,
) {
  return {
    from: Math.max(0, historicalCount - visibleHistoryBars),
    to: historicalCount + predictedCount,
  };
}

export function getPredictionOverlayRect(
  timeScale: ReturnType<IChartApi['timeScale']>,
  predictedData: KLineData[],
) {
  const firstPredTime = predictedData[0]?.time;
  const lastPredTime = predictedData[predictedData.length - 1]?.time;
  if (firstPredTime == null || lastPredTime == null) return null;

  const firstX = timeScale.timeToCoordinate(firstPredTime as Time);
  const lastX = timeScale.timeToCoordinate(lastPredTime as Time);
  if (firstX === null || lastX === null) return null;

  const barSpacing = Math.max(1, Number((timeScale.options?.() as { barSpacing?: number })?.barSpacing ?? 6));
  const chartWidth = Number(timeScale.width?.() ?? 0);
  const left = Math.max(0, firstX - barSpacing / 2);
  const right = chartWidth > 0 ? Math.min(chartWidth, lastX + barSpacing / 2) : lastX + barSpacing / 2;
  return right > left ? { left, width: right - left } : null;
}

export function buildIntradayTail(lastTime: number): Array<{ time: number }> {
  const dayStart = Math.floor(lastTime / 86400) * 86400;
  const slots: number[] = [];
  const push = (hour: number, minute: number) => slots.push(dayStart + (hour * 60 + minute) * 60);

  for (let hour = 9; hour <= 11; hour += 1) {
    for (let minute = 0; minute < 60; minute += 1) {
      if (hour === 9 && minute < 30) continue;
      if (hour === 11 && minute > 30) continue;
      push(hour, minute);
    }
  }
  for (let hour = 13; hour <= 15; hour += 1) {
    for (let minute = 0; minute < 60; minute += 1) {
      if (hour === 13 && minute === 0) continue;
      if (hour === 15 && minute > 0) continue;
      push(hour, minute);
    }
  }

  return slots.filter((time) => time > lastTime).map((time) => ({ time }));
}

export function padIntradayTail<T extends { time: Time }>(data: T[]): T[] {
  const last = data[data.length - 1];
  if (!last || typeof last.time !== 'number') return data;
  return [...data, ...buildIntradayTail(last.time)] as T[];
}

export function restoreIntradayView(
  timeScale: ReturnType<IChartApi['timeScale']> | null | undefined,
  previousRightEdge: number | null | undefined,
): void {
  if (!timeScale || previousRightEdge == null) return;
  try {
    const range = timeScale.getVisibleLogicalRange();
    if (!range) return;
    timeScale.scrollToPosition(previousRightEdge - (range.to - timeScale.scrollPosition()), false);
  } catch {
    // Chart can be disposed while a resize callback is in flight.
  }
}

export function buildIntradaySeriesData(historicalData: KLineData[]) {
  const areaData = historicalData.map((data) => ({ time: data.time, value: data.close }));
  if (areaData.length === 0) return { areaData, vwapData: [] };

  const vwapData = computeVwapSeries(historicalData, (bar) => bar.time as Time);
  return {
    areaData: padIntradayTail(areaData),
    vwapData: padIntradayTail(vwapData),
  };
}

export function toChartTime(date: string, minutePeriod: boolean): Time {
  return normalizeKLineTime(date, minutePeriod ? '5min' : 'day') as Time;
}
