/**
 * 预测会话的纯逻辑：参数指纹、本地缓存会话键、缓存可用性、交易日推演，
 * 以及做 T 参数/提醒的本地读取。
 *
 * 与渲染无关，便于单测；面板组件只负责把它们接到状态与 UI 上。
 */

import type { ForecastResponse } from '../../../types/analysis';
import { getShanghaiHour, getTodayInShanghai } from '../../../utils/format';
import { DEFAULT_T0_SIGNAL_PARAMS, type T0SignalParams } from '../../../utils/intradayT0Signals';

export const T0_PARAMS_KEY = 'dsa.t0SignalParams';
export const T0_ALERT_KEY = 'dsa.t0AlertEnabled';

export type PredictionParams = {
  lookback: number;
  predLen: number;
  modelType: string;
  temperature: number;
  topP: number;
  sampleCount: number;
  applyPriceLimit: boolean;
};

export const DEFAULT_PARAMS: PredictionParams = {
  lookback: 180,
  predLen: 3,
  modelType: 'kronos-mini',
  temperature: 0.3,
  topP: 0.88,
  sampleCount: 5,
  applyPriceLimit: true,
};

export const HORIZON_PRESETS: Record<number, Partial<PredictionParams>> = {
  3: { lookback: 180, temperature: 0.30, topP: 0.88, sampleCount: 5 },
  5: { lookback: 240, temperature: 0.35, topP: 0.90, sampleCount: 5 },
  7: { lookback: 300, temperature: 0.42, topP: 0.92, sampleCount: 6 },
  10: { lookback: 360, temperature: 0.48, topP: 0.92, sampleCount: 6 },
  15: { lookback: 400, temperature: 0.52, topP: 0.93, sampleCount: 6 },
  20: { lookback: 400, temperature: 0.55, topP: 0.94, sampleCount: 7 },
};

export function loadT0SignalParams(): T0SignalParams {
  try {
    const raw = localStorage.getItem(T0_PARAMS_KEY);
    if (raw) return { ...DEFAULT_T0_SIGNAL_PARAMS, ...(JSON.parse(raw) as Partial<T0SignalParams>) };
  } catch { /* 忽略损坏的本地参数 */ }
  return DEFAULT_T0_SIGNAL_PARAMS;
}

export function loadT0AlertEnabled(): boolean {
  try { return localStorage.getItem(T0_ALERT_KEY) === '1'; } catch { return false; }
}

export function forecastCacheScope(params: PredictionParams): string {
  return [
    params.lookback,
    params.predLen,
    params.modelType,
    params.temperature,
    params.topP,
    params.sampleCount,
    params.applyPriceLimit ? 1 : 0,
  ].join(':');
}

export function forecastCacheSession(): string {
  const date = getTodayInShanghai();
  const hour = getShanghaiHour();
  const session = Number.isFinite(hour) && hour >= 15 ? 'postclose' : 'preclose';
  return `${date}:${session}`;
}

/**
 * 本地缓存可用性：**盘中预测的锚点必须是今天**。
 *
 * 盘中后端 `require_intraday=True` 本应注入当日实时 bar 作为锚点；但联网全源失败时会回落
 * 仓库，锚点停在上一交易日（`asOfDate < 今天`）。这类降级预测一旦写进缓存，会在整个交易
 * 时段被当成「当前预测」反复复现——实测 600641 2026-10-09：13:38 的降级结果（开盘 46.28、
 * 锚点 10-08）一直复现到收盘，而当日实际开 44.20。
 *
 * 收盘后 / 盘前的预测锚点本身就可能落在上一交易日，故不做此约束。
 */
export function isForecastCacheUsable(cached: ForecastResponse): boolean {
  const freshness = cached.summary?.dataFreshness;
  if (freshness?.marketPhase !== 'intraday') return true;
  const anchorDate = String(freshness.asOfDate ?? cached.asOfDate ?? '').slice(0, 10);
  return anchorDate === getTodayInShanghai().slice(0, 10);
}

function parseDateOnly(value?: string | null): Date | null {
  const dateText = String(value ?? '').slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(dateText)) return null;
  const date = new Date(`${dateText}T00:00:00Z`);
  return Number.isNaN(date.getTime()) ? null : date;
}

function formatDateOnly(date: Date): string {
  return date.toISOString().slice(0, 10);
}

export function buildFutureTradingDates(
  lastHistoryDate: string,
  count: number,
  nextTradingDate?: string | null,
): string[] {
  if (count <= 0) return [];

  const lastHistory = parseDateOnly(lastHistoryDate);
  if (!lastHistory) return [];

  const backendNext = parseDateOnly(nextTradingDate);
  const start = backendNext && backendNext.getTime() > lastHistory.getTime()
    ? backendNext
    : new Date(lastHistory.getTime() + 24 * 60 * 60 * 1000);

  const dates: string[] = [];
  const cursor = new Date(start.getTime());
  while (dates.length < count) {
    const weekday = cursor.getUTCDay();
    if (weekday !== 0 && weekday !== 6) {
      dates.push(formatDateOnly(cursor));
    }
    cursor.setUTCDate(cursor.getUTCDate() + 1);
  }
  return dates;
}
