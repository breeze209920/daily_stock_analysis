import apiClient from './index';
import { toCamelCase } from './utils';
import type { AnalysisReport } from '../types/analysis';

/**
 * 公共池报告：**任何账户跑过的分析都能被其它账户直接打开**（跨用户共享）。
 *
 * 背景（2026-10-16 用户诉求）：分析历史按用户分库，别人跑过的报告本账户看不到，
 * 点开个股只能重新提交任务 → 用户看到"正在分析 / 等待"。现在点开先查这里：
 * 有就直接渲染（不等待、不弹进度），旧了再在后台静默刷新。
 */
export interface PoolAnalysisResponse {
  available: boolean;
  code?: string;
  name?: string;
  /** 池行 id（个股栏里的条目 id 就取它的相反数） */
  poolId?: number | null;
  generatedAt?: string | null;
  ageSeconds?: number | null;
  /** 超过保鲜期（默认 12h）：仍可直接看，但建议后台刷新 */
  stale?: boolean;
  source?: string;
  model?: string;
  report?: AnalysisReport | null;
  message?: string;
}

export interface PoolAnalysisStats {
  total: number;
  fresh24h: number;
  newestAt?: string | null;
  oldestAt?: string | null;
  maxAgeHours?: number;
  /** 台账样本总数（覆盖率分母） */
  universeSize?: number;
  /** 覆盖率（%）= total / universeSize */
  coveragePct?: number | null;
  /** 最近"点开却没有"的票数（下一跳预热优先补它们） */
  recentMisses?: number;
  /** 这一跳的补池预算：谁在占 worker、池子还能占几个 */
  queue?: {
    maxWorkers?: number;
    poolCap?: number;
    poolPending?: number;
    poolProcessing?: number;
    userPending?: number;
    userProcessing?: number;
    budget?: number;
    reason?: string | null;
  } | null;
}

/** 公共池条目（个股栏用）：形状与 `historyApi.getStockBarList()` 的 items 对齐 */
export interface PoolBarItem {
  /** 负数：池行 id 的相反数（历史记录主键恒为正，天然分区） */
  id: number;
  poolId: number;
  stockCode: string;
  stockName?: string;
  reportType?: string;
  sentimentScore?: number | null;
  operationAdvice?: string | null;
  action?: string | null;
  actionLabel?: string | null;
  analysisCount: number;
  lastAnalysisTime?: string | null;
  modelUsed?: string;
  poolSource?: string | null;
}

export interface PoolBarListResponse {
  total: number;
  items: PoolBarItem[];
}

export const poolAnalysisApi = {
  /** 取公共池里这只票的报告（无则 available=false） */
  async get(code: string): Promise<PoolAnalysisResponse> {
    const { data } = await apiClient.get<Record<string, unknown>>('/api/v1/pool/analysis', {
      params: { code },
      silent: true,
    });
    return toCamelCase<PoolAnalysisResponse>(data);
  },

  /** 池覆盖情况（预热进度） */
  async stats(): Promise<PoolAnalysisStats> {
    const { data } = await apiClient.get<Record<string, unknown>>('/api/v1/pool/analysis/stats', { silent: true });
    return toCamelCase<PoolAnalysisStats>(data);
  },

  /** 池里的个股列表（最新在前）——个股栏把池报告并进列表时用 */
  async list(limit = 120): Promise<PoolBarListResponse> {
    const { data } = await apiClient.get<Record<string, unknown>>('/api/v1/pool/analysis/list', {
      params: { limit },
      silent: true,
    });
    const parsed = toCamelCase<PoolBarListResponse>(data);
    return { total: parsed.total ?? 0, items: parsed.items ?? [] };
  },
};
