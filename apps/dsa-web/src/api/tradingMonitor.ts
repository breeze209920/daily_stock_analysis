/**
 * 交易数据监控与智能提示 API。
 *
 * 对应后端：
 * - GET /api/v1/trading-monitor/snapshot  最新一轮 LC / OHLC 偏差评测
 * - GET /api/v1/trading-monitor/alerts    提醒留痕（JSONL）
 */

import apiClient from './index';
import { toCamelCase } from './utils';

export type TradingMonitorLevel =
  | 'normal'
  | 'deviation_warn'
  | 'key_confirm'
  | 'strong_signal';

export type TradingMonitorAction = 'watch' | 'entry' | 'exit';

export interface TradingMonitorOhlc {
  open?: number | null;
  high?: number | null;
  low?: number | null;
  close?: number | null;
}

export interface TradingMonitorSignal {
  stockCode: string;
  stockName: string;
  level: TradingMonitorLevel;
  levelLabel: string;
  levelRank: number;
  action: TradingMonitorAction;
  actionLabel: string;
  reasons: string[];
  actual: TradingMonitorOhlc;
  predicted: TradingMonitorOhlc;
  devPct: TradingMonitorOhlc;
  devAvgAbsPct: number;
  matchScore: number;
  lcActualLowToClosePct: number;
  lcActualLowToHighPct?: number | null;
  lcPredLowToClosePct?: number | null;
  lcPredLowToHighPct?: number | null;
  prevClose?: number | null;
  targetDate?: string;
  dataAgeMs?: number | null;
  /** 关注池来源标签：holding=持仓 / pick=选股 / watch=自选。 */
  watchSource?: string;
}

export interface TradingMonitorSnapshot {
  enabled: boolean;
  sessionActive: boolean;
  targetDate: string;
  predictionStale: boolean;
  predictionsGeneratedAt?: string;
  snapshotAt?: string | null;
  dataAgeMs?: number | null;
  snapshotElapsedMs?: number | null;
  universe: number;
  universeTotal?: number;
  watchUniverse?: WatchUniverseSnapshot | null;
  quoted: number;
  evaluated: number;
  counts: Record<string, number>;
  stats: { avgMatch?: number | null; medianLcPct?: number | null };
  signals: TradingMonitorSignal[];
  lastRunAt?: string | null;
  intervalMs: number;
  thresholds: Record<string, number>;
  error?: string | null;
  note?: string;
}

export interface TradingMonitorAlert {
  triggeredAt: string;
  stockCode: string;
  stockName?: string;
  level: TradingMonitorLevel;
  levelLabel: string;
  action: TradingMonitorAction;
  actionLabel: string;
  lcActualLowToClosePct?: number | null;
  lcActualLowToHighPct?: number | null;
  lcPredLowToClosePct?: number | null;
  lcPredLowToHighPct?: number | null;
  actualOhlc: TradingMonitorOhlc;
  predictedOhlc: TradingMonitorOhlc;
  devPct: TradingMonitorOhlc;
  devAvgAbsPct?: number | null;
  matchScore?: number | null;
  dataAgeMs?: number | null;
  /** 关注池来源标签：holding=持仓 / pick=选股 / watch=自选。 */
  watchSource?: string;
  reasons?: string[];
}

/** 关注池（持仓 ∪ 四价选股 ∪ 自选盯盘），三模块打通对齐的统一数据源。 */
export interface WatchUniverseSnapshot {
  mode: 'all' | 'focused';
  codes: string[];
  sources: Record<string, string>;
  allSources?: Record<string, string[]>;
  counts: { holding: number; pick: number; watch: number; total: number };
  errors?: string[];
  cachedAt?: number;
  config?: {
    includeHoldings?: boolean;
    includePicks?: boolean;
    picksLimit?: number;
    watchCodes?: string;
  };
}

/** 全市场所有个股 · 强交易信号（只读按需扫描，独立于关注池后台评测）。 */
export interface AllStrongSignalsSnapshot {
  enabled: boolean;
  /** 全市场强信号只在交易时段用实时价评测；休市为 false。 */
  sessionActive?: boolean;
  scope: 'all';
  targetDate: string;
  predictionStale: boolean;
  predictionsGeneratedAt?: string;
  universeTotal: number;
  universe: number;
  quoted: number;
  evaluated: number;
  strongTotal: number;
  shown: number;
  signals: TradingMonitorSignal[];
  dataAgeMs?: number | null;
  snapshotAt?: string | null;
  lastRunAt?: string | null;
  intervalMs: number;
  cacheTtlS: number;
  cacheHit?: boolean;
  /** 降级来源标识：all_market_last=沿用上一份全市场快照；null=正常。P-11 快照隔离。 */
  fallbackScope?: 'all_market_last' | null;
  error?: string | null;
  note?: string;
}

const BASE = '/api/v1/trading-monitor';

/** 全市场强交易信号：topN 不传=全部；refresh=true 跳过短 TTL 缓存。 */
export const getAllStrongSignals = async (
  topN?: number,
  refresh = false,
): Promise<AllStrongSignalsSnapshot> => {
  const { data } = await apiClient.get(`${BASE}/strong-signals`, {
    params: { ...(topN ? { top_n: topN } : {}), refresh },
    silent: true,
  });
  return toCamelCase<AllStrongSignalsSnapshot>(data?.data ?? data);
};

export const getTradingMonitorSnapshot = async (): Promise<TradingMonitorSnapshot> => {
  const { data } = await apiClient.get(`${BASE}/snapshot`, { silent: true });
  return toCamelCase<TradingMonitorSnapshot>(data?.data ?? data);
};

export const getTradingMonitorUniverse = async (
  refresh = false,
): Promise<WatchUniverseSnapshot> => {
  const { data } = await apiClient.get(`${BASE}/universe`, {
    params: { refresh },
    silent: true,
  });
  return toCamelCase<WatchUniverseSnapshot>(data?.data ?? data);
};

