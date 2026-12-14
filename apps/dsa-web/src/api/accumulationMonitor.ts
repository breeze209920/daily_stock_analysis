/**
 * 吸筹秒级监控 API。
 *
 * 对应后端：
 * - GET /api/v1/accumulation-monitor/snapshot  最新一轮动作评测
 * - GET /api/v1/accumulation-monitor/alerts    提醒留痕
 * - GET /api/v1/accumulation-monitor/config    配置与运行状态
 */

import apiClient from './index';
import { toCamelCase } from './utils';

export type AccumMonitorLevel = 'none' | 'info' | 'warning' | 'critical';
export type AccumMonitorAction = 'zone_break' | 'zone_breakout' | 'zone_touch' | 'zone_watch';

export interface AccumMonitorSignal {
  stockCode: string;
  stockName: string;
  action: AccumMonitorAction;
  level: AccumMonitorLevel;
  levelRank: number;
  grade: 'weak' | 'medium' | 'strong' | string;
  price: number;
  zoneLow: number;
  zoneHigh: number;
  durationDays?: number | null;
  reasons: string[];
  watchSource?: string;
  dataAgeMs?: number | null;
}

export interface AccumMonitorSnapshot {
  enabled: boolean;
  sessionActive: boolean;
  universeMode: string;
  universe: number;
  analyzed: number;
  actions: Record<string, number>;
  signals: AccumMonitorSignal[];
  watchUniverse?: WatchUniverseRef | null;
  dataAgeMs?: number | null;
  lastRunAt?: string | null;
  intervalMs: number;
  error?: string | null;
  note?: string;
}

interface WatchUniverseRef {
  mode: string;
  counts: { holding: number; pick: number; watch: number; total: number };
}

export interface AccumMonitorConfigData {
  enabled: boolean;
  intervalMs: number;
  universeMode: string;
  includeHoldings: boolean;
  includePicks: boolean;
  picksLimit: number;
  watchCodes: string;
  minGrade: string;
  zoneTouchPct: number;
  cooldownSeconds: number;
  notifyStrong: boolean;
  alertLogPath: string;
}

const BASE = '/api/v1/accumulation-monitor';

export const getAccumMonitorSnapshot = async (): Promise<AccumMonitorSnapshot> => {
  const { data } = await apiClient.get(`${BASE}/snapshot`, { silent: true });
  return toCamelCase<AccumMonitorSnapshot>(data?.data ?? data);
};

export const getAccumMonitorConfig = async (): Promise<AccumMonitorConfigData> => {
  const { data } = await apiClient.get(`${BASE}/config`, { silent: true });
  return toCamelCase<AccumMonitorConfigData>(data?.data ?? data);
};
