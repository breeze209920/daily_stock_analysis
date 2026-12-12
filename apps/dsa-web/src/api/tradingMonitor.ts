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
  reasons?: string[];
}

const BASE = '/api/v1/trading-monitor';

export const getTradingMonitorSnapshot = async (): Promise<TradingMonitorSnapshot> => {
  const { data } = await apiClient.get(`${BASE}/snapshot`, { silent: true });
  return toCamelCase<TradingMonitorSnapshot>(data?.data ?? data);
};

export const getTradingMonitorAlerts = async (
  limit = 50,
): Promise<{ items: TradingMonitorAlert[]; logPath: string }> => {
  const { data } = await apiClient.get(`${BASE}/alerts`, {
    params: { limit },
    silent: true,
  });
  return toCamelCase(data?.data ?? data);
};
