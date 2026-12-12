/**
 * 主力资金行为监测：吸筹区间识别 API。
 *
 * 对应后端：
 * - GET /api/v1/capital-accumulation/{stock_code}/zones  区间 + 强度 + 回溯验证 + 早期信号
 * - GET /api/v1/capital-accumulation/{stock_code}/alerts 预警摘要
 *
 * 说明：资金方向由日线 OHLCV 推导（CLV 资金流代理 + OBV + 量比），不是逐笔资金流。
 */

import apiClient from './index';
import { toCamelCase } from './utils';

export type AccumulationGrade = 'weak' | 'medium' | 'strong';

export interface AccumulationVerification {
  forwardBars: number;
  ret5dPct?: number | null;
  ret10dPct?: number | null;
  ret20dPct?: number | null;
  maxGainPct?: number | null;
  maxDrawdownPct?: number | null;
  breakout: boolean;
  verdict: 'validated' | 'neutral' | 'failed' | 'pending';
}

export interface AccumulationOutlook {
  historicalHitRate?: number | null;
  sampleSize?: number | null;
  avgForwardGainPct?: number | null;
  expectedDays?: number | null;
  targetPriceLow?: number | null;
  targetPriceHigh?: number | null;
  basis?: string;
}

export interface AccumulationZone {
  startDate: string;
  endDate: string;
  startIndex: number;
  endIndex: number;
  durationDays: number;
  strengthScore: number;
  grade: AccumulationGrade;
  peakScore: number;
  avgScore: number;
  priceLow: number;
  priceHigh: number;
  priceRangePct?: number | null;
  avgVolumeRatio?: number | null;
  netFlowRatio?: number | null;
  status: 'active' | 'closed';
  verification: AccumulationVerification;
  outlook?: AccumulationOutlook | null;
}

export interface AccumulationSignal {
  signal: string;
  level: 'watch' | 'confirm' | 'strong';
  triggerDate: string;
  score: number;
  zonePreview: {
    startDate: string;
    endDate: string;
    durationDays: number;
    strengthScore: number;
    grade: AccumulationGrade;
    priceLow: number;
    priceHigh: number;
    netFlowRatio?: number | null;
  };
  outlook?: AccumulationOutlook | null;
  message: string;
}

export interface AccumulationStats {
  zones: number;
  closed: number;
  validated: number;
  failed: number;
  hitRate?: number | null;
  avgForwardGainPct?: number | null;
  avgValidatedDuration?: number | null;
}

export interface CapitalAccumulationAnalysis {
  stockCode: string;
  generatedAt: string;
  dataSource?: string;
  barsUsed: number;
  latestDate?: string | null;
  dataQuality: 'ok' | 'insufficient';
  zones: AccumulationZone[];
  activeZone?: AccumulationZone | null;
  earlySignal?: AccumulationSignal | null;
  stats: AccumulationStats;
  config?: {
    enterScore: number;
    exitScore: number;
    minDuration: number;
    forwardBars: number;
  };
}

const BASE = '/api/v1/capital-accumulation';

export const getCapitalAccumulation = async (
  stockCode: string,
  options: { limit?: number; includeRealtime?: boolean; refresh?: boolean } = {},
): Promise<CapitalAccumulationAnalysis> => {
  const { limit = 320, includeRealtime = true, refresh = false } = options;
  const { data } = await apiClient.get(`${BASE}/${encodeURIComponent(stockCode)}/zones`, {
    params: {
      limit,
      include_realtime: includeRealtime,
      refresh,
    },
    timeout: 15_000,
    silent: true,
  });
  return toCamelCase<CapitalAccumulationAnalysis>(data?.data ?? data);
};
