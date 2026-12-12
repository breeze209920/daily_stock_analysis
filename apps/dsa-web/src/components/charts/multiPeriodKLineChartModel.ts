import type { IChartApi, Time } from 'lightweight-charts';
import type { HistogramData } from 'lightweight-charts';

import type { KLineData } from '../../utils/quantCalculations';
import { computeVwapSeries } from '../../utils/klineChartShared';
import { normalizeKLineTime } from '../../utils/klineNormalize';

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
  up: '#E53935',
  down: '#00897B',
  predUp: '#EF9A9A',
  predDown: '#80CBC4',
  volume: '#546E7A',
  predVolume: '#8CA0AB',
};

/** 国际配色（保留备用） */
export const INTL_COLORS = {
  up: '#26A69A',
  down: '#EF5350',
  predUp: '#A5D6A7',
  predDown: '#FFAB91',
  volume: '#546E7A',
  predVolume: '#8CA0AB',
};

export const DARK_CHART = {
  bg: '#161B26',
  text: '#C9CDD6',
  grid: '#1F2636',
  border: '#2A3344',
  crosshair: '#4A5568',
};

export const LIGHT_CHART = {
  bg: '#FAFBFC',
  text: '#374151',
  grid: '#EAECF0',
  border: '#D1D5DB',
  crosshair: '#9CA3AF',
};

export const MA_CONFIG = [
  { period: 5, color: '#F5A623' },
  { period: 10, color: '#8B5CF6' },
  { period: 20, color: '#06B6D4' },
];

export function buildFunnelData(predictedData: KLineData[]) {
  const upper: Array<{ time: Time; value: number }> = [];
  const lower: Array<{ time: Time; value: number }> = [];
  const upper95: Array<{ time: Time; value: number }> = [];
  const lower95: Array<{ time: Time; value: number }> = [];
  let reliableCount = predictedData.length;

  predictedData.forEach((data, index) => {
    const record = data as KLineData & {
      upperBound?: number;
      lowerBound?: number;
      upperBound95?: number;
      lowerBound95?: number;
      reliableHorizon?: boolean;
    };
    if (record.upperBound !== undefined) upper.push({ time: record.time as Time, value: record.upperBound });
    if (record.lowerBound !== undefined) lower.push({ time: record.time as Time, value: record.lowerBound });
    if (record.upperBound95 !== undefined) upper95.push({ time: record.time as Time, value: record.upperBound95 });
    if (record.lowerBound95 !== undefined) lower95.push({ time: record.time as Time, value: record.lowerBound95 });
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
