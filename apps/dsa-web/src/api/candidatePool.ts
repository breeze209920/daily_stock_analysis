/**
 * 数据层标的池 API（/api/v1/candidate-pool）。
 *
 * 五维强弱评分 + 噪音剔除，独立于临时持仓，供「评分概览」区块消费。
 */
import apiClient from './index';

const BASE = '/api/v1/candidate-pool';

export interface ScoreDimensions {
  prediction: number;
  momentum: number;
  consistency: number;
  liquidity: number;
  quality: number;
}

export interface PoolCandidate {
  code: string;
  name: string;
  rank: number;
  strengthScore: number | null;
  dimensions: ScoreDimensions;
  reasons: string[];
  kept: boolean;
  excludedReason: string;
  compositeScore: number | null;
  probUp: number | null;
  fillProb: number | null;
  expectedPct: number | null;
}

export interface CandidatePoolResult {
  tradeDate: string;
  targetDate: string;
  items: PoolCandidate[];
  total: number;
  kept: number;
  excluded: number;
  generated: number;
  error: string | null;
  errorCode: string | null;
}

const unwrap = <T,>(payload: unknown): T => (payload as { data?: T }).data as T;

export const candidatePoolApi = {
  pool: async (): Promise<CandidatePoolResult> => {
    const response = await apiClient.get<unknown>(BASE, { silent: true });
    return unwrap<CandidatePoolResult>(response);
  },
  refresh: async (): Promise<CandidatePoolResult> => {
    const response = await apiClient.post<unknown>(`${BASE}/refresh`);
    return unwrap<CandidatePoolResult>(response);
  },
};

export const DIMENSION_LABELS: Record<keyof ScoreDimensions, string> = {
  prediction: '预测强度',
  momentum: '趋势动量',
  consistency: '预测一致性',
  liquidity: '可成交',
  quality: '质量可信',
};
