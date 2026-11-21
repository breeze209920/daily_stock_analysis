/**
 * 智能体盯盘大屏聚合接口
 *
 * 对应后端（`api/v1/endpoints/dashboard.py`）：
 * - GET /api/v1/dashboard/capabilities
 * - GET /api/v1/dashboard/weekly/{code}
 * - GET /api/v1/dashboard/ohlc-forecast/{code}
 * - GET /api/v1/dashboard/ohlc-accuracy
 *
 * 约定：四价预测、周线 OHLC 与台账偏差统一收敛为 `types/ohlc.ts` 的字段口径。
 */

import apiClient from './index';
import { toCamelCase } from './utils';

export interface DashboardCapabilities {
  schemaVersion: number;
  ohlcSchemaVersion: number;
  weatherEnabled: boolean;
  crawlerEnabled: boolean;
  weeklyReportEnabled: boolean;
  ohlcForecastEnabled: boolean;
  themes: string[];
  defaultTheme: string;
}

export interface WeeklyBar {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  pctChg?: number;
}

export interface WeeklyMetrics {
  available: boolean;
  weeks: number;
  lastClose: number;
  weekChangePct: number;
  trend: 'up' | 'down' | 'flat';
  ma12: number | null;
  ma12Slope: number | null;
  returns: { w4Pct: number | null; w12Pct: number | null; w26Pct: number | null };
  macd: {
    dif: number | null;
    dea: number | null;
    hist: number | null;
    bullish: boolean;
    bearish: boolean;
  };
  support: number;
  resistance: number;
  yearHigh: number;
  yearLow: number;
  yearPositionPct: number | null;
  volumeRatio: number | null;
  streak: number;
}

export interface WeeklyReport {
  schemaVersion: number;
  available: boolean;
  code: string;
  name?: string;
  source?: string;
  generatedAt?: string;
  asOf?: string;
  bars?: WeeklyBar[];
  metrics?: WeeklyMetrics;
  reason?: string;
  cacheHit?: boolean;
  storedAt?: number;
}

export interface ForecastReasoning {
  score: number;
  action: string | null;
  weeklyTrend: string;
  scoreTiltPct: number;
  actionTiltPct: number;
  weeklyTiltPct: number;
  totalTiltPct: number;
}

export interface LedgerDeviationField {
  pred: number;
  actual: number;
  devPct: number;
  absDevPct: number;
}

export interface LedgerStats {
  verified: number;
  unavailable?: number;
  mapeMeanPct?: number | null;
  mapeMedianPct?: number | null;
  hitRatePct?: number | null;
  anchorMapeMeanPct?: number | null;
  directionHitRatePct?: number | null;
  rangeCoveragePct?: number | null;
  grades?: Record<string, number>;
}

export interface LedgerContext {
  available: boolean;
  stats?: LedgerStats | null;
  recent?: Array<Record<string, unknown>>;
  error?: string;
}

export interface OhlcForecast {
  schemaVersion: number;
  available: boolean;
  code: string;
  target: string;
  asOf: string | null;
  prevClose: number;
  open: number;
  high: number;
  low: number;
  close: number;
  changePct: number;
  rangePct: number;
  limitPct: number;
  band: { low: number; high: number };
  confidence: { level: string; score: number };
  method: string;
  reasoning: ForecastReasoning;
  /** 大盘指数 OHLC 锚：个股波动 / 动量按固定权重向指数收敛，缺数据时 available=false。 */
  market?: {
    available: boolean;
    code: string | null;
    asOf?: string | null;
    changePct?: number;
    momentumPct?: number;
    atrPct?: number;
    weight?: number;
  };
  inputs: {
    atrPct: number;
    momentumPct: number;
    driftPct: number;
    gapPct: number;
    wickPct: number;
  };
  valid: boolean;
  issues: string[];
  source?: string;
  reasoningDetail?: Record<string, unknown>;
  deviation?: LedgerContext;
}

export interface OhlcAccuracy {
  schemaVersion: number;
  source: string;
  days: number;
  code: string | null;
  metrics: LedgerStats;
}

interface Envelope<T> {
  success?: boolean;
  data?: T;
  detail?: string;
}

function unwrap<T>(payload: unknown): T {
  const parsed = toCamelCase<Envelope<T>>(payload);
  if (!parsed || parsed.data === undefined) {
    throw new Error(parsed?.detail || '接口返回缺少 data 字段');
  }
  return parsed.data;
}

export const dashboardApi = {
  async getCapabilities(): Promise<DashboardCapabilities> {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/dashboard/capabilities',
      { silent: true },
    );
    return unwrap<DashboardCapabilities>(response.data);
  },

  async getWeeklyReport(code: string, refresh = false): Promise<WeeklyReport> {
    const response = await apiClient.get<Record<string, unknown>>(
      `/api/v1/dashboard/weekly/${encodeURIComponent(code)}`,
      { params: refresh ? { refresh: true } : undefined, silent: true },
    );
    return unwrap<WeeklyReport>(response.data);
  },

  async getOhlcForecast(code: string, refresh = false): Promise<OhlcForecast> {
    const response = await apiClient.get<Record<string, unknown>>(
      `/api/v1/dashboard/ohlc-forecast/${encodeURIComponent(code)}`,
      { params: refresh ? { refresh: true } : undefined, silent: true },
    );
    return unwrap<OhlcForecast>(response.data);
  },

  async getOhlcAccuracy(days = 30, code = ''): Promise<OhlcAccuracy> {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/dashboard/ohlc-accuracy',
      { params: { days, ...(code ? { code } : {}) }, silent: true },
    );
    return unwrap<OhlcAccuracy>(response.data);
  },
};
