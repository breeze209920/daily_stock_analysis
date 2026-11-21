/**
 * K 线图表共享常量与构建器
 *
 * 统一 KLineChart（PredictionPanel 用）与 MultiPeriodKLineChart（K线抽屉/盯盘用）
 * 的标记样式、分时槽数与 VWAP 算法，避免同一信号在两张图上表现分叉。
 * 时间坐标映射（timeFor）由调用方提供，各自保持与自身图表数据口径一致。
 */

import type { SeriesMarker, Time } from 'lightweight-charts';

import type { KLinePeriod } from '../api/kline';
import { calcMA5Strategy, type BarSignal } from './ma5Strategy';
import { barDisplayKey } from './klineNormalize';

/** A股全天分时槽数：9:30-11:30 (121) + 13:01-15:00 (120) = 241（同花顺口径，开盘到收盘全天） */
export const INTRADAY_SLOTS = 241;

/** K 线周期全集与中文标签（单一事实源：K线抽屉/历史趋势抽屉共用） */
export const ALL_KLINE_PERIODS: readonly KLinePeriod[] = ['1min', '5min', '15min', '30min', '60min', 'day', 'week', 'month'];

export const KLINE_PERIOD_LABELS: Record<KLinePeriod, string> = {
  '1min': '分时', '5min': '5分', '15min': '15分', '30min': '30分', '60min': '60分', day: '日K', week: '周K', month: '月K',
};

/** MA5 五大规则信号标记样式（单一事实源，两套 K 线图共用） */
export const MA5_MARKER_SHAPES: Record<string, 'circle' | 'arrowUp' | 'arrowDown'> = {
  big_yang: 'circle',
  buy_point: 'arrowUp',
  half_sell: 'arrowDown',
  break_ma5: 'arrowDown',
  clear_all: 'arrowDown',
};

export const MA5_MARKER_COLORS: Record<string, string> = {
  big_yang: '#ff4d4f',   // 大阳线：红
  buy_point: '#52c41a',  // 买点：绿
  half_sell: '#faad14',  // 减仓：橙
  break_ma5: '#ff7a00',  // 破位：橘红警示
  clear_all: '#cf1322',  // 清仓：红
};

function timeCompare(a: unknown, b: unknown): number {
  if (typeof a === 'number' && typeof b === 'number') return a - b;
  const sa = String(a);
  const sb = String(b);
  return sa < sb ? -1 : sa > sb ? 1 : 0;
}

/**
 * 由 MA5 策略结果构建统一标记。
 * timeFor(date) 将策略信号日期映射到调用方图表的时间坐标；
 * 调用方数据若已带归一化 time 字段（PredictionPanel 管线），优先使用。
 */
export function buildMa5Markers(
  data: Array<{ date?: string | number; time?: string | number }>,
  timeFor: (date: string) => Time,
): SeriesMarker<Time>[] {
  const strategy = calcMA5Strategy(data as any);
  if (!strategy || strategy.signals.length === 0) return [];

  // 仅当数据已带归一化 time（PredictionPanel 管线）时优先使用；
  // 其余情况（API 原始 bars）交由 timeFor 完成周期时间映射。
  const timeMap = new Map(data.map((d) => [barDisplayKey(d), d.time]));
  const signalsByDate = new Map<string, BarSignal[]>();
  strategy.signals.forEach((s) => {
    if (!signalsByDate.has(s.date)) signalsByDate.set(s.date, []);
    signalsByDate.get(s.date)!.push(s);
  });

  const markers: SeriesMarker<Time>[] = [];
  Array.from(signalsByDate.entries()).forEach(([date, sigs]) => {
    sigs.forEach((s) => {
      markers.push({
        time: (timeMap.get(date) ?? timeFor(date)) as Time,
        position: s.type === 'buy_point' || s.type === 'big_yang' ? 'belowBar' : 'aboveBar',
        shape: MA5_MARKER_SHAPES[s.type] ?? 'circle',
        color: MA5_MARKER_COLORS[s.type] ?? '#888',
        text: '',
        size: s.type === 'buy_point' || s.type === 'clear_all' ? 1.5 : 1,
      });
    });
  });
  return markers.sort((a, b) => timeCompare(a.time, b.time));
}

/** 成交量格式化（亿/万） */
export function fmtVolume(v: number): string {
  if (v > 1e8) return (v / 1e8).toFixed(2) + '亿';
  if (v > 1e4) return (v / 1e4).toFixed(2) + '万';
  return String(v);
}

/** 分时 VWAP 均价序列：按日重置累积、按时间去重（两套图共用同一算法） */
export function computeVwapSeries(
  bars: Array<{ date?: string; time?: string | number; close?: number; volume?: number }>,
  timeFor: (bar: { date?: string; time?: string | number }) => Time,
): Array<{ time: Time; value: number }> {
  let currentDay = '';
  let cumVol = 0;
  let cumAmount = 0;
  const vwapDataMap = new Map<string, { time: Time; value: number }>();
  bars.forEach((b) => {
    const day = (b.date || '').substring(0, 10);
    if (day && day !== currentDay) {
      currentDay = day;
      cumVol = 0;
      cumAmount = 0;
    }
    const vol = b.volume || 0;
    cumVol += vol;
    cumAmount += (b.close || 0) * vol;
    const time = timeFor(b);
    const value = cumVol > 0 ? cumAmount / cumVol : b.close || 0;
    vwapDataMap.set(String(time), { time, value });
  });
  return Array.from(vwapDataMap.values());
}
