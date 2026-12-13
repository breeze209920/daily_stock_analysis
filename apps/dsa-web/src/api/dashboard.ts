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

/**
 * 方向能力诊断：把「方向命中率」放回恒定基线的参照系里。
 * 基线只在有方向判断的同一批样本上计算，与命中率同分母（见 next_day_ledger.stats）。
 */
export interface LedgerDirectionDiagnostics {
  effectiveDays: number;
  covered: number;
  coveragePct?: number | null;
  alwaysUpHitRatePct?: number | null;
  alwaysDownHitRatePct?: number | null;
  baselineHitRatePct?: number | null;
  directionHitRatePct?: number | null;
  edgeVsBaselinePct?: number | null;
  verdict?: string;
  note?: string;
}

export interface LedgerStats {
  verified: number;
  unavailable?: number;
  mapeMeanPct?: number | null;
  mapeMedianPct?: number | null;
  hitRatePct?: number | null;
  anchorMapeMeanPct?: number | null;
  directionHitRatePct?: number | null;
  /** 旧后端无此字段时前端自动退化为「只显示命中率」，不误报基线。 */
  directionDiagnostics?: LedgerDirectionDiagnostics | null;
  rangeCoveragePct?: number | null;
  grades?: Record<string, number>;
}

export interface LedgerContext {
  available: boolean;
  stats?: LedgerStats | null;
  recent?: Array<Record<string, unknown>>;
  error?: string;
}

/** 预测 OHLC 的技术因子快照（后端 ``src.services.ohlc_factors``，字段经 toCamelCase）。 */
export interface OhlcFactors {
  available: boolean;
  barsUsed?: number;
  ma?: Record<string, unknown>;
  bollinger?: Record<string, unknown>;
  volume?: Record<string, unknown>;
  candle?: Record<string, unknown>;
  trend?: Record<string, unknown>;
  signals?: Record<string, unknown>;
  dimensionHints?: Record<string, string>;
  bias?: Record<string, unknown>;
}

/** 本次预测实际生效的因子调整量（有界，供核对与 A/B 审计）。 */
export interface OhlcFactorAdjustment {
  mode: string;
  driftDamping: number;
  meanReversionPct: number;
  wickScale: number;
  confidenceDelta: number;
  baseDriftPct: number;
}

/**
 * 独立次日方向信号（后端 ``src.services.ohlc_direction``，字段经 toCamelCase）。
 * 与四价精度解耦：四价仍按 MAPE 最优收敛，方向单独给状态校准结论。
 */
export interface OhlcDirection {
  schemaVersion: number;
  available: boolean;
  mode: string;
  label: string;
  labelCn: string;
  baseLabel: string;
  baseLabelCn: string;
  probability: number;
  confidence: { level: string; score: number };
  abstain: boolean;
  actionable: boolean;
  calibration: {
    applied: boolean;
    state: string;
    reversalRisk: boolean;
    lowZone: boolean;
    highScoreZone: boolean;
    score: number | null;
    bollPctB: number | null;
    ma20DeviationPct: number | null;
    reasons: string[];
  };
  evidence: {
    baseUpRatePct: number;
    alwaysDownHitRatePct: number;
    empiricalHitRatePct: number;
    note: string;
  };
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
  /** v2 技术因子快照与调整量；旧后端（v1）不会返回，缺省时面板自动隐藏该区。 */
  factors?: OhlcFactors;
  factorAdjustment?: OhlcFactorAdjustment;
  /** 独立方向信号；旧后端（v2 之前）不会返回，缺省时面板自动隐藏该区。 */
  direction?: OhlcDirection;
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
